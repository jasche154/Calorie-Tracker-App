"""Workouts: training preferences, thumbs up/down on exercises, the stored plan and the workout log.

Every row belongs to an account, so user_id is never null here (unlike the tables that
existed before accounts did).

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('exercise_prefs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('exercise_id', sa.String(length=100), nullable=False),
    sa.Column('liked', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_exercise_prefs_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_exercise_prefs')),
    sa.UniqueConstraint('user_id', 'exercise_id', name=op.f('uq_exercise_prefs_user_id'))
    )
    with op.batch_alter_table('exercise_prefs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_exercise_prefs_user_id'), ['user_id'], unique=False)

    op.create_table('training_prefs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('focus', sa.String(length=12), nullable=False),
    sa.Column('experience', sa.String(length=12), nullable=False),
    sa.Column('days_per_week', sa.Integer(), nullable=False),
    sa.Column('equipment', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_training_prefs_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_training_prefs')),
    sa.UniqueConstraint('user_id', name=op.f('uq_training_prefs_user_id'))
    )
    op.create_table('workout_plans',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('inputs', sa.JSON(), nullable=False),
    sa.Column('plan', sa.JSON(), nullable=False),
    sa.Column('offered', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_workout_plans_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_plans')),
    sa.UniqueConstraint('user_id', name=op.f('uq_workout_plans_user_id'))
    )
    op.create_table('workout_sessions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('day_name', sa.String(length=60), nullable=True),
    sa.Column('exercises', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_workout_sessions_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workout_sessions'))
    )
    with op.batch_alter_table('workout_sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_workout_sessions_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_workout_sessions_user_id'), ['user_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('workout_sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_workout_sessions_user_id'))
        batch_op.drop_index(batch_op.f('ix_workout_sessions_date'))

    op.drop_table('workout_sessions')
    op.drop_table('workout_plans')
    op.drop_table('training_prefs')
    with op.batch_alter_table('exercise_prefs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_exercise_prefs_user_id'))

    op.drop_table('exercise_prefs')