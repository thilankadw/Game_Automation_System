"""create network capture games

Revision ID: 4d7b6e2a91c3
Revises: d5f1c3a7b9e2
Create Date: 2026-12-03 19:01:00

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4d7b6e2a91c3"
down_revision: str | Sequence[str] | None = "d5f1c3a7b9e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the MITM-only game catalog table."""
    op.create_table(
        "network_capture_games",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("provider_name", sa.String(length=255), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    """Drop the MITM-only game catalog table."""
    op.drop_table("network_capture_games")
