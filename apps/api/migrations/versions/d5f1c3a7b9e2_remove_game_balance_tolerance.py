"""remove the game balance check tolerance

Revision ID: d5f1c3a7b9e2
Revises: c4a9d1e8f2b3
Create Date: 2026-11-02 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5f1c3a7b9e2'
down_revision: Union[str, Sequence[str], None] = 'c4a9d1e8f2b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Remove the tolerance now that balance checks compare exactly."""
    with op.batch_alter_table('games', schema=None) as batch_op:
        batch_op.drop_column('balance_check_tolerance')


def downgrade() -> None:
    """Restore the tolerance column with its one-cent default."""
    with op.batch_alter_table('games', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'balance_check_tolerance',
                sa.Numeric(precision=18, scale=2),
                nullable=False,
                server_default='0.01',
            )
        )
