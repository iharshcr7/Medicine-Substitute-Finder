"""add rag document registry tables

Revision ID: cbf7ca963ee9
Revises: 350e5d1aa14d
Create Date: 2026-12-21 16:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'cbf7ca963ee9'
down_revision: Union[str, Sequence[str], None] = '350e5d1aa14d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the RAG document registry, page and chunk tables."""
    op.create_table(
        'rag_documents',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_hash', sa.String(length=64), nullable=False),
        sa.Column('original_filename', sa.String(length=500), nullable=False),
        sa.Column('storage_path', sa.Text(), nullable=False),
        sa.Column('file_type', sa.String(length=30), nullable=False),
        sa.Column('file_size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('source_id', sa.String(length=100), nullable=True),
        sa.Column('source_name', sa.String(length=255), nullable=True),
        sa.Column('source_url', sa.Text(), nullable=True),
        sa.Column('source_category', sa.String(length=50), nullable=True),
        sa.Column('document_title', sa.String(length=500), nullable=True),
        sa.Column('country', sa.String(length=100), nullable=True),
        sa.Column('jurisdiction', sa.String(length=100), nullable=True),
        sa.Column('manufacturer', sa.String(length=255), nullable=True),
        sa.Column('brand_name', sa.String(length=255), nullable=True),
        sa.Column('active_ingredients', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('strength', sa.String(length=255), nullable=True),
        sa.Column('dosage_form', sa.String(length=100), nullable=True),
        sa.Column('document_type', sa.String(length=100), nullable=True),
        sa.Column('language', sa.String(length=50), nullable=True),
        sa.Column('publication_date', sa.Date(), nullable=True),
        sa.Column('revision_date', sa.Date(), nullable=True),
        sa.Column('retrieval_date', sa.DateTime(timezone=True), nullable=False),
        sa.Column('licence_information', sa.Text(), nullable=True),
        sa.Column('licence_verified', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('verification_status', sa.String(length=30), server_default='unverified', nullable=False),
        sa.Column('link_status', sa.String(length=30), server_default='unlinked', nullable=False),
        sa.Column('linked_medicine_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('extraction_status', sa.String(length=30), server_default='pending', nullable=False),
        sa.Column('extraction_method', sa.String(length=50), nullable=True),
        sa.Column('ocr_required', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('page_count', sa.Integer(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rag_documents_document_hash'), 'rag_documents', ['document_hash'], unique=True)

    op.create_table(
        'rag_document_pages',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('extracted_text', sa.Text(), nullable=True),
        sa.Column('extraction_method', sa.String(length=50), nullable=True),
        sa.Column('character_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('word_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('is_scanned', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('ocr_required', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('extraction_status', sa.String(length=30), nullable=False),
        sa.Column('extraction_warning', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('document_id', 'page_number', name='uq_rag_document_pages_document_page'),
    )
    op.create_index(op.f('ix_rag_document_pages_document_id'), 'rag_document_pages', ['document_id'], unique=False)
    op.create_index(op.f('ix_rag_document_pages_extraction_status'), 'rag_document_pages', ['extraction_status'], unique=False)

    op.create_table(
        'rag_document_chunks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('page_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('chunk_text', sa.Text(), nullable=False),
        sa.Column('token_count', sa.Integer(), nullable=True),
        sa.Column('section', sa.String(length=255), nullable=True),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['page_id'], ['rag_document_pages.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('document_id', 'chunk_index', name='uq_rag_document_chunks_document_chunk'),
    )
    op.create_index(op.f('ix_rag_document_chunks_document_id'), 'rag_document_chunks', ['document_id'], unique=False)
    op.create_index(op.f('ix_rag_document_chunks_page_id'), 'rag_document_chunks', ['page_id'], unique=False)


def downgrade() -> None:
    """Drop only the RAG registry tables."""
    op.drop_index(op.f('ix_rag_document_chunks_page_id'), table_name='rag_document_chunks')
    op.drop_index(op.f('ix_rag_document_chunks_document_id'), table_name='rag_document_chunks')
    op.drop_table('rag_document_chunks')
    op.drop_index(op.f('ix_rag_document_pages_extraction_status'), table_name='rag_document_pages')
    op.drop_index(op.f('ix_rag_document_pages_document_id'), table_name='rag_document_pages')
    op.drop_table('rag_document_pages')
    op.drop_index(op.f('ix_rag_documents_document_hash'), table_name='rag_documents')
    op.drop_table('rag_documents')
