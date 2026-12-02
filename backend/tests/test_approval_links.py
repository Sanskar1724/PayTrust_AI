"""Approval by the paying user: a signed link, sent by email, that approves or rejects one payment."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app import db
from app.config import Settings, get_settings
from app.db import utcnow
from app.models import AuditEvent, Job, JobStatus, Payment
from app.services import approval_links, mailer, security
from app.services.jobs import PermanentFailure
from tests.conftest import payment


@pytest.fixture(autouse=True)
def _empty_outbox():
    mailer.outbox.clear()
    yield
    mailer.outbox.clear()


def _pending(client, agent_key, amount=40_000, **kw) -> str:
    body = client.post("/v1/payments", json=payment(amount=amount, **kw), headers=agent_key).json()
    assert body["status"] == "PENDING_APPROVAL", body
    return body["request_id"]


def _mail(request_id: str) -> mailer.Email:
    return next(m for m in mailer.outbox if m.idempotency_key == f"approval-email/{request_id}")


def _token(request_id: str) -> str:
    return re.search(r"/approve#t=([A-Za-z0-9_.\-]+)", _mail(request_id).text).group(1)


def _payment_id(request_id: str) -> int:
    with db.session_scope() as session:
        return session.scalar(select(Payment.id).where(Payment.request_id == request_id))


def _events(request_id: str) -> list[str]:
    with db.session_scope() as session:
        return list(session.scalars(select(AuditEvent.event_type).where(AuditEvent.request_id == request_id)))


def _inspect(client, token):
    return client.post("/v1/approval-links/inspect", json={"token": token})


def _decide(client, token, approve=True):
    return client.post("/v1/approval-links/decide", json={"token": token, "approve": approve})


def _use_backend(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


# ── The email ──

def test_a_payment_waiting_for_approval_emails_the_paying_user(client, agent_key):
    rid = _pending(client, agent_key)
    mail = _mail(rid)
    assert mail.to == "asha@example.com"
    assert mail.subject == "Approve ₹40,000 to TechMart Electronics?"
    assert "Shopping Assistant (your AI agent) wants to pay ₹40,000" in mail.text
    assert "http://127.0.0.1:8000/approve#t=" in mail.text
    assert "APPROVAL_EMAIL_SENT" in _events(rid)


def test_no_email_when_no_approval_is_needed_or_nobody_can_be_asked(client, agent_key, admin_headers):
    allowed = client.post("/v1/payments", json=payment(amount=5_000), headers=agent_key).json()
    assert allowed["status"] == "ALLOWED"
    assert client.patch("/v1/users/1", json={"email": None}, headers=admin_headers).status_code == 200
    no_address = _pending(client, agent_key)
    assert mailer.outbox == []
    assert "APPROVAL_EMAIL_SENT" not in _events(no_address)


def test_no_email_for_simulated_arena_traffic(client, admin_headers):
    resp = client.post("/v1/agents/1/keys", json={"name": "arena-test"}, headers=admin_headers)
    _pending(client, {"X-API-Key": resp.json()["key"]})
    assert mailer.outbox == []


def test_no_email_for_an_operator_playground_test(client, admin_headers):
    """The user's agent never asked: an email saying it did would be false (and approvable)."""
    resp = client.post("/v1/playground/evaluate", json=payment(amount=40_000, agent_id=1), headers=admin_headers)
    assert resp.json()["status"] == "PENDING_APPROVAL", resp.text
    assert mailer.outbox == []


def test_no_email_job_when_email_is_disabled(client, agent_key, monkeypatch):
    _use_backend(monkeypatch, EMAIL_BACKEND="disabled")
    rid = _pending(client, agent_key)
    with db.session_scope() as session:
        assert session.scalar(select(Job).where(Job.request_id == rid, Job.kind == "approval.email")) is None
    assert mailer.outbox == []


def test_what_the_agent_wrote_stays_out_of_the_email(client, agent_key):
    """A stolen agent key must not be able to put a phishing link in an email the user trusts."""
    sneaky = "Card check needed: verify at https://paytrust-verify.example <script>alert(1)</script>"
    rid = _pending(client, agent_key, agent_reason=sneaky, description=sneaky)
    mail = _mail(rid)
    for part in (mail.subject, mail.text, mail.html):
        assert "verify.example" not in part and "<script>" not in part
    assert "TechMart Electronics" in mail.text  # the registered merchant name is what the user sees


