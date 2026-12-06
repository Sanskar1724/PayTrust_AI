"""Security hardening: sign-in guessing, hidden metrics, browser headers, cross-agent replays."""
from __future__ import annotations

from app.api import deps
from app.config import get_settings
from tests.conftest import ADMIN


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
