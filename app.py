"""Flask backend for ChatIn: auth with email OTP, SQLite persistence, and OpenRouter chat."""

from functools import wraps
import os
import re
import secrets
import time
from typing import Optional

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_connection, init_db
from mailer import is_smtp_configured, send_otp_email
from openrouter_client import OpenRouterError, generate_chat_reply, get_model_info

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
OTP_TTL_SECONDS = 10 * 60
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 30
ALLOWED_FRONTEND_FILES = {
    "index.html",
    "login.html",
    "register.html",
    "forgot.html",
    "chats.html",
    "chat.html",
    "style.css",
    "app.js",
    "logo.svg",
}


def _is_dev_mode() -> bool:
    return os.environ.get("NODE_ENV", "development").strip().lower() != "production"


def create_app() -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
    app.secret_key = os.environ.get("JWT_SECRET") or secrets.token_hex(32)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not _is_dev_mode(),
    )

    init_db()

    def current_user():
        user_id = session.get("user_id")
        if not user_id:
            return None
        with get_connection() as conn:
            return conn.execute(
                "SELECT id, email, is_verified, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user or not user["is_verified"]:
                return jsonify({"error": "Authentication required."}), 401
            return fn(user, *args, **kwargs)

        return wrapper

    def issue_otp(email: str, purpose: str) -> dict:
        now = int(time.time())
        with get_connection() as conn:
            latest = conn.execute(
                """
                SELECT created_at FROM otp_codes
                WHERE email = ? AND purpose = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (email, purpose),
            ).fetchone()
            if latest and (now - latest["created_at"]) < OTP_RESEND_COOLDOWN_SECONDS:
                wait = OTP_RESEND_COOLDOWN_SECONDS - (now - latest["created_at"])
                return {"cooldown": wait}

            code = f"{secrets.randbelow(1_000_000):06d}"
            conn.execute(
                "DELETE FROM otp_codes WHERE email = ? AND purpose = ?",
                (email, purpose),
            )
            conn.execute(
                """
                INSERT INTO otp_codes (email, purpose, otp_hash, expires_at, attempts, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (email, purpose, generate_password_hash(code), now + OTP_TTL_SECONDS, now),
            )

        delivery = send_otp_email(email, code, purpose)
        result = {"sent": delivery["sent"], "dev_mode": delivery["dev_mode"]}
        if delivery["dev_mode"] and _is_dev_mode():
            result["dev_otp"] = code
        return result

    def verify_otp_code(email: str, purpose: str, otp: str) -> Optional[str]:
        if not re.fullmatch(r"\d{6}", otp or ""):
            return "Please enter the 6-digit verification code."

        now = int(time.time())
        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT id, otp_hash, expires_at, attempts
                FROM otp_codes
                WHERE email = ? AND purpose = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (email, purpose),
            ).fetchone()

            if not row:
                return "No active verification code found. Please request a new OTP."
            if row["expires_at"] < now:
                conn.execute("DELETE FROM otp_codes WHERE id = ?", (row["id"],))
                return "Verification code expired. Please request a new OTP."
            if row["attempts"] >= OTP_MAX_ATTEMPTS:
                return "Too many incorrect attempts. Please request a new OTP."

            if not check_password_hash(row["otp_hash"], otp):
                conn.execute(
                    "UPDATE otp_codes SET attempts = attempts + 1 WHERE id = ?",
                    (row["id"],),
                )
                return "Incorrect verification code."

            conn.execute("DELETE FROM otp_codes WHERE id = ?", (row["id"],))
        return None

    # --- Health Check & Static Frontend Routes (strictly allowlisted) ---
    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True}), 200

    @app.get("/")
    def serve_index():
        return send_from_directory(BASE_DIR, "index.html")

    @app.get("/<path:filename>")
    def serve_static_page(filename: str):
        if filename not in ALLOWED_FRONTEND_FILES:
            return jsonify({"error": "Not found."}), 404
        return send_from_directory(BASE_DIR, filename)

    # --- Auth & Email OTP Routes ---
    @app.get("/api/auth/me")
    def auth_me():
        user = current_user()
        if not user or not user["is_verified"]:
            return jsonify({"authenticated": False, "user": None})
        return jsonify(
            {
                "authenticated": True,
                "user": {"id": user["id"], "email": user["email"]},
                "smtp_configured": is_smtp_configured(),
            }
        )

    @app.post("/api/auth/register")
    def auth_register():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        confirm_password = data.get("confirm_password") or ""

        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400
        if len(password) < 8:
            return jsonify({"error": "Password must be at least 8 characters long."}), 400
        if password != confirm_password:
            return jsonify({"error": "Passwords do not match."}), 400

        now = int(time.time())
        pw_hash = generate_password_hash(password)

        with get_connection() as conn:
            existing = conn.execute(
                "SELECT id, is_verified FROM users WHERE email = ?",
                (email,),
            ).fetchone()
            if existing and existing["is_verified"]:
                return jsonify({"error": "An account with this email already exists."}), 409

            if existing:
                conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (pw_hash, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO users (email, password_hash, is_verified, created_at) VALUES (?, ?, 0, ?)",
                    (email, pw_hash, now),
                )

        try:
            otp_result = issue_otp(email, "register")
        except Exception as exc:
            return jsonify({"error": f"Failed to send verification email: {exc}"}), 500

        if "cooldown" in otp_result:
            return jsonify(
                {"error": f"Please wait {otp_result['cooldown']}s before requesting another code."}
            ), 429

        resp = {
            "message": (
                f"Verification code sent to {email}."
                if otp_result["sent"]
                else "SMTP password not set in .env yet — check the server terminal for your dev OTP."
            ),
            "email": email,
        }
        if "dev_otp" in otp_result:
            resp["dev_otp"] = otp_result["dev_otp"]
        return jsonify(resp), 200

    @app.post("/api/auth/verify-otp")
    def auth_verify_otp():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        otp = (data.get("otp") or "").strip()

        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400

        err = verify_otp_code(email, "register", otp)
        if err:
            return jsonify({"error": err}), 400

        with get_connection() as conn:
            user = conn.execute("SELECT id, email FROM users WHERE email = ?", (email,)).fetchone()
            if not user:
                return jsonify({"error": "Account not found. Please register again."}), 404
            conn.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user["id"],))

        session["user_id"] = user["id"]
        return jsonify({"message": "Email verified!", "user": {"id": user["id"], "email": user["email"]}})

    @app.post("/api/auth/resend-otp")
    def auth_resend_otp():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        purpose = data.get("purpose") or "register"
        if purpose not in ("register", "reset"):
            return jsonify({"error": "Invalid OTP purpose."}), 400
        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400

        with get_connection() as conn:
            user = conn.execute(
                "SELECT id, is_verified FROM users WHERE email = ?", (email,)
            ).fetchone()
            if not user:
                if purpose == "reset":
                    return jsonify(
                        {"message": "If an account exists for that email, a reset code has been sent."}
                    )
                return jsonify({"error": "Please fill out registration first."}), 404
            if purpose == "register" and user["is_verified"]:
                return jsonify({"error": "This email is already verified. Please log in."}), 400

        try:
            otp_result = issue_otp(email, purpose)
        except Exception as exc:
            return jsonify({"error": f"Failed to send email: {exc}"}), 500

        if "cooldown" in otp_result:
            return jsonify(
                {"error": f"Please wait {otp_result['cooldown']}s before resending."}
            ), 429

        resp = {
            "message": (
                f"A new code was sent to {email}."
                if otp_result["sent"]
                else "SMTP password not set in .env yet — check the server terminal for your dev OTP."
            )
        }
        if "dev_otp" in otp_result:
            resp["dev_otp"] = otp_result["dev_otp"]
        return jsonify(resp)

    @app.post("/api/auth/login")
    def auth_login():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""

        if not EMAIL_RE.match(email) or not password:
            return jsonify({"error": "Email and password are required."}), 400

        with get_connection() as conn:
            user = conn.execute(
                "SELECT id, email, password_hash, is_verified FROM users WHERE email = ?",
                (email,),
            ).fetchone()

        if not user or not check_password_hash(user["password_hash"], password):
            return jsonify({"error": "Invalid email or password."}), 401

        if not user["is_verified"]:
            return jsonify(
                {
                    "error": "Email not verified yet. Complete OTP verification on the Register page.",
                    "needs_verification": True,
                    "email": email,
                }
            ), 403

        session["user_id"] = user["id"]
        return jsonify({"message": "Logged in.", "user": {"id": user["id"], "email": user["email"]}})

    @app.post("/api/auth/forgot-password")
    def auth_forgot_password():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400

        with get_connection() as conn:
            user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()

        if not user:
            return jsonify({"message": "If an account exists for that email, a reset code has been sent."})

        try:
            otp_result = issue_otp(email, "reset")
        except Exception as exc:
            return jsonify({"error": f"Failed to send reset email: {exc}"}), 500

        if "cooldown" in otp_result:
            return jsonify(
                {"error": f"Please wait {otp_result['cooldown']}s before requesting another code."}
            ), 429

        resp = {
            "message": (
                f"Password reset code sent to {email}."
                if otp_result["sent"]
                else "SMTP password not set in .env yet — check the server terminal for your dev OTP."
            )
        }
        if "dev_otp" in otp_result:
            resp["dev_otp"] = otp_result["dev_otp"]
        return jsonify(resp)

    @app.post("/api/auth/reset-password")
    def auth_reset_password():
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip().lower()
        otp = (data.get("otp") or "").strip()
        new_password = data.get("new_password") or ""
        confirm_password = data.get("confirm_password") or ""

        if not EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400
        if len(new_password) < 8:
            return jsonify({"error": "New password must be at least 8 characters long."}), 400
        if new_password != confirm_password:
            return jsonify({"error": "Passwords do not match."}), 400

        err = verify_otp_code(email, "reset", otp)
        if err:
            return jsonify({"error": err}), 400

        with get_connection() as conn:
            cur = conn.execute(
                "UPDATE users SET password_hash = ?, is_verified = 1 WHERE email = ?",
                (generate_password_hash(new_password), email),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "Account not found."}), 404

        return jsonify({"message": "Password updated! You can now log in."})

    @app.post("/api/auth/logout")
    def auth_logout():
        session.clear()
        return jsonify({"message": "Logged out."})

    # --- AI Chat & Conversation Routes ---
    @app.get("/api/model")
    @login_required
    def get_model(_user):
        return jsonify({"model": get_model_info()})

    @app.get("/api/conversations")
    @login_required
    def list_conversations(user):
        with get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, title, model_key, created_at, updated_at
                FROM conversations
                WHERE user_id = ?
                ORDER BY updated_at DESC, id DESC
                """,
                (user["id"],),
            ).fetchall()
        return jsonify({"conversations": [dict(r) for r in rows]})

    @app.get("/api/conversations/<int:conv_id>")
    @login_required
    def get_conversation(user, conv_id: int):
        with get_connection() as conn:
            conv = conn.execute(
                "SELECT id, title, model_key, created_at, updated_at FROM conversations WHERE id = ? AND user_id = ?",
                (conv_id, user["id"]),
            ).fetchone()
            if not conv:
                return jsonify({"error": "Conversation not found."}), 404

            msgs = conn.execute(
                "SELECT id, role, content, model_id, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (conv_id,),
            ).fetchall()

        return jsonify({"conversation": dict(conv), "messages": [dict(m) for m in msgs]})

    @app.delete("/api/conversations/<int:conv_id>")
    @login_required
    def delete_conversation(user, conv_id: int):
        with get_connection() as conn:
            cur = conn.execute(
                "DELETE FROM conversations WHERE id = ? AND user_id = ?",
                (conv_id, user["id"]),
            )
            if cur.rowcount == 0:
                return jsonify({"error": "Conversation not found."}), 404
        return jsonify({"deleted": True})

    @app.post("/api/chat")
    @login_required
    def chat_endpoint(user):
        data = request.get_json(silent=True) or {}
        message = (data.get("message") or "").strip()
        conv_id = data.get("conversation_id")

        if not message:
            return jsonify({"error": "Message cannot be empty."}), 400
        if len(message) > 8000:
            return jsonify({"error": "Message is too long (max 8000 characters)."}), 400

        now = int(time.time())
        is_new_conversation = conv_id is None
        with get_connection() as conn:
            if not is_new_conversation:
                conv = conn.execute(
                    "SELECT id, title FROM conversations WHERE id = ? AND user_id = ?",
                    (conv_id, user["id"]),
                ).fetchone()
                if not conv:
                    return jsonify({"error": "Conversation not found."}), 404
                title = conv["title"]
            else:
                title = message[:48].strip() + ("..." if len(message) > 48 else "")
                cur = conn.execute(
                    """
                    INSERT INTO conversations (user_id, title, model_key, created_at, updated_at)
                    VALUES (?, ?, 'nvidia', ?, ?)
                    """,
                    (user["id"], title, now, now),
                )
                conv_id = cur.lastrowid

            msg_cur = conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (conv_id, message, now),
            )
            user_msg_id = msg_cur.lastrowid
            rows = conn.execute(
                """
                SELECT role, content FROM messages
                WHERE conversation_id = ?
                ORDER BY id DESC LIMIT 20
                """,
                (conv_id,),
            ).fetchall()

        history = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

        try:
            ai_result = generate_chat_reply(history)
        except OpenRouterError as exc:
            with get_connection() as conn:
                if is_new_conversation:
                    conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
                else:
                    conn.execute("DELETE FROM messages WHERE id = ?", (user_msg_id,))
            return jsonify({"error": str(exc)}), exc.status_code

        reply_time = int(time.time())
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, model_id, created_at)
                VALUES (?, 'assistant', ?, ?, ?)
                """,
                (conv_id, ai_result["reply"], ai_result["model_id"], reply_time),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (reply_time, conv_id),
            )

        return jsonify(
            {
                "conversation_id": conv_id,
                "title": title,
                "model_id": ai_result["model_id"],
                "reply": ai_result["reply"],
            }
        )

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    host = "0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1"
    app.run(host=host, port=port, debug=_is_dev_mode())
