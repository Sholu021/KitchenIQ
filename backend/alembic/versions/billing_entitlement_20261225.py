"""Isolate provider modes and record verified paid invoice entitlements."""

from alembic import op
import sqlalchemy as sa

revision = "billing_entitlement_20261225"
down_revision = "billing_webhook_order_20261222"
branch_labels = None
depends_on = None


def upgrade():
    for name, kind in (
        ("billing_mode", sa.String(10)), ("provider_plan_id", sa.String(100)),
        ("amount_paise", sa.Integer()), ("currency", sa.String(3)),
        ("paid_through", sa.DateTime(timezone=True)),
    ):
        op.add_column("billing_subscriptions", sa.Column(name, kind, nullable=True))
    op.add_column("billing_webhook_events", sa.Column("body_digest", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_billing_webhook_body_digest", "billing_webhook_events", ["body_digest"])
    op.create_table(
        "billing_payments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("billing_subscriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("billing_mode", sa.String(10), nullable=False),
        sa.Column("provider_payment_id", sa.String(100), nullable=False),
        sa.Column("provider_invoice_id", sa.String(100), nullable=False),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("paid_through", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("billing_mode", "provider_payment_id", name="uq_billing_payment_mode_id"),
        sa.UniqueConstraint("billing_mode", "provider_invoice_id", name="uq_billing_invoice_mode_id"),
    )
    op.create_index("ix_billing_payments_subscription_id", "billing_payments", ["subscription_id"])


def downgrade():
    op.drop_index("ix_billing_payments_subscription_id", table_name="billing_payments")
    op.drop_table("billing_payments")
    op.drop_constraint("uq_billing_webhook_body_digest", "billing_webhook_events", type_="unique")
    op.drop_column("billing_webhook_events", "body_digest")
    for name in ("paid_through", "currency", "amount_paise", "provider_plan_id", "billing_mode"):
        op.drop_column("billing_subscriptions", name)
