"""Showcase live traffic: payments keep arriving while the server is awake, faster while someone watches."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import db
from app.db import utcnow
from app.models import AuditEvent, Payment, PaymentStatus
from app.services import mailer, showcase, showcase_history, showcase_live


@pytest.fixture
def world(client):
    with db.session_scope() as session:
        showcase.setup(session)


def _samples() -> list[Payment]:
    with db.session_scope() as session:
        rows = list(session.scalars(select(Payment).where(Payment.source == showcase_history.SOURCE)))
        session.expunge_all()
        return rows


def _run(live: showcase_live.LiveTraffic, start, minutes: int, watched: bool) -> int:
    """Tick every 5 seconds for `minutes`, as the server's loop does."""
    return sum(live.tick(start + timedelta(seconds=s), watched=watched) for s in range(0, minutes * 60, 5))


def test_the_server_can_tell_whether_anyone_is_watching(client):
    assert showcase_live.someone_watching() is False  # no live feed open in this test


def test_someone_watching_sees_payments_arrive(world):
    mailer.outbox.clear()
    began = utcnow()
    live = showcase_live.LiveTraffic(seed=1724)

    added = _run(live, began, 30, watched=True)  # one every 20 to 60 seconds, plus retry loops

    rows = _samples()
    assert 30 <= added == len(rows) <= 120
    assert all(p.created_at >= began - timedelta(seconds=1) for p in rows)  # happening now, not backdated
    assert {"ALLOW", "ASK_USER", "DENY"} <= {p.decision for p in rows}
    assert mailer.outbox == []


def test_the_reviewer_answers_approvals_while_you_watch(world):
    live = showcase_live.LiveTraffic(seed=1724)
    _run(live, utcnow(), 30, watched=True)

    asked = [p for p in _samples() if p.decision == "ASK_USER"]
    reviewed = [p for p in asked if p.reviewed_at]
    assert reviewed and all(p.reviewed_by in (f"operator:{showcase.REVIEWER_EMAIL}", "system") for p in reviewed)
    assert {p.status for p in asked} <= {PaymentStatus.APPROVED, PaymentStatus.REJECTED,
                                         PaymentStatus.PENDING_APPROVAL}


def test_nobody_watching_means_the_quieter_everyday_pace(world):
    busy_hour = utcnow().replace(hour=8, minute=0, second=0, microsecond=0)  # 13:30 in India
    live = showcase_live.LiveTraffic(seed=1724)

    assert _run(live, busy_hour, 30, watched=False) <= 30  # about 10 an hour at the busiest time


def test_a_wake_up_fill_does_not_repeat_what_live_traffic_covered(world):
    start = utcnow()
    showcase_history.fill(now=start, seed=1)
    live = showcase_live.LiveTraffic(seed=1724)
    _run(live, start, 5, watched=True)
    newest_live = max(p.created_at for p in _samples())

    showcase_history.fill(now=start + timedelta(hours=3), seed=2)

    with db.session_scope() as session:
        since = session.scalar(select(AuditEvent).where(AuditEvent.event_type == showcase_history.FILLED)
                               .order_by(AuditEvent.id.desc())).data["since"]
    assert datetime.fromisoformat(since) >= newest_live  # picked up where live traffic stopped
    assert [p for p in _samples() if p.created_at > newest_live]
