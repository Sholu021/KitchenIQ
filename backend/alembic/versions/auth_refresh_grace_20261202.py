"""Track previous refresh-token rotation for safe retry handling.

Revision ID: auth_refresh_grace_20261202
Revises: auth_sessions_20261201
"""
from alembic import op
import sqlalchemy as sa

revision = "auth_refresh_grace_20261202"
down_revision = "auth_sessions_20261201"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_sessions", sa.Column("previous_refresh_token_jti", sa.String(36), nullable=True))
    op.add_column("auth_sessions", sa.Column("refresh_rotated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("auth_sessions", "refresh_rotated_at")
    op.drop_column("auth_sessions", "previous_refresh_token_jti")
