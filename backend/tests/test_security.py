"""Security hardening: sign-in guessing, hidden metrics, browser headers, cross-agent replays."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.api import deps
from app.config import get_settings
from tests.conftest import ADMIN, payment


def _use(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    deps.reset_limiter()


def test_sign_in_attempts_are_limited_per_email(client, monkeypatch):
    _use(monkeypatch, LOGIN_RATE_LIMIT_ATTEMPTS="3", LOGIN_RATE_LIMIT_WINDOW_SECONDS="3600")
    for _ in range(3):
        assert client.post("/v1/auth/login", json={"email": ADMIN[0], "password": "guess"}).status_code == 401
    # Over the limit even the right password is refused, so guessing gains nothing.
    blocked = client.post("/v1/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    # The limit is per email: another account is unaffected, and normal API traffic keeps its own limit.
    assert client.post("/v1/auth/login", json={"email": "someone@example.com", "password": "x"}).status_code == 401


def test_metrics_are_hidden_in_production(client, monkeypatch):
    assert client.get("/metrics").status_code == 200  # development / tests: open
    _use(monkeypatch, ENVIRONMENT="production")
    assert client.get("/metrics").status_code == 404


def test_metrics_need_the_token_when_one_is_set(client, monkeypatch):
    _use(monkeypatch, ENVIRONMENT="production", METRICS_TOKEN="scrape-me-0123456789")
    assert client.get("/metrics").status_code == 404
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-me-0123456789"})
    assert ok.status_code == 200 and "paytrust_http_requests_total" in ok.text


def test_security_headers(client, monkeypatch):
    dev = client.get("/health").headers
    assert dev["x-frame-options"] == "DENY" and dev["x-content-type-options"] == "nosniff"
    assert "camera=()" in dev["permissions-policy"]
    assert "strict-transport-security" not in dev  # local http: HSTS would only get in the way
    _use(monkeypatch, ENVIRONMENT="production")
    assert client.get("/health").headers["strict-transport-security"].startswith("max-age=31536000")


def test_console_page_allows_only_its_own_scripts(database, tmp_path, monkeypatch):
    from app import main

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id='root'></div>", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    with TestClient(main.create_app(manage_schema=False)) as c:
        page = c.get("/payments/req_123")
        approve = c.get("/approve")
    csp = page.headers["content-security-policy"]
    assert page.status_code == 200 and "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-eval" not in csp and "script-src 'self' 'unsafe-inline'" not in csp
    assert "script-src 'sha256-" in approve.headers["content-security-policy"]  # the approval page keeps its own


def test_another_agents_key_cannot_replay_a_request_id(client, admin_headers, agent_key):
    body = payment()
    assert client.post("/v1/payments", json=body, headers=agent_key).status_code == 201
    other = client.post("/v1/agents/2/keys", json={"name": "other"}, headers=admin_headers).json()["key"]
    # Agent 2 knows agent 1's full request and replays it, naming agent 1: it must not get the payment back.
    stolen = client.post("/v1/payments", json=body | {"agent_id": 1}, headers={"X-API-Key": other})
    assert stolen.status_code == 409 and "decision" not in stolen.text
    # The agent that made the payment still gets its idempotent replay.
    again = client.post("/v1/payments", json=body, headers=agent_key)
    assert again.status_code == 200 and again.json()["request_id"] == body["request_id"]
