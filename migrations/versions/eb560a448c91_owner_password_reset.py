"""Add owner password reset tokens and session versions."""

import sqlalchemy as sa
from alembic import op

revision = "eb560a448c91"
down_revision = "91c3f6790ee2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("session_version", sa.Integer(), server_default="0", nullable=False))
    op.create_table(
        "password_reset_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_password_reset_tokens_account_id", "password_reset_tokens", ["account_id"])


def downgrade() -> None:
    op.drop_table("password_reset_tokens")
    op.drop_column("accounts", "session_version")
