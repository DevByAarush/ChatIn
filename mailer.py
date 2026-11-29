"""Email delivery for ChatIn OTPs via Google Apps Script HTTPS webhook, Brevo, or SMTP."""

from email.message import EmailMessage
import os
import smtplib
import requests

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def is_webhook_configured() -> bool:
    """Return True when an HTTPS email webhook (e.g. Google Apps Script) is configured."""
    return bool(os.environ.get("EMAIL_WEBHOOK_URL", "").strip())


def is_brevo_configured() -> bool:
    """Return True when Brevo HTTPS API credentials are configured."""
    return bool(
        os.environ.get("BREVO_API_KEY", "").strip()
        and (
            os.environ.get("BREVO_SENDER_EMAIL", "").strip()
            or os.environ.get("SMTP_USER", "").strip()
        )
    )


def is_smtp_configured() -> bool:
    """Return True when any real email transport (webhook, Brevo, or SMTP) is present."""
    if is_webhook_configured() or is_brevo_configured():
        return True
    return all(
        os.environ.get(key, "").strip()
        for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS")
    )


def _build_email_bodies(code: str, action_label: str) -> tuple[str, str]:
    text_body = (
        f"Your ChatIn verification code to {action_label} is:\n\n"
        f"    {code}\n\n"
        "This code expires in 10 minutes. If you did not request this, you can ignore this email.\n"
    )
    html_body = f"""
        <div style="font-family: system-ui, -apple-system, sans-serif; background:#0f172a; color:#f8fafc; padding:24px; border-radius:12px;">
            <h2 style="margin:0 0 12px; color:#38bdf8;">ChatIn Verification Code</h2>
            <p style="margin:0 0 16px; color:#cbd5e1;">Use the code below to {action_label}:</p>
            <div style="font-size:28px; font-weight:700; letter-spacing:6px; background:#1e293b; border:1px solid #334155; padding:14px 20px; border-radius:8px; display:inline-block; color:#f8fafc;">
                {code}
            </div>
            <p style="margin:16px 0 0; font-size:13px; color:#94a3b8;">This code expires in 10 minutes.</p>
        </div>
    """
    return text_body, html_body


def _send_via_webhook(recipient: str, subject: str, text_body: str, html_body: str) -> None:
    webhook_url = os.environ["EMAIL_WEBHOOK_URL"].strip()
    webhook_secret = os.environ.get("EMAIL_WEBHOOK_SECRET", "").strip()
    payload = {
        "secret": webhook_secret,
        "to": recipient,
        "subject": subject,
        "text": text_body,
        "html": html_body,
    }
    resp = requests.post(webhook_url, json=payload, timeout=20, allow_redirects=True)
    if resp.status_code >= 400:
        raise RuntimeError(f"Email webhook returned HTTP {resp.status_code}: {resp.text}")
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("ok") is False:
        raise RuntimeError(data.get("error") or "Email webhook rejected the request.")


def _send_via_brevo(recipient: str, subject: str, text_body: str, html_body: str) -> None:
    api_key = os.environ["BREVO_API_KEY"].strip()
    sender_email = (
        os.environ.get("BREVO_SENDER_EMAIL", "").strip()
        or os.environ.get("SMTP_USER", "").strip()
    )
    sender_name = os.environ.get("BREVO_SENDER_NAME", "ChatIn").strip() or "ChatIn"

    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": recipient}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": html_body,
    }
    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    resp = requests.post(BREVO_API_URL, json=payload, headers=headers, timeout=15)
    if resp.status_code >= 400:
        raise RuntimeError(f"Email API returned HTTP {resp.status_code}: {resp.text}")


def _send_via_smtp(recipient: str, subject: str, text_body: str, html_body: str) -> None:
    smtp_host = os.environ["SMTP_HOST"].strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "587").strip() or "587")
    smtp_user = os.environ["SMTP_USER"].strip()
    smtp_pass = os.environ["SMTP_PASS"].strip().replace(" ", "")
    smtp_from = os.environ.get("SMTP_FROM", smtp_user).strip() or smtp_user

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_from
    msg["To"] = recipient
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)


def send_otp_email(recipient: str, code: str, purpose: str) -> dict:
    """Send a 6-digit OTP email via Brevo HTTPS API, SMTP, or dev terminal log."""
    action_label = (
        "verify your ChatIn account"
        if purpose == "register"
        else "reset your ChatIn password"
    )
    subject = (
        "ChatIn — Verify your email address"
        if purpose == "register"
        else "ChatIn — Password reset verification code"
    )
    text_body, html_body = _build_email_bodies(code, action_label)

    if is_webhook_configured():
        _send_via_webhook(recipient, subject, text_body, html_body)
        return {"sent": True, "dev_mode": False}

    if is_brevo_configured():
        _send_via_brevo(recipient, subject, text_body, html_body)
        return {"sent": True, "dev_mode": False}

    if all(os.environ.get(k, "").strip() for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS")):
        _send_via_smtp(recipient, subject, text_body, html_body)
        return {"sent": True, "dev_mode": False}

    print(f"[ChatIn DEV OTP] To: {recipient} | Purpose: {purpose} | Code: {code}")
    return {"sent": False, "dev_mode": True}
