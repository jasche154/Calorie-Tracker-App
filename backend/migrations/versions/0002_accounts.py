"""Accounts: users, one-time sign-in codes, sessions, and an owner on every personal row.

The new user_id / owner_id columns are nullable because rows that already exist have no
owner yet; see auth.adopt_rows_from_before_accounts for who gets them.

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('login_codes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('request_hash', sa.String(length=64), nullable=False),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_login_codes'))
    )
    with op.batch_alter_table('login_codes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_login_codes_email'), ['email'], unique=False)
        batch_op.create_index(batch_op.f('ix_login_codes_ip'), ['ip'], unique=False)
        batch_op.create_index(batch_op.f('ix_login_codes_request_hash'), ['request_hash'], unique=False)

    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('birth_date', sa.Date(), nullable=False),
    sa.Column('consented_at', sa.DateTime(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_email'), ['email'], unique=True)

    op.create_table('sessions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_sessions_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_sessions'))
    )
    with op.batch_alter_table('sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_sessions_token_hash'), ['token_hash'], unique=True)
        batch_op.create_index(batch_op.f('ix_sessions_user_id'), ['user_id'], unique=False)

    with op.batch_alter_table('food_log', schema=None) as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_food_log_user_id'), ['user_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_food_log_user_id_users'), 'users', ['user_id'], ['id'])

    with op.batch_alter_table('foods', schema=None) as batch_op:
        batch_op.add_column(sa.Column('owner_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_foods_owner_id'), ['owner_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_foods_owner_id_users'), 'users', ['owner_id'], ['id'])

    with op.batch_alter_table('profile', schema=None) as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        batch_op.create_unique_constraint(batch_op.f('uq_profile_user_id'), ['user_id'])
        batch_op.create_foreign_key(batch_op.f('fk_profile_user_id_users'), 'users', ['user_id'], ['id'])

    with op.batch_alter_table('weights', schema=None) as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        batch_op.drop_index(batch_op.f('ix_weights_date'))
        batch_op.create_index(batch_op.f('ix_weights_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_weights_user_id'), ['user_id'], unique=False)
        batch_op.create_unique_constraint(batch_op.f('uq_weights_user_id'), ['user_id', 'date'])
        batch_op.create_foreign_key(batch_op.f('fk_weights_user_id_users'), 'users', ['user_id'], ['id'])



def downgrade() -> None:
    with op.batch_alter_table('weights', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_weights_user_id_users'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('uq_weights_user_id'), type_='unique')
        batch_op.drop_index(batch_op.f('ix_weights_user_id'))
        batch_op.drop_index(batch_op.f('ix_weights_date'))
        batch_op.create_index(batch_op.f('ix_weights_date'), ['date'], unique=1)
        batch_op.drop_column('user_id')

    with op.batch_alter_table('profile', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_profile_user_id_users'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('uq_profile_user_id'), type_='unique')
        batch_op.drop_column('user_id')

    with op.batch_alter_table('foods', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_foods_owner_id_users'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_foods_owner_id'))
        batch_op.drop_column('owner_id')

    with op.batch_alter_table('food_log', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_food_log_user_id_users'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_food_log_user_id'))
        batch_op.drop_column('user_id')

    with op.batch_alter_table('sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_sessions_user_id'))
        batch_op.drop_index(batch_op.f('ix_sessions_token_hash'))

    op.drop_table('sessions')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_email'))

    op.drop_table('users')
    with op.batch_alter_table('login_codes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_login_codes_request_hash'))
        batch_op.drop_index(batch_op.f('ix_login_codes_ip'))
        batch_op.drop_index(batch_op.f('ix_login_codes_email'))

    op.drop_table('login_codes')
