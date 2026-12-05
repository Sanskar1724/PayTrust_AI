"""Showcase mode for a public demo: a rich world, and a one-click visitor login that can look but not touch."""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app import db
from app.config import get_settings
from app.models import Agent, Merchant, Policy, User
from app.services import showcase

PLAYGROUND = {"request_id": "pg_demo_1", "user_id": 1, "agent_id": 1, "merchant_id": 2,
              "merchant_name": "BookHaven", "amount": 500, "category": "books"}


@pytest.fixture
def showcase_on(monkeypatch):
    monkeypatch.setenv("SHOWCASE", "true")
    get_settings.cache_clear()


def _counts() -> tuple[int, int, int, int]:
    with db.session_scope() as session:
        return tuple(session.scalar(select(func.count()).select_from(m)) for m in (User, Agent, Merchant, Policy))


def test_the_showcase_world_is_rich_and_built_once(client):
    with db.session_scope() as session:
        showcase.setup(session)
    users, agents, merchants, policies = _counts()
    assert (users, agents, merchants) == (40, 4, 15)
    assert policies >= 60

    with db.session_scope() as session:
        showcase.setup(session)
    assert _counts() == (users, agents, merchants, policies)


def test_the_console_can_load_the_whole_showcase_world(client, admin_headers):
    with db.session_scope() as session:
        showcase.setup(session)
    for path in ("/v1/users", "/v1/agents", "/v1/merchants", "/v1/policies"):
        resp = client.get(path, headers=admin_headers)
        assert resp.status_code == 200, f"{path}: {resp.text[:300]}"


def test_the_showcase_policies_use_every_kind_of_rule(client):
    with db.session_scope() as session:
        showcase.setup(session)
        policies = list(session.scalars(select(Policy)))
        budgets = session.scalar(select(func.count()).select_from(User).where(User.daily_budget.is_not(None)))
    assert any(p.weekly_limit for p in policies)
    assert any(p.monthly_limit for p in policies)
    assert any(p.category_limits for p in policies)
    assert any(p.merchant_limits for p in policies)
    assert any(p.allowed_from and p.allowed_until for p in policies)
    assert any(p.allowed_days for p in policies)
    assert budgets >= 5


def test_the_demo_login_is_off_unless_showcase_is_on(client):
    assert client.get("/v1/auth/demo").json()["enabled"] is False
    assert client.post("/v1/auth/demo").status_code == 404


def test_the_demo_visitor_can_look_but_not_touch(client, showcase_on):
    info = client.get("/v1/auth/demo").json()
    assert info["enabled"] is True

    resp = client.post("/v1/auth/demo")
    assert resp.status_code == 200, resp.text
    assert resp.json()["operator"]["role"] == "viewer"
    assert resp.json()["operator"]["email"] == info["email"]
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    for path in ("/v1/stats", "/v1/payments", "/v1/policies", "/v1/audit", "/v1/agents", "/v1/users"):
        assert client.get(path, headers=headers).status_code == 200, path
    assert client.post("/v1/playground/evaluate", headers=headers, json=PLAYGROUND).status_code == 403
    assert client.post("/v1/payments/pg_demo_1/approve", headers=headers).status_code == 403
    assert client.get("/v1/operators", headers=headers).status_code == 403  # never the team's emails

    # A second visitor gets the same read-only account, not a new one.
    again = client.post("/v1/auth/demo").json()["operator"]
    assert again["id"] == resp.json()["operator"]["id"]
