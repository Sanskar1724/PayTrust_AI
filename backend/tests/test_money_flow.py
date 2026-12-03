"""What happened to the money: Razorpay webhooks move an allowed payment to PAID / FAILED / REFUNDED,
and spending limits stop counting what was refunded."""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from pathlib import Path

from sqlalchemy import select, text

from app import db
from app.models import AuditEvent, MoneyStatus, Payment, WebhookEvent
from app.services import jobs
from app.services.evaluation import spend_day, spend_snapshot
from tests.conftest import payment

BACKEND = Path(__file__).resolve().parents[1]


def _allowed(client, agent_key, amount=5_000) -> tuple[str, str]:
    """An ALLOWED payment and the id of the (simulated) Razorpay order PayTrust created for it."""
    body = client.post("/v1/payments", json=payment(amount=amount), headers=agent_key).json()
    assert body["decision"] == "ALLOW", body
    jobs.drain()
    order_id = _row(body["request_id"]).razorpay_order_id
    assert order_id and order_id.startswith("order_sim_")
    return body["request_id"], order_id


def _row(request_id: str) -> Payment:
    with db.session_scope() as session:
        return session.scalar(select(Payment).where(Payment.request_id == request_id))


def _events(request_id: str) -> list[str]:
    with db.session_scope() as session:
        return list(session.scalars(select(AuditEvent.event_type).where(AuditEvent.request_id == request_id)))