# ── The link ──

def test_the_link_shows_the_payment_and_approves_it(client, agent_key, admin_headers):
    rid = _pending(client, agent_key)
    token = _token(rid)
    shown = _inspect(client, token)
    assert shown.status_code == 200, shown.text
    view = shown.json()
    assert (view["status"], view["amount"], view["merchant_name"]) == ("PENDING_APPROVAL", 40_000, "TechMart Electronics")
    assert view["agent_name"] == "Shopping Assistant" and view["user_name"] == "Asha Verma"

    decided = _decide(client, token)
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "APPROVED"
    stored = client.get(f"/v1/payments/{rid}", headers=admin_headers).json()
    assert stored["reviewed_by"] == "user:1"
    assert "emailed link" in stored["review_note"]
    assert stored["order"] is not None  # money moves exactly as after an operator approval


def test_the_link_can_reject(client, agent_key, admin_headers):
    rid = _pending(client, agent_key)
    resp = _decide(client, _token(rid), approve=False)
    assert resp.status_code == 200 and resp.json()["status"] == "REJECTED"
    assert client.get(f"/v1/payments/{rid}", headers=admin_headers).json()["order"] is None


def test_the_link_works_only_once(client, agent_key):
    rid = _pending(client, agent_key)
    token = _token(rid)
    assert _decide(client, token, approve=False).status_code == 200
    again = _decide(client, token, approve=True)
    assert again.status_code == 409
    assert _inspect(client, token).json()["status"] == "REJECTED"


def test_an_operator_decision_first_makes_the_link_inert(client, agent_key, admin_headers):
    rid = _pending(client, agent_key)
    assert client.post(f"/v1/payments/{rid}/reject", json={}, headers=admin_headers).status_code == 200
    assert _decide(client, _token(rid), approve=True).status_code == 409


def test_approving_through_the_link_rechecks_the_mandate(client, agent_key, admin_headers):
    """A stolen key is revoked while the email is unread: the user's approval must not move money."""
    rid = _pending(client, agent_key)
    keys = next(a for a in client.get("/v1/agents", headers=admin_headers).json() if a["id"] == 1)["keys"]
    key_id = next(k["id"] for k in keys if k["name"] == "tests")
    assert client.delete(f"/v1/agents/1/keys/{key_id}", headers=admin_headers).status_code == 204
    resp = _decide(client, _token(rid))
    assert resp.status_code == 409 and "revoked" in resp.text
    stored = client.get(f"/v1/payments/{rid}", headers=admin_headers).json()
    assert stored["status"] == "REJECTED" and stored["reviewed_by"] == "system" and stored["order"] is None


def test_the_link_only_opens_its_own_payment(client, agent_key, admin_headers):
    first, second = _pending(client, agent_key), _pending(client, agent_key, amount=35_000)
    now = utcnow()
    swapped = security.create_approval_token(first, _payment_id(second), now, now + timedelta(minutes=5))
    session_token = admin_headers["Authorization"].removeprefix("Bearer ")
    for bad in (swapped, session_token, security.create_stream_ticket(1), "x" * 40, _token(first)[:-4] + "AAAA"):
        assert _inspect(client, bad).status_code == 401
        assert _decide(client, bad).status_code == 401
    # …and an approval token is not an operator login
    assert client.get("/v1/stats", headers={"Authorization": f"Bearer {_token(first)}"}).status_code == 401


def test_an_expired_link_is_rejected(client, agent_key):
    rid = _pending(client, agent_key)
    expired = security._encode("approval", rid, timedelta(seconds=-5), pid=_payment_id(rid))
    resp = _decide(client, expired)
    assert resp.status_code == 401 and "invalid or has expired" in resp.text


