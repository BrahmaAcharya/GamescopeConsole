"""games hold runs: parent/role/kind on game, the game's kits + keepers, a run's verdict, window acceptance metrics

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-05
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    with op.batch_alter_table('game', schema=None) as batch_op:
        batch_op.add_column(sa.Column('parent_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('role', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('kind', sa.String(length=8), nullable=True))
        batch_op.add_column(sa.Column('kits', JSONT, nullable=True))
        batch_op.add_column(sa.Column('keepers', JSONT, nullable=True))
        batch_op.add_column(sa.Column('verdict', JSONT, nullable=True))
        batch_op.create_index(batch_op.f('ix_game_parent_id'), ['parent_id'], unique=False)
        batch_op.create_foreign_key('fk_game_parent_id_game', 'game', ['parent_id'], ['id'])
    with op.batch_alter_table('game_window', schema=None) as batch_op:
        batch_op.add_column(sa.Column('metrics', JSONT, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('game_window', schema=None) as batch_op:
        batch_op.drop_column('metrics')
    with op.batch_alter_table('game', schema=None) as batch_op:
        batch_op.drop_constraint('fk_game_parent_id_game', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_game_parent_id'))
        for c in ('verdict', 'keepers', 'kits', 'kind', 'role', 'parent_id'):
            batch_op.drop_column(c)