def _send(client, event: str, event_id: str | None = None, **entities) -> dict:
    """Like Razorpay: no id in the body, the event id in the X-Razorpay-Event-Id header."""
    body = {"entity": "event", "event": event, "created_at": uuid.uuid4().int % 10**9,
            "payload": {kind: {"entity": entity} for kind, entity in entities.items()}}
    raw = json.dumps(body).encode()
    sig = hmac.new(b"whsec_test_secret", raw, hashlib.sha256).hexdigest()
    resp = client.post("/v1/webhooks/razorpay", content=raw,
                       headers={"X-Razorpay-Signature": sig, "Content-Type": "application/json",
                                "X-Razorpay-Event-Id": event_id or f"evt_{uuid.uuid4().hex[:12]}"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _captured(client, order_id, amount, pay_id="pay_A", event="payment.captured"):
    return _send(client, event, payment={"id": pay_id, "order_id": order_id, "amount": amount * 100,
                                         "status": "captured"})


def _failed(client, order_id, pay_id="pay_F"):
    return _send(client, "payment.failed", payment={"id": pay_id, "order_id": order_id, "status": "failed",
                                                     "error_description": "Card declined"})


def _refunded(client, order_id, amount, pay_id="pay_A", refund_id=None):
    return _send(client, "refund.processed",
                 refund={"id": refund_id or f"rfnd_{uuid.uuid4().hex[:8]}", "payment_id": pay_id,
                         "amount": amount * 100},
                 payment={"id": pay_id, "order_id": order_id})


def _today_spend(request_id: str) -> int:
    row = _row(request_id)
    with db.session_scope() as session:
        agent_spend, _ = spend_snapshot(session, row.user_id, row.agent_id, spend_day())
    return agent_spend.day


# ── PAID ──

def test_a_captured_payment_becomes_paid(client, agent_key, admin_headers):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    result = _captured(client, order_id, 5_000)
    assert result["request_id"] == rid and result["money_status"] == "PAID"

    row = _row(rid)
    assert row.status == "ALLOWED"  # the decision is unchanged; the money status is separate
    assert row.money_status == MoneyStatus.PAID and row.razorpay_payment_id == "pay_A" and row.paid_at
    assert "PAYMENT_PAID" in _events(rid)
    seen = client.get(f"/v1/payments/{rid}", headers=agent_key).json()
    assert seen["money_status"] == "PAID" and seen["refunded_amount"] == 0
    listed = client.get("/v1/payments", headers=admin_headers).json()["items"]
    assert next(p for p in listed if p["request_id"] == rid)["money_status"] == "PAID"


def test_order_paid_and_payment_captured_for_one_capture_record_it_once(client, agent_key):
    rid, order_id = _allowed(client, agent_key)
    _captured(client, order_id, 5_000, event="order.paid")
    _captured(client, order_id, 5_000, event="payment.captured")
    assert _events(rid).count("PAYMENT_PAID") == 1


def test_a_capture_for_a_different_amount_is_flagged(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 4_000)
    with db.session_scope() as session:
        event = session.scalar(select(AuditEvent).where(AuditEvent.request_id == rid,
                                                        AuditEvent.event_type == "PAYMENT_PAID"))
        assert event.data["amount_mismatch"] is True and event.data["captured_paise"] == 400_000


# ── FAILED ──

def test_a_failed_payment_then_a_successful_retry_ends_paid(client, agent_key):
    rid, order_id = _allowed(client, agent_key)
    assert _failed(client, order_id)["money_status"] == "FAILED"
    assert _captured(client, order_id, 5_000)["money_status"] == "PAID"
    assert _events(rid).count("PAYMENT_FAILED") == 1


def test_a_late_failure_never_undoes_a_capture(client, agent_key):
    rid, order_id = _allowed(client, agent_key)
    _captured(client, order_id, 5_000)
    _failed(client, order_id)  # arrives late, from an earlier attempt
    assert _row(rid).money_status == MoneyStatus.PAID
    assert "PAYMENT_FAILED" not in _events(rid)


def test_a_failed_attempt_keeps_the_budget_reserved_because_the_order_can_still_be_paid(client, agent_key):
    """Otherwise an agent could fail one attempt per order on purpose, get new orders on the freed
    budget, and then pay them all."""
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    before = _today_spend(rid)
    _failed(client, order_id)
    assert _today_spend(rid) == before
    _captured(client, order_id, 5_000)
    assert _today_spend(rid) == before


# ── REFUNDED ──

def test_a_partial_refund_stays_paid_and_frees_that_part(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 5_000)
    before = _today_spend(rid)
    assert _refunded(client, order_id, 2_000)["money_status"] == "PAID"
    row = _row(rid)
    assert row.refunded_amount == 2_000 and _today_spend(rid) == before - 2_000


def test_refunds_that_add_up_to_the_amount_make_it_refunded(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 5_000)
    before = _today_spend(rid)
    _refunded(client, order_id, 2_000)
    assert _refunded(client, order_id, 3_000)["money_status"] == "REFUNDED"
    row = _row(rid)
    assert row.refunded_amount == 5_000 and _today_spend(rid) == before - 5_000
    assert _events(rid).count("PAYMENT_REFUNDED") == 2


def test_a_refund_before_its_capture_webhook_is_not_undone_by_it(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _refunded(client, order_id, 5_000)  # webhooks can arrive out of order
    _captured(client, order_id, 5_000)
    row = _row(rid)
    assert row.money_status == MoneyStatus.REFUNDED and row.paid_at is not None
    assert "PAYMENT_PAID" in _events(rid)  # the capture is still on the record


def test_the_same_refund_delivered_again_in_a_different_body_counts_once(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 5_000)
    _refunded(client, order_id, 2_000, refund_id="rfnd_same")
    _refunded(client, order_id, 2_000, refund_id="rfnd_same")  # a new event id and body
    row = _row(rid)
    assert row.refunded_amount == 2_000 and row.refund_ids == ["rfnd_same"]
    assert _events(rid).count("PAYMENT_REFUNDED") == 1


def test_the_event_id_header_makes_a_redelivery_a_duplicate(client, agent_key):
    _, order_id = _allowed(client, agent_key)
    assert _captured_with_id(client, order_id, "evt_header_1")["status"] == "processed"
    assert _captured_with_id(client, order_id, "evt_header_1")["status"] == "duplicate"


def _captured_with_id(client, order_id, event_id):
    return _send(client, "payment.captured", event_id=event_id,
                 payment={"id": "pay_A", "order_id": order_id, "amount": 500_000})


def test_a_refund_never_counts_more_than_the_amount(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 5_000)
    _refunded(client, order_id, 9_000)
    assert _row(rid).refunded_amount == 5_000


def test_a_refund_found_by_razorpay_payment_id_alone(client, agent_key):
    rid, order_id = _allowed(client, agent_key, amount=5_000)
    _captured(client, order_id, 5_000, pay_id="pay_only")
    result = _send(client, "refund.processed",
                   refund={"id": "rfnd_1", "payment_id": "pay_only", "amount": 500_000})
    assert result["request_id"] == rid and result["money_status"] == "REFUNDED"


# ── Safety ──

def test_a_webhook_for_an_order_paytrust_did_not_create_changes_nothing(client, agent_key):
    rid, _ = _allowed(client, agent_key)
    result = _captured(client, "order_someone_else", 5_000)
    assert result["status"] == "processed" and "request_id" not in result
    assert _row(rid).money_status is None
    with db.session_scope() as session:
        assert session.scalar(select(WebhookEvent.status).where(WebhookEvent.event_id == result["event_id"])) \
            == "UNMATCHED"


def test_a_badly_signed_webhook_changes_nothing(client, agent_key):
    rid, order_id = _allowed(client, agent_key)
    raw = json.dumps({"id": "evt_bad", "event": "payment.captured",
                      "payload": {"payment": {"entity": {"id": "pay_X", "order_id": order_id}}}}).encode()
    resp = client.post("/v1/webhooks/razorpay", content=raw, headers={"X-Razorpay-Signature": "0" * 64})
    assert resp.status_code == 401 and _row(rid).money_status is None


def test_migration_links_existing_orders_to_their_payments(tmp_path, monkeypatch):
    """Upgrading copies each existing order's id into razorpay_order_id, skipping failed orders."""
    from alembic.config import Config

    from alembic import command
    from app.config import get_settings

    url = f"sqlite:///{(tmp_path / 'migrate.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()
    db.init_engine(url)
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    insert = text(
        "INSERT INTO payments (request_id, body_hash, source, user_id, agent_id, merchant_id, merchant_name, "
        "amount, currency, category, status, decision, risk_score, risk_level, reasons, policy_result, "
        "risk_result, simulation, \"order\", spend_day, processing_ms, created_at, updated_at) VALUES "
        "(:rid, 'h', 'api', 1, 1, 1, 'Shop', 100, 'INR', 'books', 'ALLOWED', 'ALLOW', 5, 'LOW', '[]', '{}', "
        "'{}', '{}', :order, '2026-12-01', 1.0, '2026-12-01', '2026-12-01')")
    try:
        command.upgrade(cfg, "0008")
        with db.get_engine().begin() as conn:
            conn.execute(insert, {"rid": "ok", "order": json.dumps({"id": "order_123", "status": "created"})})
            conn.execute(insert, {"rid": "err", "order": json.dumps({"status": "error", "error": "x"})})
            conn.execute(insert, {"rid": "none", "order": None})
        command.upgrade(cfg, "head")
        with db.get_engine().connect() as conn:
            rows = dict(conn.execute(text("SELECT request_id, razorpay_order_id FROM payments")).all())
            refunded = conn.execute(text("SELECT DISTINCT refunded_amount FROM payments")).scalars().all()
        assert rows == {"ok": "order_123", "err": None, "none": None} and refunded == [0]
        command.downgrade(cfg, "0008")  # and back down cleanly
    finally:
        db.get_engine().dispose()
        get_settings.cache_clear()
