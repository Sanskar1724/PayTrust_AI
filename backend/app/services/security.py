"""Credentials: operator passwords (bcrypt), operator sessions (JWT), approval links, agent API keys."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

import bcrypt
import jwt

from app.config import get_settings
from app.db import utcnow

JWT_ALGORITHM = "HS256"
KEY_PREFIX = "pt_"
STREAM_TICKET_SECONDS = 60


# ── Passwords ──

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8")[:72], bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], password_hash.encode("ascii"))
    except ValueError:
        return False


# ── Operator sessions ──

def _encode(typ: str, subject: int | str, lifetime: timedelta, now: datetime | None = None, **claims) -> str:
    now = now or utcnow()
    payload = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int((now + lifetime).timestamp()),
        "typ": typ,
        **claims,
    }
    return jwt.encode(payload, get_settings().SECRET_KEY, algorithm=JWT_ALGORITHM)


def _decode(token: str, typ: str) -> dict | None:
    try:
        payload = jwt.decode(token, get_settings().SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
    return payload if payload.get("typ") == typ else None


def create_access_token(operator_id: int, role: str) -> str:
    return _encode("operator", operator_id, timedelta(minutes=get_settings().JWT_EXPIRE_MINUTES), role=role)


def decode_access_token(token: str) -> dict | None:
    return _decode(token, "operator")


# ── Live-feed tickets ──
# EventSource cannot send headers, so the stream is opened with a URL parameter. That URL can
# end up in proxy and access logs, so it carries a ticket, never the session token: it only
# opens the stream, is useless as a bearer token, and expires within a minute.

def create_stream_ticket(operator_id: int) -> str:
    return _encode("stream", operator_id, timedelta(seconds=STREAM_TICKET_SECONDS))


def decode_stream_ticket(ticket: str) -> dict | None:
    return _decode(ticket, "stream")


# ── Approval links (emailed to the paying user) ──
# Good for exactly one payment, only until its approval expires, and only for approve / reject.
# A link stops working once the payment is decided, because only pending payments can be reviewed.

def create_approval_token(request_id: str, payment_id: int, issued_at: datetime, expires_at: datetime) -> str:
    """Deterministic for one payment (issued at its creation), so a retried email is byte-identical."""
    return _encode("approval", request_id, expires_at - issued_at, now=issued_at, pid=payment_id)


def decode_approval_token(token: str) -> dict | None:
    return _decode(token, "approval")


# ── Agent API keys: pt_<8-char prefix>_<secret> ──

def generate_api_key() -> tuple[str, str, str]:
    """Return (full_key, prefix, sha256_of_secret). Only the prefix + hash are stored."""
    prefix = secrets.token_hex(4)
    secret = secrets.token_urlsafe(32)
    return f"{KEY_PREFIX}{prefix}_{secret}", prefix, _digest(secret)


def parse_api_key(key: str) -> tuple[str, str] | None:
    """Split a presented key into (prefix, secret), or None if malformed."""
    if not key.startswith(KEY_PREFIX):
        return None
    body = key[len(KEY_PREFIX):]
    prefix, sep, secret = body.partition("_")
    if not sep or len(prefix) != 8 or not secret:
        return None
    return prefix, secret


def api_key_matches(secret: str, stored_hash: str) -> bool:
    return hmac.compare_digest(_digest(secret), stored_hash)


def _digest(secret: str) -> str:
    # Keys carry 256 bits of entropy, so a fast hash is appropriate (no brute-force surface).
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def new_webhook_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(24)


def sign_payload(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
