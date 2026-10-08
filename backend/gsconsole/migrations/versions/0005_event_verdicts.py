"""the Verify tab's event verdicts (events thread 3)

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    op.create_table(
        'event_verdict',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('game_id', sa.Integer(), nullable=False),
        sa.Column('half', sa.String(length=8), nullable=False),
        sa.Column('event_id', sa.String(length=64), nullable=False),
        sa.Column('type', sa.String(length=24), nullable=False),
        sa.Column('m_key', sa.Integer(), nullable=True),
        sa.Column('scorer', sa.String(length=24), nullable=False),
        sa.Column('assist', sa.String(length=24), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('not_goal', sa.Boolean(), nullable=False),
        sa.Column('zip_version', sa.Integer(), nullable=True),
        sa.Column('by', sa.String(length=120), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('superseded', sa.Boolean(), nullable=False),
        sa.Column('applied_version', sa.Integer(), nullable=True),
        sa.Column('extra', JSONT, nullable=True),
        sa.Column('created_by', sa.String(length=300), nullable=True),
        sa.ForeignKeyConstraint(['game_id'], ['game.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('event_verdict', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_event_verdict_game_id'), ['game_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('event_verdict', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_event_verdict_game_id'))
    op.drop_table('event_verdict')
