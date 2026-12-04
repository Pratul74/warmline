"""Add Google owner sign-in and short-lived browser flows."""

import sqlalchemy as sa
from alembic import op

revision = "91c3f6790ee2"
down_revision = "1edcb9a76230"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("google_sub", sa.String(255)))
    op.create_unique_constraint("accounts_google_sub_key", "accounts", ["google_sub"])
    op.create_table(
        "google_auth_flows",
        sa.Column("browser_hash", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state_hash", sa.String(64)),
        sa.Column("nonce", sa.String(43)),
        sa.Column("verifier", sa.String(43)),
        sa.Column("google_sub", sa.String(255)),
        sa.Column("email", sa.String(320)),
        sa.Column("mailbox_verified", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("email_code_hash", sa.String(64)),
        sa.Column("email_code_expires_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_google_auth_flows_expires_at", "google_auth_flows", ["expires_at"])


def downgrade() -> None:
    op.drop_table("google_auth_flows")
    op.drop_constraint("accounts_google_sub_key", "accounts", type_="unique")
    op.drop_column("accounts", "google_sub")
