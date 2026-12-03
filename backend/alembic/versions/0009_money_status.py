"""payments: what happened to the money (PAID / FAILED / REFUNDED), from Razorpay webhooks

Existing payments get no money status (nothing reported yet) and nothing refunded.
Payments that already have an order get its id copied into razorpay_order_id, so webhooks
for them can still be matched.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03 12:00:00
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('razorpay_order_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('razorpay_payment_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('money_status', sa.String(length=12), nullable=True))
        batch_op.add_column(sa.Column('refunded_amount', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('refund_ids', JSONType, nullable=True))
        batch_op.create_index(batch_op.f('ix_payments_razorpay_order_id'), ['razorpay_order_id'], unique=False)

    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, \"order\" FROM payments WHERE \"order\" IS NOT NULL")).all()
    for payment_id, order in rows:
        if isinstance(order, str):  # SQLite hands back text; PostgreSQL JSONB a dict, or None for a JSON null
            order = json.loads(order)
        if not isinstance(order, dict):
            continue
        order_id = order.get("id")
        if order_id and order.get("status") != "error":
            conn.execute(sa.text("UPDATE payments SET razorpay_order_id = :oid WHERE id = :id"),
                         {"oid": str(order_id)[:64], "id": payment_id})


def downgrade() -> None:
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_payments_razorpay_order_id'))
        batch_op.drop_column('refund_ids')
        batch_op.drop_column('paid_at')
        batch_op.drop_column('refunded_amount')
        batch_op.drop_column('money_status')
        batch_op.drop_column('razorpay_payment_id')
        batch_op.drop_column('razorpay_order_id')
