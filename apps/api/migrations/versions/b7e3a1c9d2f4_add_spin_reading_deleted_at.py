"""add soft delete to spin readings

Revision ID: b7e3a1c9d2f4
Revises: 9c1f2b7d4e60
Create Date: 2026-10-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7e3a1c9d2f4'
down_revision: Union[str, Sequence[str], None] = '9c1f2b7d4e60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add a deletion timestamp so removed readings can be undone."""
    with op.batch_alter_table('spin_readings', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_index(
            batch_op.f('ix_spin_readings_deleted_at'),
            ['deleted_at'],
            unique=False,
        )


def downgrade() -> None:
    """Remove the deletion timestamp from spin readings."""
    with op.batch_alter_table('spin_readings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_spin_readings_deleted_at'))
        batch_op.drop_column('deleted_at')
