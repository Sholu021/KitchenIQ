"""Track Razorpay provider event ordering for subscriptions.

Revision ID: billing_webhook_order_20261222
Revises: auth_refresh_grace_20261202
"""
from alembic import op
import sqlalchemy as sa

revision = "billing_webhook_order_20261222"
down_revision = "auth_refresh_grace_20261202"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "billing_subscriptions",
        sa.Column("last_webhook_event_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "billing_webhook_events",
        sa.Column("provider_created_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("billing_webhook_events", "provider_created_at")
    op.drop_column("billing_subscriptions", "last_webhook_event_at")
