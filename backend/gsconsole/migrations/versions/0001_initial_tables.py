"""initial tables

Revision ID: 0001
Revises: 
Create Date: 2026-10-01 11:05:39.344099
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    
    op.create_table('audit_log',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actor', sa.String(length=300), nullable=True),
    sa.Column('action', sa.String(length=120), nullable=False),
    sa.Column('entity', sa.String(length=40), nullable=True),
    sa.Column('entity_id', sa.String(length=80), nullable=True),
    sa.Column('game_id', sa.Integer(), nullable=True),
    sa.Column('details', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('outcome', sa.String(length=16), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('audit_log', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_audit_log_actor'), ['actor'], unique=False)
        batch_op.create_index(batch_op.f('ix_audit_log_at'), ['at'], unique=False)
        batch_op.create_index(batch_op.f('ix_audit_log_game_id'), ['game_id'], unique=False)

    op.create_table('environment',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('account_id', sa.String(length=20), nullable=True),
    sa.Column('region', sa.String(length=32), nullable=False),
    sa.Column('bucket', sa.String(length=128), nullable=True),
    sa.Column('store_prefix', sa.String(length=64), nullable=False),
    sa.Column('queue_camera', sa.String(length=300), nullable=True),
    sa.Column('queue_fuse', sa.String(length=300), nullable=True),
    sa.Column('queue_dlq', sa.String(length=300), nullable=True),
    sa.Column('asg_name', sa.String(length=80), nullable=False),
    sa.Column('launch_template', sa.String(length=80), nullable=False),
    sa.Column('worker_role', sa.String(length=80), nullable=False),
    sa.Column('ingest_role', sa.String(length=80), nullable=False),
    sa.Column('security_group', sa.String(length=64), nullable=True),
    sa.Column('key_name', sa.String(length=80), nullable=True),
    sa.Column('image_id', sa.String(length=32), nullable=True),
    sa.Column('image_name', sa.String(length=128), nullable=True),
    sa.Column('worker_types', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=False),
    sa.Column('max_boxes', sa.Integer(), nullable=False),
    sa.Column('swap_gb', sa.Integer(), nullable=False),
    sa.Column('auth_mode', sa.String(length=16), nullable=False),
    sa.Column('aws_profile', sa.String(length=64), nullable=True),
    sa.Column('sso_start_url', sa.String(length=300), nullable=True),
    sa.Column('sso_region', sa.String(length=32), nullable=True),
    sa.Column('sso_account_id', sa.String(length=20), nullable=True),
    sa.Column('sso_role_name', sa.String(length=128), nullable=True),
    sa.Column('secrets_kms_key', sa.String(length=300), nullable=True),
    sa.Column('app_api_base', sa.String(length=300), nullable=True),
    sa.Column('app_ui_base', sa.String(length=300), nullable=True),
    sa.Column('app_club_id', sa.String(length=64), nullable=True),
    sa.Column('app_login_email', sa.String(length=200), nullable=True),
    sa.Column('app_login_secret', sa.String(length=300), nullable=True),
    sa.Column('auto_topup', sa.Boolean(), nullable=False),
    sa.Column('pulls_root', sa.String(length=400), nullable=True),
    sa.Column('checks', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_table('operator',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('arn', sa.String(length=300), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('first_seen', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('arn')
    )
    op.create_table('fleet_event',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('environment_id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('desired', sa.Integer(), nullable=True),
    sa.Column('on_demand_base', sa.Integer(), nullable=True),
    sa.Column('running_spot', sa.Integer(), nullable=True),
    sa.Column('running_on_demand', sa.Integer(), nullable=True),
    sa.Column('types', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('actor', sa.String(length=300), nullable=True),
    sa.ForeignKeyConstraint(['environment_id'], ['environment.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('fleet_event', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_fleet_event_environment_id'), ['environment_id'], unique=False)

    op.create_table('game',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('environment_id', sa.Integer(), nullable=True),
    sa.Column('slug', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('played_on', sa.Date(), nullable=True),
    sa.Column('venue', sa.String(length=160), nullable=True),
    sa.Column('home_team', sa.String(length=120), nullable=True),
    sa.Column('away_team', sa.String(length=120), nullable=True),
    sa.Column('stage', sa.String(length=24), nullable=False),
    sa.Column('reference_camera', sa.String(length=32), nullable=True),
    sa.Column('cameras', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('done_matches', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('plan', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('stats', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('archived', sa.Boolean(), nullable=False),
    sa.Column('imported', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['environment_id'], ['environment.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('slug')
    )
    op.create_table('artifact',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('key', sa.String(length=500), nullable=False),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('meta', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('game_id', 'key')
    )
    with op.batch_alter_table('artifact', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_artifact_game_id'), ['game_id'], unique=False)

    op.create_table('calibration',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('state', sa.String(length=24), nullable=False),
    sa.Column('sample', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('reused_from', sa.Integer(), nullable=True),
    sa.Column('rig_template', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('files', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('checks', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('bundle_key', sa.String(length=500), nullable=True),
    sa.Column('bundle_hash', sa.String(length=32), nullable=True),
    sa.Column('lock', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_calibration_game_id'), ['game_id'], unique=False)

    op.create_table('delivery',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('half', sa.String(length=8), nullable=False),
    sa.Column('fixture_id', sa.String(length=64), nullable=True),
    sa.Column('fixture_title', sa.String(length=200), nullable=True),
    sa.Column('dataset_key', sa.String(length=500), nullable=True),
    sa.Column('dataset_version', sa.Integer(), nullable=True),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('delivery', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_delivery_game_id'), ['game_id'], unique=False)

    op.create_table('phase_mark',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('mark', sa.String(length=8), nullable=False),
    sa.Column('camera', sa.String(length=32), nullable=False),
    sa.Column('chapter', sa.String(length=200), nullable=False),
    sa.Column('time_s', sa.Float(), nullable=False),
    sa.Column('superseded', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('phase_mark', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_phase_mark_game_id'), ['game_id'], unique=False)

    op.create_table('review_mark',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('match', sa.String(length=32), nullable=False),
    sa.Column('card', sa.String(length=120), nullable=False),
    sa.Column('piece', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=True),
    sa.Column('verdict', sa.String(length=16), nullable=False),
    sa.Column('team', sa.String(length=16), nullable=True),
    sa.Column('number', sa.String(length=4), nullable=True),
    sa.Column('window_name', sa.String(length=64), nullable=True),
    sa.Column('camera', sa.String(length=32), nullable=True),
    sa.Column('track_id', sa.Integer(), nullable=True),
    sa.Column('native_frame', sa.Integer(), nullable=True),
    sa.Column('half_frame', sa.Integer(), nullable=True),
    sa.Column('master_frame', sa.Integer(), nullable=True),
    sa.Column('detection', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('applied_run_id', sa.Integer(), nullable=True),
    sa.Column('superseded', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('review_mark', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_review_mark_game_id'), ['game_id'], unique=False)

    op.create_table('run',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('match', sa.String(length=32), nullable=False),
    sa.Column('label', sa.String(length=200), nullable=True),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('from_step', sa.String(length=16), nullable=True),
    sa.Column('windows', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('code_key', sa.String(length=300), nullable=True),
    sa.Column('instance_id', sa.String(length=32), nullable=True),
    sa.Column('params', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('estimate', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('progress', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.Column('last_synced', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_run_game_id'), ['game_id'], unique=False)

    op.create_table('source',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('auth', sa.String(length=24), nullable=True),
    sa.Column('drive_root_folder_id', sa.String(length=120), nullable=True),
    sa.Column('drive_remote', sa.String(length=32), nullable=False),
    sa.Column('s3_bucket', sa.String(length=128), nullable=True),
    sa.Column('s3_prefix', sa.String(length=400), nullable=True),
    sa.Column('s3_region', sa.String(length=32), nullable=True),
    sa.Column('s3_role_arn', sa.String(length=300), nullable=True),
    sa.Column('s3_external_id', sa.String(length=128), nullable=True),
    sa.Column('secret_ref', sa.String(length=400), nullable=True),
    sa.Column('identity', sa.String(length=300), nullable=True),
    sa.Column('cams', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('destination_bucket', sa.String(length=128), nullable=True),
    sa.Column('destination_prefix', sa.String(length=400), nullable=True),
    sa.Column('copy_originals', sa.Boolean(), nullable=False),
    sa.Column('tested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('test_result', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=300), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('source', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_source_game_id'), ['game_id'], unique=False)

    op.create_table('game_window',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('match', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('half', sa.String(length=8), nullable=False),
    sa.Column('idx', sa.Integer(), nullable=False),
    sa.Column('ref_start', sa.Integer(), nullable=False),
    sa.Column('frames', sa.Integer(), nullable=False),
    sa.Column('cams', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('game_id', 'match', 'name')
    )
    with op.batch_alter_table('game_window', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_game_window_game_id'), ['game_id'], unique=False)

    op.create_table('delivery_item',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('delivery_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(length=300), nullable=False),
    sa.Column('s3_key', sa.String(length=500), nullable=True),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('receipt', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['delivery_id'], ['delivery.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('delivery_item', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_delivery_item_delivery_id'), ['delivery_id'], unique=False)

    op.create_table('source_file',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=False),
    sa.Column('camera', sa.String(length=32), nullable=False),
    sa.Column('chapter_index', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('remote_id', sa.String(length=200), nullable=True),
    sa.Column('size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('frames', sa.Integer(), nullable=True),
    sa.Column('duration_s', sa.Float(), nullable=True),
    sa.Column('copy_key', sa.String(length=500), nullable=True),
    sa.Column('copy_checksum', sa.String(length=80), nullable=True),
    sa.Column('copied_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['source_id'], ['source.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('source_id', 'camera', 'name')
    )
    with op.batch_alter_table('source_file', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_source_file_source_id'), ['source_id'], unique=False)

    op.create_table('unit',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('run_id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('uid', sa.String(length=200), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('window_name', sa.String(length=64), nullable=True),
    sa.Column('camera', sa.String(length=32), nullable=True),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('attempt', sa.Integer(), nullable=True),
    sa.Column('instance_id', sa.String(length=32), nullable=True),
    sa.Column('itype', sa.String(length=32), nullable=True),
    sa.Column('market', sa.String(length=12), nullable=True),
    sa.Column('current_step', sa.String(length=16), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('peak_mem_mb', sa.Integer(), nullable=True),
    sa.Column('total_mem_mb', sa.Integer(), nullable=True),
    sa.Column('code_key', sa.String(length=300), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('log_tail', sa.Text(), nullable=True),
    sa.Column('zip_key', sa.String(length=500), nullable=True),
    sa.Column('last_synced', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['game.id'], ),
    sa.ForeignKeyConstraint(['run_id'], ['run.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('run_id', 'uid')
    )
    with op.batch_alter_table('unit', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_unit_game_id'), ['game_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_unit_run_id'), ['run_id'], unique=False)

    op.create_table('step_run',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('unit_id', sa.Integer(), nullable=False),
    sa.Column('step', sa.String(length=16), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('state', sa.String(length=12), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('duration_s', sa.Float(), nullable=True),
    sa.Column('itype', sa.String(length=32), nullable=True),
    sa.Column('frames', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['unit_id'], ['unit.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('unit_id', 'step', 'seq')
    )
    with op.batch_alter_table('step_run', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_step_run_unit_id'), ['unit_id'], unique=False)

    


def downgrade() -> None:
    
    with op.batch_alter_table('step_run', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_step_run_unit_id'))

    op.drop_table('step_run')
    with op.batch_alter_table('unit', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_unit_run_id'))
        batch_op.drop_index(batch_op.f('ix_unit_game_id'))

    op.drop_table('unit')
    with op.batch_alter_table('source_file', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_source_file_source_id'))

    op.drop_table('source_file')
    with op.batch_alter_table('delivery_item', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_delivery_item_delivery_id'))

    op.drop_table('delivery_item')
    with op.batch_alter_table('game_window', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_game_window_game_id'))

    op.drop_table('game_window')
    with op.batch_alter_table('source', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_source_game_id'))

    op.drop_table('source')
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_run_game_id'))

    op.drop_table('run')
    with op.batch_alter_table('review_mark', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_review_mark_game_id'))

    op.drop_table('review_mark')
    with op.batch_alter_table('phase_mark', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_phase_mark_game_id'))

    op.drop_table('phase_mark')
    with op.batch_alter_table('delivery', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_delivery_game_id'))

    op.drop_table('delivery')
    with op.batch_alter_table('calibration', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_calibration_game_id'))

    op.drop_table('calibration')
    with op.batch_alter_table('artifact', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_artifact_game_id'))

    op.drop_table('artifact')
    op.drop_table('game')
    with op.batch_alter_table('fleet_event', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_fleet_event_environment_id'))

    op.drop_table('fleet_event')
    op.drop_table('operator')
    op.drop_table('environment')
    with op.batch_alter_table('audit_log', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_audit_log_game_id'))
        batch_op.drop_index(batch_op.f('ix_audit_log_at'))
        batch_op.drop_index(batch_op.f('ix_audit_log_actor'))

    op.drop_table('audit_log')
    
