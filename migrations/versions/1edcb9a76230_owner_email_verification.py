"""Require mailbox proof for new owner accounts."""

import sqlalchemy as sa
from alembic import op

revision = "1edcb9a76230"
down_revision = "853613967781"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("email_verified_at", sa.DateTime(timezone=True)))
    op.add_column(
        "accounts",
        sa.Column("pre_verification_signup", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute(
        "UPDATE accounts SET pre_verification_signup = true "
        "WHERE password_hash IS NOT NULL AND lower(email) <> 'legacy@warmline.invalid'"
    )
    op.create_table(
        "signup_tokens",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_signup_tokens_expires_at", "signup_tokens", ["expires_at"])
    op.create_table(
        "signup_rate_limits",
        sa.Column("key_hash", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("signup_rate_limits")
    op.drop_table("signup_tokens")
    op.drop_column("accounts", "pre_verification_signup")
    op.drop_column("accounts", "email_verified_at")
