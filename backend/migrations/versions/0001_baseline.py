"""Baseline: the schema as it was when migrations were introduced.

Databases created earlier by create_all already have these tables; migrate.upgrade()
stamps them with this revision instead of running it.

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('foods',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('external_id', sa.String(length=64), nullable=True),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('brand', sa.String(length=200), nullable=True),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('calories', sa.Float(), nullable=False),
    sa.Column('protein', sa.Float(), nullable=False),
    sa.Column('carbs', sa.Float(), nullable=False),
    sa.Column('fat', sa.Float(), nullable=False),
    sa.Column('fiber', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('foods', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_foods_external_id'), ['external_id'], unique=True)

    op.create_table('profile',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('sex', sa.String(length=10), nullable=False),
    sa.Column('age', sa.Integer(), nullable=False),
    sa.Column('height_cm', sa.Float(), nullable=False),
    sa.Column('weight_kg', sa.Float(), nullable=False),
    sa.Column('activity', sa.String(length=20), nullable=False),
    sa.Column('goal', sa.String(length=10), nullable=False),
    sa.Column('pace', sa.String(length=12), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('search_cache',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('query', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('search_cache', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_search_cache_query'), ['query'], unique=True)

    op.create_table('weights',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('weight_kg', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('weights', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_weights_date'), ['date'], unique=True)

    op.create_table('food_log',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('food_id', sa.Integer(), nullable=False),
    sa.Column('grams', sa.Float(), nullable=False),
    sa.ForeignKeyConstraint(['food_id'], ['foods.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('food_log', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_food_log_date'), ['date'], unique=False)

    op.create_table('search_cache_foods',
    sa.Column('search_id', sa.Integer(), nullable=False),
    sa.Column('food_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['food_id'], ['foods.id'], ),
    sa.ForeignKeyConstraint(['search_id'], ['search_cache.id'], ),
    sa.PrimaryKeyConstraint('search_id', 'food_id')
    )


def downgrade() -> None:
    op.drop_table('search_cache_foods')
    with op.batch_alter_table('food_log', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_food_log_date'))

    op.drop_table('food_log')
    with op.batch_alter_table('weights', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_weights_date'))

    op.drop_table('weights')
    with op.batch_alter_table('search_cache', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_search_cache_query'))

    op.drop_table('search_cache')
    op.drop_table('profile')
    with op.batch_alter_table('foods', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_foods_external_id'))

    op.drop_table('foods')
