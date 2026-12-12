"""AI section: each person's opt-in (with when they agreed) and their question count for the day.

No question or answer is stored anywhere.

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('ai_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('consented_at', sa.DateTime(), nullable=True),
    sa.Column('disclosure_hash', sa.String(length=64), nullable=True),
    sa.Column('usage_date', sa.Date(), nullable=True),
    sa.Column('usage_count', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_ai_settings_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ai_settings')),
    sa.UniqueConstraint('user_id', name=op.f('uq_ai_settings_user_id'))
    )


def downgrade() -> None:
    op.drop_table('ai_settings')
