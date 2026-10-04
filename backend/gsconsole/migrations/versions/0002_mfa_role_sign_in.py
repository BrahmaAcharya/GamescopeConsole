"""mfa_role sign-in: an IAM user that can only assume the operator role, and only with MFA

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-04
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('environment', schema=None) as batch_op:
        batch_op.add_column(sa.Column('role_arn', sa.String(length=300), nullable=True))
        batch_op.add_column(sa.Column('mfa_serial', sa.String(length=300), nullable=True))
        batch_op.add_column(sa.Column('role_hours', sa.Integer(), nullable=False, server_default='1'))


def downgrade() -> None:
    with op.batch_alter_table('environment', schema=None) as batch_op:
        batch_op.drop_column('role_hours')
        batch_op.drop_column('mfa_serial')
        batch_op.drop_column('role_arn')
