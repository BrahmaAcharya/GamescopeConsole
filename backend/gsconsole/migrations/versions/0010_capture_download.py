"""capture sessions downloaded to the laptop (capture-5): the last download's progress and folder

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    with op.batch_alter_table('capture_session', schema=None) as batch_op:
        batch_op.add_column(sa.Column('download', JSONT, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('capture_session', schema=None) as batch_op:
        batch_op.drop_column('download')