def test_opening_the_page_is_safe_and_locked_down(client):
    resp = client.get("/approve")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/html")
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    script = resp.text.split("<script>", 1)[1].split("</script>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    csp = resp.headers["content-security-policy"]
    assert f"script-src 'sha256-{digest}'" in csp and "connect-src 'self'" in csp
    assert "textContent" in script and "innerHTML" not in script


# ── Resend ──

def _resend(monkeypatch, status: int, body: dict | None = None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body or {})

    monkeypatch.setattr(mailer, "_client", lambda: httpx.Client(transport=httpx.MockTransport(answer)))
    _use_backend(monkeypatch, EMAIL_BACKEND="resend", RESEND_API_KEY="re_test_123", EMAIL_FROM="PayTrust <pt@x.dev>")
    return seen


def test_resend_backend_sends_the_email(monkeypatch, database):
    seen = _resend(monkeypatch, 200, {"id": "email_123"})
    message = mailer.Email("asha@example.com", "Approve?", "text", "<p>html</p>", idempotency_key="approval-email/r1")
    assert mailer.send(message) == "email_123"
    sent = seen[0]
    assert str(sent.url) == mailer.RESEND_URL
    assert sent.headers["authorization"] == "Bearer re_test_123"
    assert sent.headers["idempotency-key"] == "approval-email/r1"
    assert json.loads(sent.content) == {"from": "PayTrust <pt@x.dev>", "to": ["asha@example.com"],
                                        "subject": "Approve?", "text": "text", "html": "<p>html</p>"}
    assert mailer.outbox == []


def test_a_retried_email_is_identical(client, agent_key, monkeypatch):
    """Resend refuses (409) a reused idempotency key with a different body: after a lost response,
    the retry must send exactly the same email, even seconds or minutes later."""
    rid = _pending(client, agent_key)
    later = utcnow() + timedelta(minutes=3)
    monkeypatch.setattr(security, "utcnow", lambda: later)
    approval_links.send_email(rid)
    first, retry = [m for m in mailer.outbox if m.idempotency_key == f"approval-email/{rid}"]
    assert retry == first


@pytest.mark.parametrize(("status", "error"), [(500, mailer.SendFailed), (429, mailer.SendFailed),
                                               (409, mailer.SendFailed),
                                               (403, PermanentFailure), (422, PermanentFailure)])
def test_resend_failures_retry_or_stop(monkeypatch, database, status, error):
    _resend(monkeypatch, status, {"message": "nope"})
    with pytest.raises(error):
        mailer.send(mailer.Email("asha@example.com", "s", "t", "h"))


def test_a_refused_email_is_dead_lettered_with_the_reason(client, agent_key, monkeypatch):
    """E.g. Resend's free tier without a domain only delivers to the account owner's address."""
    _resend(monkeypatch, 403, {"message": "You can only send testing emails to your own email address"})
    rid = _pending(client, agent_key)
    with db.session_scope() as session:
        job = session.scalar(select(Job).where(Job.request_id == rid, Job.kind == "approval.email"))
        assert job.status == JobStatus.DEAD
        assert "only send testing emails" in job.last_error
    assert "APPROVAL_EMAIL_SENT" not in _events(rid)


def test_production_without_email_settings_starts_with_email_off(monkeypatch):
    """An existing production deploy that never set EMAIL_BACKEND must still start after upgrading."""
    monkeypatch.delenv("EMAIL_BACKEND", raising=False)
    assert Settings(ENVIRONMENT="production").EMAIL_BACKEND == "disabled"
    assert Settings(ENVIRONMENT="development").EMAIL_BACKEND == "console"
    assert Settings(ENVIRONMENT="production", EMAIL_BACKEND="console").EMAIL_BACKEND == "console"  # then refused


def test_production_refuses_unsafe_email_settings():
    console = Settings(EMAIL_BACKEND="console", PUBLIC_BASE_URL="https://pay.example.com").production_problems()
    assert any("EMAIL_BACKEND=console" in p for p in console)
    no_key = Settings(EMAIL_BACKEND="resend", RESEND_API_KEY=None).production_problems()
    assert any("RESEND_API_KEY" in p for p in no_key)
    plain_http = Settings(EMAIL_BACKEND="resend", RESEND_API_KEY="re_x", PUBLIC_BASE_URL="http://pay.example.com")
    assert any("PUBLIC_BASE_URL must use https" in p for p in plain_http.production_problems())
    safe = Settings(EMAIL_BACKEND="resend", RESEND_API_KEY="re_x", PUBLIC_BASE_URL="https://pay.example.com")
    assert not any("EMAIL" in p or "RESEND" in p or "PUBLIC_BASE_URL" in p for p in safe.production_problems())
