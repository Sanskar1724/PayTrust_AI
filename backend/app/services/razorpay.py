"""Razorpay integration: create an order once a payment is ALLOWED/APPROVED, ingest webhooks.

Webhooks tell PayTrust what happened to the money afterwards: payment.captured / order.paid
-> PAID, payment.failed -> FAILED, refund.processed -> refunded (REFUNDED once in full).

RAZORPAY_MODE:
  simulated — no network; deterministic fake order ids (default, safe for local dev)
  test      — real Razorpay API with rzp_test_* keys
  live      — real Razorpay API with rzp_live_* keys
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.errors import ServiceUnavailable, Unauthorized, ValidationFailed
from app.log import get_logger
from app.models import MoneyStatus, Payment, WebhookEvent
from app.services import audit

logger = get_logger("razorpay")
API_BASE = "https://api.razorpay.com/v1"
_EXPECTED_KEY_PREFIX = {"test": "rzp_test_", "live": "rzp_live_"}
CAPTURED_EVENTS = ("payment.captured", "order.paid")
FAILED_EVENTS = ("payment.failed",)
REFUND_EVENTS = ("refund.processed",)
MONEY_EVENTS = CAPTURED_EVENTS + FAILED_EVENTS + REFUND_EVENTS


def _credentials() -> tuple[str, str]:
    s = get_settings()
    if not s.RAZORPAY_KEY_ID or not s.RAZORPAY_KEY_SECRET:
        raise ServiceUnavailable("Razorpay keys are not configured")
    expected = _EXPECTED_KEY_PREFIX[s.RAZORPAY_MODE]
    if not s.RAZORPAY_KEY_ID.startswith(expected):
        raise ServiceUnavailable(f"RAZORPAY_MODE={s.RAZORPAY_MODE} requires a {expected}* key id")
    return s.RAZORPAY_KEY_ID, s.RAZORPAY_KEY_SECRET


def create_order(request_id: str, amount_inr: int, notes: dict[str, str] | None = None,
                 simulated: bool = False) -> dict[str, Any]:
    """Create (or simulate) an order. The PayTrust request_id is the receipt, so retries are traceable.
    `simulated=True` never calls Razorpay, whatever RAZORPAY_MODE says (showcase sample payments)."""
    s = get_settings()
    if simulated or s.RAZORPAY_MODE == "simulated":
        digest = hashlib.sha256(request_id.encode()).hexdigest()[:14]
        return {
            "id": f"order_sim_{digest}",
            "amount": amount_inr * 100,
            "currency": "INR",
            "receipt": request_id,
            "status": "created",
            "mode": "simulated",
        }
    key_id, key_secret = _credentials()
    body = {"amount": amount_inr * 100, "currency": "INR", "receipt": request_id[:40], "notes": notes or {}}
    last_error = None
    for _ in range(3):
        try:
            with httpx.Client(timeout=10.0, auth=(key_id, key_secret)) as client:
                resp = client.post(f"{API_BASE}/orders", json=body)
            if resp.status_code >= 500 or resp.status_code == 429:
                last_error = f"HTTP {resp.status_code}"
                continue
            resp.raise_for_status()
            data = resp.json()
            return {k: data.get(k) for k in ("id", "amount", "currency", "receipt", "status")} | {"mode": s.RAZORPAY_MODE}
        except httpx.HTTPError as exc:
            last_error = str(exc)[:200]
    raise ServiceUnavailable(f"Razorpay order creation failed: {last_error}")


def verify_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = get_settings().RAZORPAY_WEBHOOK_SECRET
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def ingest_webhook(session: Session, raw_body: bytes, signature: str | None,
                   header_event_id: str | None = None) -> dict[str, Any]:
    """Verify over the RAW body, then record idempotently. Duplicates return status=duplicate.
    Razorpay sends the event id in the X-Razorpay-Event-Id header, not in the body."""
    if not verify_signature(raw_body, signature):
        raise Unauthorized("Invalid or missing X-Razorpay-Signature")
    try:
        data = json.loads(raw_body)
    except ValueError as exc:
        raise ValidationFailed("Webhook body is not valid JSON") from exc

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    event_id = str(header_event_id or data.get("id") or payload_hash)[:120]
    event_type = str(data.get("event") or "unknown")
    entity = None
    for kind in ("payment", "order", "refund"):
        entity = ((data.get("payload") or {}).get(kind) or {}).get("entity", {}).get("id")
        if entity:
            break

    if session.scalar(select(WebhookEvent.id).where(WebhookEvent.event_id == event_id)):
        return {"status": "duplicate", "event_id": event_id}
    record = WebhookEvent(event_id=event_id, event_type=event_type, entity_id=entity, payload_hash=payload_hash)
    try:
        with session.begin_nested():
            session.add(record)
    except IntegrityError:  # concurrent delivery of the same event
        return {"status": "duplicate", "event_id": event_id}
    audit.record(session, "razorpay", "WEBHOOK_RECEIVED", None, event_id=event_id, webhook_event=event_type,
                 entity_id=entity)
    result: dict[str, Any] = {"status": "processed", "event_id": event_id, "event_type": event_type}
    if event_type in MONEY_EVENTS:
        payment = apply_money_event(session, data, event_type)
        if payment is None:
            record.status = "UNMATCHED"  # not an order PayTrust created; kept for the record only
            logger.warning(f"Webhook {event_type} {event_id} matches no PayTrust payment")
        else:
            result |= {"request_id": payment.request_id, "money_status": payment.money_status}
    logger.info(f"Webhook {event_type} {event_id} recorded")
    return result


def _entity(data: dict[str, Any], kind: str) -> dict[str, Any]:
    return ((data.get("payload") or {}).get(kind) or {}).get("entity") or {}


def _find_payment(session: Session, data: dict[str, Any]) -> Payment | None:
    """Match on the order PayTrust created (its id is stored on the payment); a refund that carries
    only a Razorpay payment id falls back to that. The row is locked: webhooks can arrive together."""
    order_id = _entity(data, "payment").get("order_id") or _entity(data, "order").get("id")
    if order_id:
        payment = session.scalar(
            select(Payment).where(Payment.razorpay_order_id == str(order_id)).with_for_update())
        if payment is not None:
            return payment
    rzp_payment_id = _entity(data, "refund").get("payment_id") or _entity(data, "payment").get("id")
    if rzp_payment_id:
        return session.scalar(
            select(Payment).where(Payment.razorpay_payment_id == str(rzp_payment_id)).with_for_update())
    return None


def apply_money_event(session: Session, data: dict[str, Any], event_type: str) -> Payment | None:
    """Move the payment's money status. Webhooks can arrive late, twice or out of order, so:
    a capture never undoes a refund, a failure never undoes a capture, a later successful
    attempt on the same order turns FAILED into PAID, and each refund id is counted once.
    `paid_at` is set only by a capture, so a capture that arrives after its refund is still audited."""
    payment = _find_payment(session, data)
    if payment is None:
        return None
    rzp = _entity(data, "payment")
    now = utcnow()

    if event_type in CAPTURED_EVENTS:
        if payment.paid_at is not None:
            return payment  # already recorded (order.paid and payment.captured both report one capture)
        paise = rzp.get("amount")
        mismatch = paise is not None and int(paise) != payment.amount * 100
        if payment.money_status != MoneyStatus.REFUNDED:  # a refund that arrived first stays in force
            payment.money_status = MoneyStatus.PAID
        payment.razorpay_payment_id = str(rzp.get("id") or payment.razorpay_payment_id or "")[:64] or None
        payment.paid_at = now
        audit.record(session, "razorpay", "PAYMENT_PAID", payment.request_id, amount=payment.amount,
                     captured_paise=paise, amount_mismatch=mismatch, razorpay_payment_id=payment.razorpay_payment_id)
        if mismatch:
            logger.warning(f"{payment.request_id} captured {paise} paise, but PayTrust allowed {payment.amount * 100}")

    elif event_type in FAILED_EVENTS:
        if payment.money_status in (MoneyStatus.PAID, MoneyStatus.REFUNDED):
            return payment  # a stale failure from an earlier attempt; the money did move
        payment.money_status = MoneyStatus.FAILED  # information only: the order can still be paid
        audit.record(session, "razorpay", "PAYMENT_FAILED", payment.request_id, amount=payment.amount,
                     reason=str(rzp.get("error_description") or rzp.get("error_code") or "")[:200] or None)

    elif event_type in REFUND_EVENTS:
        refund = _entity(data, "refund")
        refund_id = str(refund.get("id") or "")
        seen = list(payment.refund_ids or [])
        if refund_id and refund_id in seen:
            return payment  # the same refund delivered again in a different body
        rupees = int(refund.get("amount") or 0) // 100  # paise to whole rupees, rounded down: counts more spend, never less
        payment.refunded_amount = min(payment.amount, payment.refunded_amount + rupees)
        if refund_id:
            payment.refund_ids = [*seen, refund_id]  # a new list, so the JSON column is saved
        payment.razorpay_payment_id = payment.razorpay_payment_id or (str(refund.get("payment_id") or "")[:64] or None)
        full = payment.refunded_amount >= payment.amount
        payment.money_status = MoneyStatus.REFUNDED if full else MoneyStatus.PAID
        audit.record(session, "razorpay", "PAYMENT_REFUNDED", payment.request_id, refunded=rupees,
                     refunded_total=payment.refunded_amount, full=full, refund_id=refund.get("id"))

    payment.updated_at = now
    return payment
