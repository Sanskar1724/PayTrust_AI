"""Showcase mode (SHOWCASE=true): turns an instance into a public demo.

* A rich world on top of the small demo seed: 40 payers, 4 agents, 15 merchants, and policies that use
  every rule PayTrust has (weekly and monthly limits, category and merchant caps, allowed hours and
  days, user budgets). Built once; later starts find it and add nothing.
* A one-click visitor account: a viewer, so it can look at everything and change nothing. It has a
  random, never-shown password, so the only way in is the demo button (POST /v1/auth/demo).
* A fictional reviewer who answers the sample approvals (services/showcase_history.py). It can't sign in
  either: random, never-shown password.
* Read-only accounts see real email addresses masked ("s***@gmail.com") in every JSON response
  (`mask_emails`, applied by main.ShowcasePrivacyMiddleware): the team's own sign-ins and reviews
  show up in the audit log, and a public demo must not publish them.

Everything here is fictional: names, @example.com addresses (a reserved domain) and merchants.
"""
from __future__ import annotations

import random
import re
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.log import get_logger
from app.models import Agent, Merchant, Operator, Policy, Role, User
from app.services.security import hash_password, new_webhook_secret

logger = get_logger("showcase")

VISITOR_EMAIL = "demo@example.com"
VISITOR_NAME = "Demo visitor"
REVIEWER_EMAIL = "rohan.ops@example.com"
REVIEWER_NAME = "Rohan Mehta"
BLOCKED = ["gambling", "financial_products"]

AGENTS = {  # categories come from schemas.CATEGORIES
    "Shopping Assistant": ("Buys electronics, books and clothes for the user", ["electronics", "books", "fashion"]),
    "Travel Planner": ("Books trips and travel extras", ["travel"]),
    "Grocery Genie": ("Orders groceries and meals", ["grocery", "food"]),
    "Commute Bot": ("Pays for cab rides and fuel", ["travel", "fuel"]),
}

MERCHANTS = [  # (name, category, risk tier); the first six are the small demo seed's
    ("TechMart Electronics", "electronics", "standard"),
    ("BookHaven", "books", "standard"),
    ("TravelEase", "travel", "standard"),
    ("FreshCart", "grocery", "standard"),
    ("BetZone", "gambling", "high"),
    ("QuickLoans Direct", "financial_products", "high"),
    ("GadgetHub", "electronics", "standard"),
    ("StyleKart", "fashion", "standard"),
    ("SkyHigh Airways", "travel", "standard"),
    ("StayEasy Hotels", "travel", "standard"),
    ("UrbanRide", "travel", "standard"),
    ("DailyBasket", "grocery", "standard"),
    ("QuickBite", "food", "standard"),
    ("FuelPoint", "fuel", "standard"),
    ("CoinFlip Exchange", "financial_products", "high"),
]

FIRST_NAMES = [
    "Aarav", "Priya", "Kabir", "Ananya", "Vihaan", "Diya", "Arjun", "Meera", "Ishaan", "Saanvi",
    "Reyansh", "Kavya", "Aditya", "Nisha", "Rahul", "Pooja", "Siddharth", "Tara", "Karan", "Neha",
    "Dev", "Riya", "Yash", "Sneha", "Nikhil", "Aisha", "Manav", "Ira", "Varun", "Zoya",
    "Harsh", "Anika", "Rohit", "Simran", "Kunal", "Lavanya", "Omkar", "Gauri",
]
LAST_NAMES = ["Sharma", "Iyer", "Patel", "Reddy", "Nair", "Kulkarni", "Gupta", "Das", "Joshi", "Menon",
              "Bose", "Khan", "Singh", "Rao", "Deshmukh", "Chopra", "Pillai", "Banerjee", "Shetty"]


def _round(value: float, step: int = 500) -> int:
    return max(step, int(round(value / step)) * step)


