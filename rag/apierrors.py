"""Readable, key-free descriptions of Gemini API errors."""
from __future__ import annotations

import os
import re
from typing import Optional

RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}
_KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{10,}")

HINTS = {
    400: "Google rejected the request (bad argument). The model may not support this option, or the key's project "
         "may need the Generative Language API enabled.",
    401: "The API key was not accepted. Check GEMINI_API_KEY in .env.",
    403: "The key is not allowed to use this API or model (permission or region). Check the key in Google AI Studio.",
    404: "Model not found for this key. Run: python check_gemini.py to list the models your key can use.",
    429: "Rate limit or quota reached on the free tier. Wait a minute and try again, or check your quota.",
}


_RETRY_RE = re.compile(r"retry(?:Delay)?[\"':\s]*(?:in\s*)?([0-9]+(?:\.[0-9]+)?)\s*s", re.I)
MAX_RETRY_WAIT = 65.0


def retry_after(exc: Exception) -> Optional[float]:
    """Seconds Google asks us to wait (from 'retry in 23.5s' or 'retryDelay': '23s'), capped."""
    m = _RETRY_RE.search(str(getattr(exc, "message", None) or exc))
    if not m:
        return None
    return min(float(m.group(1)) + 1.0, MAX_RETRY_WAIT)


def status_code(exc: Exception) -> Optional[int]:
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def describe(exc: Exception) -> str:
    """'ClientError 404: <Google message> | hint', with any API key redacted."""
    code = status_code(exc)
    msg = str(getattr(exc, "message", None) or exc)
    key = os.environ.get("GEMINI_API_KEY")
    if key:
        msg = msg.replace(key, "***")
    msg = _KEY_RE.sub("***", msg)
    msg = re.sub(r"\s+", " ", msg).strip()[:300]
    head = f"{type(exc).__name__}{f' {code}' if code else ''}"
    hint = HINTS.get(code or 0, "")
    return f"{head}: {msg}" + (f" | {hint}" if hint else "")
