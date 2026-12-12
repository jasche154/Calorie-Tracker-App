"""Recipes: a person's thumbs up / thumbs down per recipe, and their saved suggestion settings.

Recipes themselves are not stored: they come from data/recipes.json, so recipe_id is a plain
string and not a foreign key.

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
    op.create_table('recipe_preferences',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('recipe_id', sa.String(length=64), nullable=False),
    sa.Column('liked', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_recipe_preferences_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recipe_preferences')),
    sa.UniqueConstraint('user_id', 'recipe_id', name=op.f('uq_recipe_preferences_user_id'))
    )
    with op.batch_alter_table('recipe_preferences', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_recipe_preferences_user_id'), ['user_id'], unique=False)

    op.create_table('recipe_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('diet', sa.JSON(), nullable=False),
    sa.Column('exclude_ingredients', sa.JSON(), nullable=False),
    sa.Column('styles', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_recipe_settings_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_recipe_settings')),
    sa.UniqueConstraint('user_id', name=op.f('uq_recipe_settings_user_id'))
    )


def downgrade() -> None:
    op.drop_table('recipe_settings')
    with op.batch_alter_table('recipe_preferences', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_recipe_preferences_user_id'))

    op.drop_table('recipe_preferences')
