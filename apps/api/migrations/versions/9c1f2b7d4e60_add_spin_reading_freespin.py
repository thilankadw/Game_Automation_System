"""add is_freespin to spin readings

Revision ID: 9c1f2b7d4e60
Revises: 25f5b7afc9af
Create Date: 2026-10-29 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c1f2b7d4e60'
down_revision: Union[str, Sequence[str], None] = '25f5b7afc9af'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add a free-spin marker that defaults to false for every reading."""
    with op.batch_alter_table('spin_readings', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'is_freespin',
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade() -> None:
    """Remove the free-spin marker from spin readings."""
    with op.batch_alter_table('spin_readings', schema=None) as batch_op:
        batch_op.drop_column('is_freespin')
