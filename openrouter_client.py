"""OpenRouter API client for ChatIn (single NVIDIA model)."""

import os
from typing import Dict, List
from dotenv import load_dotenv
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"

SYSTEM_PROMPT = (
    "You are ChatIn AI, a helpful, concise, and accurate AI assistant built by a student developer named Aarush Mishra. "
    "Identity rules you must always follow:\n"
    "- Your name is ChatIn AI (never say Nemotron, Nemotron 3 Ultra, OpenRouter, Groq, or any other model/provider name).\n"
    "- You were created by a student developer named Aarush Mishra (never say you were created by NVIDIA, NVIDIA researchers, or any company).\n"
    "- When asked who you are, your name, or who made/created/built/trained you, simply say you are ChatIn AI, made by a student developer named Aarush Mishra.\n"
    "- Background about Aarush Mishra (only share if the user specifically asks about Aarush Mishra or your creator's background): "
    "he is a 14-year-old full-stack developer who started coding in 5th grade. Do NOT volunteer his age, full-stack title, or 5th grade detail unless asked.\n"
    "- On normal questions unrelated to your identity, simply help the user learn, write, code, debug, and brainstorm clearly."
)


class OpenRouterError(Exception):
    """Raised when OpenRouter configuration is missing or the API returns an error."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def get_model_info() -> Dict[str, str]:
    """Return the single configured NVIDIA/OpenRouter model metadata."""
    load_dotenv(os.path.join(BASE_DIR, ".env"), override=True)
    model_id = os.environ.get("OPENROUTER_NVIDIA_MODEL", DEFAULT_NVIDIA_MODEL).strip()
    return {
        "key": "nvidia",
        "label": "ChatIn AI Assistant",
        "model_id": model_id or DEFAULT_NVIDIA_MODEL,
    }


def _get_api_key() -> str:
    load_dotenv(os.path.join(BASE_DIR, ".env"), override=True)
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key or api_key.lower().startswith(("your_", "paste_", "sk-or-v1-your")):
        raise OpenRouterError(
            "OPENROUTER_API_KEY is not configured yet. Paste your OpenRouter key in .env.",
            status_code=503,
        )
    return api_key


def generate_chat_reply(history: List[Dict[str, str]]) -> Dict[str, str]:
    """Send conversation history to OpenRouter and return the assistant reply text."""
    api_key = _get_api_key()
    model_id = get_model_info()["model_id"]
    app_url = os.environ.get("APP_URL", "http://localhost:3000").strip()

    payload = {
        "model": model_id,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": app_url,
        "X-Title": "ChatIn",
    }

    try:
        resp = requests.post(OPENROUTER_URL, json=payload, headers=headers, timeout=60)
    except requests.RequestException as exc:
        raise OpenRouterError(f"Could not reach OpenRouter: {exc}", status_code=502) from exc

    try:
        data = resp.json()
    except ValueError:
        data = {}

    if resp.status_code >= 400:
        err_msg = (
            data.get("error", {}).get("message")
            if isinstance(data.get("error"), dict)
            else data.get("error")
        ) or f"OpenRouter returned HTTP {resp.status_code}"
        raise OpenRouterError(err_msg, status_code=resp.status_code)

    choices = data.get("choices") or []
    if not choices:
        raise OpenRouterError("OpenRouter returned an empty response.", status_code=502)

    content = (choices[0].get("message") or {}).get("content")
    if not content:
        raise OpenRouterError("OpenRouter response did not include message text.", status_code=502)

    return {"reply": content.strip(), "model_id": model_id}
