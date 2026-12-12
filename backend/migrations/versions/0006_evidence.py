"""Evidence library: screened papers and the topics that found them, refresh runs, and the
audit trail of guideline changes. Shared tables: nothing here belongs to a user.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('guideline_changes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('old_value', sa.Float(), nullable=False),
    sa.Column('new_value', sa.Float(), nullable=False),
    sa.Column('changed_at', sa.DateTime(), nullable=False),
    sa.Column('why', sa.Text(), nullable=False),
    sa.Column('source_pmids', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_guideline_changes'))
    )
    with op.batch_alter_table('guideline_changes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_guideline_changes_key'), ['key'], unique=False)

    op.create_table('papers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('pmid', sa.String(length=16), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('journal', sa.String(length=300), nullable=True),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('published', sa.Date(), nullable=True),
    sa.Column('publication_types', sa.JSON(), nullable=False),
    sa.Column('doi', sa.String(length=200), nullable=True),
    sa.Column('url', sa.String(length=100), nullable=False),
    sa.Column('tier', sa.String(length=20), nullable=True),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('reasons', sa.JSON(), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_papers'))
    )
    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_papers_pmid'), ['pmid'], unique=True)
        batch_op.create_index(batch_op.f('ix_papers_published'), ['published'], unique=False)
        batch_op.create_index(batch_op.f('ix_papers_status'), ['status'], unique=False)

    op.create_table('refresh_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(), nullable=False),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('topics', sa.JSON(), nullable=False),
    sa.Column('errors', sa.JSON(), nullable=False),
    sa.Column('rechecked', sa.Integer(), nullable=False),
    sa.Column('retracted', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_refresh_runs'))
    )
    with op.batch_alter_table('refresh_runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_refresh_runs_started_at'), ['started_at'], unique=False)

    op.create_table('paper_topics',
    sa.Column('paper_id', sa.Integer(), nullable=False),
    sa.Column('topic', sa.String(length=40), nullable=False),
    sa.ForeignKeyConstraint(['paper_id'], ['papers.id'], name=op.f('fk_paper_topics_paper_id_papers')),
    sa.PrimaryKeyConstraint('paper_id', 'topic', name=op.f('pk_paper_topics'))
    )
    with op.batch_alter_table('paper_topics', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_paper_topics_topic'), ['topic'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('paper_topics', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_paper_topics_topic'))

    op.drop_table('paper_topics')
    with op.batch_alter_table('refresh_runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_refresh_runs_started_at'))

    op.drop_table('refresh_runs')
    with op.batch_alter_table('papers', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_papers_status'))
        batch_op.drop_index(batch_op.f('ix_papers_published'))
        batch_op.drop_index(batch_op.f('ix_papers_pmid'))

    op.drop_table('papers')
    with op.batch_alter_table('guideline_changes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_guideline_changes_key'))

    op.drop_table('guideline_changes')
