"""add chunk provenance, medicine metadata and page normalization

Revision ID: 7c4e9d2a1b60
Revises: 30a70fdbf9c1
Create Date: 2026-12-22 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '7c4e9d2a1b60'
down_revision: Union[str, Sequence[str], None] = '30a70fdbf9c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add derived normalization storage and complete chunk provenance."""
    # --- page normalization (original extracted_text is untouched) ---------
    op.add_column('rag_document_pages', sa.Column('normalized_text', sa.Text(), nullable=True))
    op.add_column('rag_document_pages', sa.Column(
        'normalization_version', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'normalized_at', sa.DateTime(timezone=True), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'normalization_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))

    # --- chunk provenance --------------------------------------------------
    op.add_column('rag_document_chunks', sa.Column('char_count', sa.Integer(), nullable=True))
    op.add_column('rag_document_chunks', sa.Column(
        'section_hierarchy', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'page_references', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'source_pdf_hash', sa.String(length=64), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'extraction_version', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'normalization_version', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'chunking_algorithm_version', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'generation_fingerprint', sa.String(length=64), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'medicine_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'superseded_at', sa.DateTime(timezone=True), nullable=True
    ))

    # History is preserved: older active rows are marked superseded, not deleted.
    op.execute(
        "UPDATE rag_document_chunks c SET is_active = false, superseded_at = now() "
        "WHERE c.is_active AND EXISTS ("
        "  SELECT 1 FROM rag_document_chunks newer"
        "  WHERE newer.document_id = c.document_id"
        "    AND newer.chunk_index = c.chunk_index"
        "    AND newer.chunk_version > c.chunk_version)"
    )
    op.create_index(
        'uq_rag_document_chunks_active_index',
        'rag_document_chunks', ['document_id', 'chunk_index'],
        unique=True, postgresql_where=sa.text('is_active'),
    )


def downgrade() -> None:
    """Remove provenance and normalization columns; chunk history stays."""
    op.drop_index('uq_rag_document_chunks_active_index',
                  table_name='rag_document_chunks')
    for column in (
        'superseded_at', 'medicine_metadata', 'generation_fingerprint',
        'chunking_algorithm_version', 'normalization_version',
        'extraction_version', 'source_pdf_hash', 'page_references',
        'section_hierarchy', 'char_count',
    ):
        op.drop_column('rag_document_chunks', column)

    op.drop_column('rag_document_pages', 'normalization_metadata')
    op.drop_column('rag_document_pages', 'normalized_at')
    op.drop_column('rag_document_pages', 'normalization_version')
    op.drop_column('rag_document_pages', 'normalized_text')
