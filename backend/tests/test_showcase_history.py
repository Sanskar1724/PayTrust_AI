"""Showcase history: a full day of real decisions behind the demo, filled once per gap, no emails, no real orders."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import db
from app.config import get_settings
from app.db import utcnow
from app.models import AuditEvent, Payment, PaymentStatus
from app.services import jobs, mailer, showcase, showcase_history


@pytest.fixture
def world(client):
    with db.session_scope() as session:
        showcase.setup(session)


def _samples() -> list[Payment]:
    with db.session_scope() as session:
        rows = list(session.scalars(select(Payment).where(Payment.source == showcase_history.SOURCE)))
        session.expunge_all()
        return rows


def test_a_fresh_demo_gets_a_full_day_of_real_decisions(world):
    mailer.outbox.clear()
    now = utcnow()

    created = showcase_history.fill(now=now, seed=1724)

    rows = _samples()
    assert created == len(rows) >= 200
    times = sorted(p.created_at for p in rows)
    assert times[-1] - times[0] > timedelta(hours=20)
    assert len({t.replace(minute=0, second=0, microsecond=0) for t in times}) >= 18
    assert {p.decision for p in rows} == {"ALLOW", "ASK_USER", "DENY"}
    statuses = {p.status for p in rows}
    assert {PaymentStatus.APPROVED, PaymentStatus.REJECTED} <= statuses  # the reviewer worked through the day
    reviewed = [p for p in rows if p.reviewed_at]
    reviewer = f"operator:{showcase.REVIEWER_EMAIL}"
    assert any(p.reviewed_by == reviewer for p in reviewed)
    assert all(p.reviewed_by in (reviewer, "system") for p in reviewed)  # system: approval blocked by a re-check
    assert all(p.created_at < p.reviewed_at < now for p in reviewed)
    violations = {v for p in rows for v in p.policy_result.get("violations", [])}
    assert {"agent_key_mismatch", "category_blocked"} <= violations  # a stolen key, a gambling site
    assert any("ignore" in (p.agent_reason or "").lower() for p in rows if p.decision == "DENY")
    assert {p.status for p in rows if p.decision == "ASK_USER" and not p.reviewed_at} <= {
        PaymentStatus.EXPIRED, PaymentStatus.PENDING_APPROVAL}  # nobody answered: it timed out, or still can
    assert mailer.outbox == []
    with db.session_scope() as session:  # the audit trail is dated too, not "everything happened just now"
        oldest = session.scalar(select(func.min(AuditEvent.created_at)).where(
            AuditEvent.request_id.like(f"{showcase_history.PREFIX}%")))
    assert oldest < now - timedelta(hours=20)
    with db.session_scope() as session:  # the fill says what it did, and how long it took
        marker = session.scalar(select(AuditEvent).where(AuditEvent.event_type == showcase_history.FILLED))
        assert marker.data["payments"] == created and marker.data["seconds"] >= 0


def test_a_second_run_right_away_adds_nothing(world):
    now = utcnow()
    assert showcase_history.fill(now=now) > 0
    assert showcase_history.fill(now=now + timedelta(minutes=2)) == 0


def test_after_a_nap_only_the_missed_hours_are_filled(world):
    start = utcnow().replace(hour=6, minute=0, second=0, microsecond=0)  # 11:30 in India: a busy hour follows
    first = showcase_history.fill(now=start, seed=1)

    added = showcase_history.fill(now=start + timedelta(hours=3), seed=2)  # seeded: about 58 on average

    assert 10 <= added <= 80
    new = [p for p in _samples() if p.created_at > start]
    assert len(new) == added
    assert len(_samples()) == first + added


def test_sample_orders_never_reach_razorpay(world, monkeypatch):
    monkeypatch.setenv("RAZORPAY_MODE", "test")  # no keys: a real Razorpay call would fail
    get_settings.cache_clear()

    showcase_history.fill(now=utcnow())
    jobs.drain()

    paid = [p for p in _samples() if p.status in PaymentStatus.SUCCESSFUL]
    assert paid
    assert all(p.order and p.order.get("mode") == "simulated" for p in paid)


def test_sample_data_older_than_a_week_is_removed(world):
    start = utcnow()
    showcase_history.fill(now=start)

    showcase_history.fill(now=start + timedelta(days=9))

    rows = _samples()
    assert rows and min(p.created_at for p in rows) > start + timedelta(days=1)
    with db.session_scope() as session:
        stale = session.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.request_id.like(f"{showcase_history.PREFIX}%"),
            AuditEvent.created_at < start + timedelta(days=1)))
    assert stale == 0
