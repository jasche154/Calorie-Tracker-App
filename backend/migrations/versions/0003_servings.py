"""Servings: what one serving of a food weighs and what the pack calls it.

Both columns are nullable because most foods have no serving information; those keep
being logged in grams only.

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("foods", schema=None) as batch_op:
        batch_op.add_column(sa.Column("serving_g", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("serving_label", sa.String(length=100), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("foods", schema=None) as batch_op:
        batch_op.drop_column("serving_label")
        batch_op.drop_column("serving_g")
