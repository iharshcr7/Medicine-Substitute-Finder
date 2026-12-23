"""add chunk embedding storage and embedding jobs

Revision ID: f31c8a6d2e40
Revises: 9b2e5f7c4a10
Create Date: 2026-12-22 14:00:00.000000

pgvector is not available on this PostgreSQL server, so embeddings are stored
as JSONB and compared with an exact cosine scan. No extension is created here;
adding a pgvector index later does not change these relationships.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f31c8a6d2e40'
down_revision: Union[str, Sequence[str], None] = '9b2e5f7c4a10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add model-scoped embedding history and per-document generation jobs."""
    op.create_table(
        'rag_chunk_embeddings',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('chunk_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('model_name', sa.String(length=255), nullable=False),
        sa.Column('model_version', sa.String(length=100), nullable=False),
        sa.Column('dimension', sa.Integer(), nullable=False),
        sa.Column('embedding', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('input_hash', sa.String(length=64), nullable=False),
        sa.Column('chunk_version', sa.Integer(), nullable=False),
        sa.Column('generation_fingerprint', sa.String(length=64), nullable=True),
        sa.Column('content_hash', sa.String(length=64), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.Column('superseded_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['chunk_id'], ['rag_document_chunks.id'],
                                ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'],
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rag_chunk_embeddings_chunk_id'),
                    'rag_chunk_embeddings', ['chunk_id'], unique=False)
    op.create_index(op.f('ix_rag_chunk_embeddings_document_id'),
                    'rag_chunk_embeddings', ['document_id'], unique=False)
    op.create_index('ix_rag_chunk_embeddings_document_active',
                    'rag_chunk_embeddings', ['document_id', 'is_active'],
                    unique=False)
    op.create_index(
        'uq_rag_chunk_embeddings_active',
        'rag_chunk_embeddings',
        ['chunk_id', 'model_name', 'model_version'],
        unique=True,
        postgresql_where=sa.text('is_active'),
    )

    op.create_table(
        'rag_embedding_jobs',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('model_name', sa.String(length=255), nullable=True),
        sa.Column('model_version', sa.String(length=100), nullable=True),
        sa.Column('dimension', sa.Integer(), nullable=True),
        sa.Column('chunks_total', sa.Integer(), server_default='0', nullable=False),
        sa.Column('chunks_embedded', sa.Integer(), server_default='0', nullable=False),
        sa.Column('chunks_skipped', sa.Integer(), server_default='0', nullable=False),
        sa.Column('chunks_failed', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('actor_identifier', sa.String(length=255), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'],
                                ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rag_embedding_jobs_document_id'),
                    'rag_embedding_jobs', ['document_id'], unique=False)
    op.create_index('ix_rag_embedding_jobs_document_started',
                    'rag_embedding_jobs', ['document_id', 'started_at'],
                    unique=False)


def downgrade() -> None:
    """Remove embedding records; chunks, documents and pages are untouched."""
    op.drop_index('ix_rag_embedding_jobs_document_started',
                  table_name='rag_embedding_jobs')
    op.drop_index(op.f('ix_rag_embedding_jobs_document_id'),
                  table_name='rag_embedding_jobs')
    op.drop_table('rag_embedding_jobs')

    op.drop_index('uq_rag_chunk_embeddings_active',
                  table_name='rag_chunk_embeddings')
    op.drop_index('ix_rag_chunk_embeddings_document_active',
                  table_name='rag_chunk_embeddings')
    op.drop_index(op.f('ix_rag_chunk_embeddings_document_id'),
                  table_name='rag_chunk_embeddings')
    op.drop_index(op.f('ix_rag_chunk_embeddings_chunk_id'),
                  table_name='rag_chunk_embeddings')
    op.drop_table('rag_chunk_embeddings')
