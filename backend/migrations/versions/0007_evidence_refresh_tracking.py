"""Evidence refresh tracking: how often PubMed failed to return a stored paper, and per run
how many were not found and which topic searches stopped at the paging cap.

The new columns have defaults because rows may already exist.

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
    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('missing_runs', sa.Integer(), server_default='0', nullable=False))

    with op.batch_alter_table('refresh_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('not_found', sa.Integer(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('capped', sa.JSON(), server_default='[]', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('refresh_runs', schema=None) as batch_op:
        batch_op.drop_column('capped')
        batch_op.drop_column('not_found')

    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.drop_column('missing_runs')
