"""calibration library: a kept copy of each bundle outside matches/ (the hub's 30-day expiry)

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-05
"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.add_column(sa.Column('library_key', sa.String(length=500), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.drop_column('library_key')
