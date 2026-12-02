"""Approval by the paying user: a signed link, sent by email, to approve or reject one payment.

When a payment needs a person's OK (ASK_USER), the user whose money it is gets an email with a
link to /approve#t=<token>. The token sits after '#', and browsers never send that part to a
server, so it cannot end up in access or proxy logs; the page sends it in a request body.

A link works for one payment only, only while that payment is waiting, and never after its
approval expires. Approving through it runs the same mandate re-check as an operator approval.
What the agent wrote never goes in the email; the page shows it as plain text, never as markup.
"""
from __future__ import annotations

import html
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope, utcnow
from app.errors import Unauthorized
from app.log import get_logger
from app.models import Agent, Payment, PaymentStatus, User
from app.services import audit, mailer
from app.services.security import create_approval_token, decode_approval_token

logger = get_logger("approval_links")

INVALID_LINK = "This approval link is invalid or has expired."


def should_email(user: User | None, source: str) -> bool:
    """Only real agent requests: an operator's Playground test or simulated Arena traffic would tell the
    user "your agent wants to pay" when it never asked. A user without an email can't be asked."""
    return (get_settings().EMAIL_BACKEND != "disabled" and source == "api"
            and user is not None and bool(user.email))


def link_for(payment: Payment) -> str:
    token = create_approval_token(payment.request_id, payment.id, payment.created_at, payment.expires_at)
    return f"{get_settings().PUBLIC_BASE_URL.rstrip('/')}/approve#t={token}"


# ── The email ──

def money(amount: int, currency: str = "INR") -> str:
    """₹1,00,000 (Indian digit grouping) for INR; 'USD 1,000' otherwise."""
    if currency != "INR":
        return f"{currency} {amount:,}"
    digits = str(amount)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join(groups + [tail])


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def compose(payment: Payment, user: User, agent: Agent | None, link: str) -> mailer.Email:
    """Only facts PayTrust controls go in the email: amount, registered merchant and agent names, the
    validated category. What the agent wrote (description, reason, a claimed merchant name inside the
    reasons) could carry a phishing link in an email the user trusts, so it is shown only on the page,
    as plain text."""
    s = get_settings()
    amount = money(payment.amount, payment.currency)
    merchant = _one_line(payment.merchant_name, 160)  # the registered name, never the agent's claim
    agent_name = _one_line(agent.name, 120) if agent else f"Agent {payment.agent_id}"
    expires = payment.expires_at.astimezone(ZoneInfo(s.SPEND_TIMEZONE)).strftime("%H:%M")
    greeting = f"Hi {_one_line(user.name, 120)},"

    subject = f"Approve {amount} to {merchant}?"
    text_lines = [
        greeting, "",
        f"{agent_name} (your AI agent) wants to pay {amount} to {merchant} ({payment.category}).",
        "PayTrust needs your OK first. The link shows the details and why it is asking.",
        "", "Approve or reject it here:", link, "",
        f"The link works only for this payment and expires at {expires} ({s.SPEND_TIMEZONE}).",
        "Nothing is paid unless you approve. If you don't recognise this payment, reject it.",
        "", "PayTrust",
    ]

    e = html.escape
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.5;color:#1a1a1a;'
        'max-width:520px">'
        f'<p style="margin:0 0 12px">{e(greeting)}</p>'
        f'<p style="margin:0 0 12px"><b>{e(agent_name)}</b> (your AI agent) wants to pay '
        f'<b>{e(amount)}</b> to <b>{e(merchant)}</b> ({e(payment.category)}).</p>'
        '<p style="margin:0 0 12px">PayTrust needs your OK first. The link shows the details and why it is '
        'asking.</p>'
        f'<p style="margin:20px 0"><a href="{e(link, quote=True)}" style="background:#1f5eff;color:#ffffff;'
        'padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:bold">Review the payment</a></p>'
        f'<p style="margin:0 0 12px;color:#555;font-size:13px">The link works only for this payment and expires at '
        f"{e(expires)} ({e(s.SPEND_TIMEZONE)}). Nothing is paid unless you approve. If you don't recognise this "
        "payment, reject it.</p>"
        '<p style="margin:0;color:#555;font-size:13px">PayTrust</p></div>'
    )
    return mailer.Email(to=user.email, subject=subject, text="\n".join(text_lines), html=html_body,
                        idempotency_key=f"approval-email/{payment.request_id}")


def send_email(request_id: str) -> str:
    """Email the paying user their approval link (the `approval.email` job). Idempotent: a payment
    that is no longer waiting, or a user without an email, is skipped."""
    with session_scope() as session:
        payment = session.scalar(select(Payment).where(Payment.request_id == request_id))
        if (payment is None or payment.status != PaymentStatus.PENDING_APPROVAL or payment.expires_at is None
                or payment.expires_at <= utcnow()):
            return "skipped"
        user = session.get(User, payment.user_id)
        if user is None or not user.email:
            return "skipped"
        message = compose(payment, user, session.get(Agent, payment.agent_id), link_for(payment))
    result = mailer.send(message)
    if result == "disabled":
        return result
    with session_scope() as session:
        audit.record(session, "system", "APPROVAL_EMAIL_SENT", request_id, to=message.to,
                     backend=get_settings().EMAIL_BACKEND)
    logger.info(f"{request_id} approval link emailed to user {payment.user_id}")
    return result


# ── The link ──

def _payment_for(session: Session, token: str) -> Payment:
    claims = decode_approval_token(token)
    if not claims:
        raise Unauthorized(INVALID_LINK)
    payment = session.scalar(select(Payment).where(Payment.request_id == claims.get("sub")))
    if payment is None or payment.id != claims.get("pid"):
        raise Unauthorized(INVALID_LINK)
    return payment


def _view(session: Session, payment: Payment) -> dict[str, Any]:
    agent = session.get(Agent, payment.agent_id)
    user = session.get(User, payment.user_id)
    return {
        "request_id": payment.request_id,
        "status": payment.status,
        "amount": payment.amount,
        "currency": payment.currency,
        "merchant_name": payment.merchant_name,
        "category": payment.category,
        "description": payment.description,
        "agent_name": agent.name if agent else None,
        "agent_reason": payment.agent_reason,
        "reasons": list(payment.reasons or []),
        "user_name": user.name if user else None,
        "expires_at": payment.expires_at,
        "reviewed_at": payment.reviewed_at,
    }


def view(token: str) -> dict[str, Any]:
    """What the link holder sees: the payment they are asked about and whether it still waits."""
    with session_scope() as session:
        return _view(session, _payment_for(session, token))


def decide(token: str, approve: bool) -> dict[str, Any]:
    """Approve or reject through the link. Same rules as an operator review (approvals.review):
    only a waiting, unexpired payment, and an approval re-checks the mandate first."""
    from app.services import approvals

    with session_scope() as session:
        payment = _payment_for(session, token)
        request_id, user_id = payment.request_id, payment.user_id
    verb = "Approved" if approve else "Rejected"
    approvals.review(request_id, approve, f"user:{user_id}", f"{verb} by the user through the emailed link")
    with session_scope() as session:
        return _view(session, session.scalar(select(Payment).where(Payment.request_id == request_id)))
