"""add balance check settings to games

Revision ID: c4a9d1e8f2b3
Revises: b7e3a1c9d2f4
Create Date: 2026-11-02 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4a9d1e8f2b3'
down_revision: Union[str, Sequence[str], None] = 'b7e3a1c9d2f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_FORMULA = 'prev_balance - bet + win'


def upgrade() -> None:
    """Add the operator-defined balance formula and tolerance to games."""
    with op.batch_alter_table('games', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'balance_check_formula',
                sa.String(length=512),
                nullable=False,
                server_default=DEFAULT_FORMULA,
            )
        )
        batch_op.add_column(
            sa.Column(
                'balance_check_tolerance',
                sa.Numeric(precision=18, scale=2),
                nullable=False,
                server_default='0.01',
            )
        )


def downgrade() -> None:
    """Remove the balance check settings from games."""
    with op.batch_alter_table('games', schema=None) as batch_op:
        batch_op.drop_column('balance_check_tolerance')
        batch_op.drop_column('balance_check_formula')
