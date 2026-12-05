"""Add an optional primary color to each integration."""

import sqlalchemy as sa
from alembic import op

revision = "54bd4bc1e82a"
down_revision = "eb560a448c91"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("integrations", sa.Column("primary_color", sa.String(7), nullable=True))


def downgrade() -> None:
    op.drop_column("integrations", "primary_color")
