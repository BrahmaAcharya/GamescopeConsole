"""capture sessions: matches the phone capture app uploaded straight to S3 (capture-2), and where the environment
reads them (the capture bucket, its event queue)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    with op.batch_alter_table('environment', schema=None) as batch_op:
        batch_op.add_column(sa.Column('capture_bucket', sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column('capture_queue', sa.String(length=300), nullable=True))
        batch_op.add_column(sa.Column('capture_test', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        'capture_session',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('environment_id', sa.Integer(), nullable=True),
        sa.Column('prefix', sa.String(length=300), nullable=False),
        sa.Column('session_id', sa.String(length=64), nullable=False),
        sa.Column('club_id', sa.String(length=64), nullable=True),
        sa.Column('test', sa.Boolean(), nullable=False),
        sa.Column('doc', JSONT, nullable=True),
        sa.Column('manifests', JSONT, nullable=True),
        sa.Column('state', sa.String(length=16), nullable=False),
        sa.Column('detail', sa.String(length=300), nullable=True),
        sa.Column('ready_how', sa.String(length=16), nullable=True),
        sa.Column('seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('changed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ready_by', sa.String(length=300), nullable=True),
        sa.Column('game_id', sa.Integer(), nullable=True),
        sa.Column('processing', JSONT, nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['environment_id'], ['environment.id'], ),
        sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('prefix'),
    )
    with op.batch_alter_table('capture_session', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_capture_session_session_id'), ['session_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_capture_session_game_id'), ['game_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('capture_session', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_capture_session_game_id'))
        batch_op.drop_index(batch_op.f('ix_capture_session_session_id'))
    op.drop_table('capture_session')
    with op.batch_alter_table('environment', schema=None) as batch_op:
        batch_op.drop_column('capture_test')
        batch_op.drop_column('capture_queue')
        batch_op.drop_column('capture_bucket')
