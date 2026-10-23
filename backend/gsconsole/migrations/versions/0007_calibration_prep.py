"""the calibration's box prep: 8 + 8b + 9c of the calibration clip on a GPU box (CV calib_prep, Option A)

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-23
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.add_column(sa.Column('prep', JSONT, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.drop_column('prep')
