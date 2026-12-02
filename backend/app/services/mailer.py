"""Outgoing email, chosen by EMAIL_BACKEND.

  console   development: the message is written to the log and kept in `outbox` (no email leaves)
  resend    sent through the Resend HTTP API with RESEND_API_KEY
  disabled  nothing is sent

`send` is called from background jobs: SendFailed means "try again later" (network trouble,
rate limit, Resend down); PermanentFailure means retrying cannot help (bad key, refused address).
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import get_settings
from app.log import get_logger
from app.services.jobs import PermanentFailure

logger = get_logger("mailer")

RESEND_URL = "https://api.resend.com/emails"
OUTBOX_SIZE = 100


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str
    idempotency_key: str | None = None  # the same key never sends twice (a retried job after a lost response)


class SendFailed(Exception):
    """Temporary failure: the job system retries with backoff."""


outbox: list[Email] = []  # console backend: the most recent messages, newest last


def send(message: Email) -> str:
    """Send one email. Returns the backend's message id, "console" or "disabled"."""
    backend = get_settings().EMAIL_BACKEND
    if backend == "disabled":
        return "disabled"
    if backend == "console":
        outbox.append(message)
        del outbox[:-OUTBOX_SIZE]
        logger.info(f"Email (console, not sent) to {message.to}: {message.subject}\n{message.text}")
        return "console"
    return _send_resend(message)


def _client() -> httpx.Client:
    return httpx.Client(timeout=10.0, follow_redirects=False)


def _send_resend(message: Email) -> str:
    s = get_settings()
    if not s.RESEND_API_KEY:
        raise PermanentFailure("RESEND_API_KEY is not set")
    headers = {"Authorization": f"Bearer {s.RESEND_API_KEY}"}
    if message.idempotency_key:
        headers["Idempotency-Key"] = message.idempotency_key
    body = {"from": s.EMAIL_FROM, "to": [message.to], "subject": message.subject,
            "text": message.text, "html": message.html}
    try:
        with _client() as client:
            resp = client.post(RESEND_URL, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise SendFailed(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    # 409: the same idempotency key is still being processed (or was used with another body): retry.
    if resp.status_code in (409, 429) or resp.status_code >= 500:
        raise SendFailed(f"Resend answered HTTP {resp.status_code}: {resp.text[:200]}")
    if resp.status_code >= 400:
        raise PermanentFailure(f"Resend refused the email (HTTP {resp.status_code}): {resp.text[:300]}")
    try:
        return str(resp.json().get("id") or "sent")
    except ValueError:
        return "sent"