def _policy(rng: random.Random, agent_name: str) -> dict:
    """One user+agent policy, sized for what that agent buys, with a mix of the optional rules."""
    allowed = AGENTS[agent_name][1]
    if agent_name == "Shopping Assistant":
        daily = rng.choice([20_000, 30_000, 50_000, 75_000, 1_00_000])
        p = {"daily_limit": daily, "max_transaction": _round(daily * rng.choice([0.5, 0.6, 0.8]), 1000)}
        p["approval_threshold"] = _round(p["max_transaction"] * rng.choice([0.4, 0.5, 0.6]), 1000)
        if rng.random() < 0.5:
            p["category_limits"] = {"fashion": rng.choice([5_000, 8_000, 10_000])}
        if rng.random() < 0.3:
            p["merchant_limits"] = {"TechMart Electronics": _round(daily * 0.6, 1000)}
        if rng.random() < 0.5:
            p["weekly_limit"] = daily * 3
    elif agent_name == "Travel Planner":
        daily = rng.choice([1_00_000, 1_50_000, 2_00_000])
        p = {"daily_limit": daily, "max_transaction": _round(daily * 0.75, 1000),
             "approval_threshold": rng.choice([30_000, 40_000, 50_000])}
        if rng.random() < 0.7:
            p["monthly_limit"] = rng.choice([2_00_000, 3_00_000, 4_00_000])
        if rng.random() < 0.3:
            p["merchant_limits"] = {"SkyHigh Airways": _round(daily * 0.5, 1000)}
    elif agent_name == "Grocery Genie":
        daily = rng.choice([3_000, 5_000, 8_000])
        p = {"daily_limit": daily, "max_transaction": _round(daily * 0.6), "approval_threshold": _round(daily * 0.4)}
        if rng.random() < 0.5:
            p["allowed_from"], p["allowed_until"] = rng.choice([("07:00", "22:00"), ("08:00", "23:00")])
        if rng.random() < 0.4:
            p["category_limits"] = {"food": rng.choice([1_000, 1_500, 2_000])}
        if rng.random() < 0.4:
            p["weekly_limit"] = daily * 4
    else:  # Commute Bot
        daily = rng.choice([2_000, 3_000, 5_000])
        p = {"daily_limit": daily, "max_transaction": _round(daily * 0.8), "approval_threshold": _round(daily * 0.5)}
        if rng.random() < 0.5:
            p["allowed_days"] = rng.choice([["mon", "tue", "wed", "thu", "fri"],
                                            ["mon", "tue", "wed", "thu", "fri", "sat"]])
        if rng.random() < 0.4:
            p["allowed_from"], p["allowed_until"] = "06:00", "22:00"
        if rng.random() < 0.3:
            p["merchant_limits"] = {"UrbanRide": _round(daily * 0.6)}
        if rng.random() < 0.5:
            p["weekly_limit"] = daily * 4
            p["monthly_limit"] = daily * 15
    return p | {"allowed_categories": list(allowed), "blocked_categories": list(BLOCKED)}


def setup(session: Session) -> None:
    """Add whatever part of the showcase world is missing, and the visitor account."""
    agents = {a.name: a for a in session.scalars(select(Agent).where(Agent.name.in_(AGENTS)))}
    for name, (description, _) in AGENTS.items():
        if name not in agents:
            agents[name] = Agent(name=name, description=description, webhook_secret=new_webhook_secret())
            session.add(agents[name])
    known = set(session.scalars(select(Merchant.name).where(Merchant.name.in_([m[0] for m in MERCHANTS]))))
    session.add_all(Merchant(name=n, category=c, risk_tier=t) for n, c, t in MERCHANTS if n not in known)

    rng = random.Random(1724)  # the same world every time, so a rebuilt database looks the same
    existing = set(session.scalars(select(User.external_ref).where(User.external_ref.like("showcase-%"))))
    added = 0
    for i, first in enumerate(FIRST_NAMES, 1):
        last = LAST_NAMES[(i * 7) % len(LAST_NAMES)]
        ref = f"showcase-{i:02d}"
        has_budget = rng.random() < 0.3
        daily_budget = rng.choice([50_000, 1_00_000, 1_50_000])
        picked = rng.sample(sorted(AGENTS), k=rng.choice([1, 2, 2, 3]))
        policies = [(name, _policy(rng, name)) for name in picked]
        if ref in existing:
            continue  # the random draws above still ran, so the users after it get the same rules
        user = User(name=f"{first} {last}", email=f"{first}.{last}@example.com".lower(), external_ref=ref)
        if has_budget:
            user.daily_budget, user.weekly_budget, user.monthly_budget = (
                daily_budget, daily_budget * 3, daily_budget * 8)
        session.add(user)
        session.flush()
        for name, fields in policies:
            session.add(Policy(user_id=user.id, agent_id=agents[name].id, updated_by="showcase", **fields))
        added += 1

    visitor(session)
    if session.scalar(select(Operator).where(Operator.email == REVIEWER_EMAIL)) is None:
        session.add(Operator(email=REVIEWER_EMAIL, name=REVIEWER_NAME, role=Role.REVIEWER,
                             password_hash=hash_password(secrets.token_urlsafe(32))))
    session.flush()
    if added:
        logger.info(f"Showcase world: added {added} payers and their policies")


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def mask_emails(text: str) -> str:
    """Hide real addresses ("s***@gmail.com"); the fictional @example.com ones stay readable."""
    def _mask(match: re.Match) -> str:
        local, domain = match.group(0).split("@", 1)
        return match.group(0) if domain.lower() == "example.com" else f"{local[0]}***@{domain}"
    return _EMAIL.sub(_mask, text)


def visitor(session: Session) -> Operator:
    """The shared read-only demo account (created on first use)."""
    operator = session.scalar(select(Operator).where(Operator.email == VISITOR_EMAIL))
    if operator is None:
        operator = Operator(email=VISITOR_EMAIL, name=VISITOR_NAME, role=Role.VIEWER,
                            password_hash=hash_password(secrets.token_urlsafe(32)))
        session.add(operator)
    operator.role = Role.VIEWER  # a public button must never hand out more than read access
    session.flush()
    return operator
