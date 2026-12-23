"""add OCR evidence, review state and version to document pages

Revision ID: 9b2e5f7c4a10
Revises: 7c4e9d2a1b60
Create Date: 2026-12-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '9b2e5f7c4a10'
down_revision: Union[str, Sequence[str], None] = '7c4e9d2a1b60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Extend pages with OCR evidence; native extracted_text is untouched."""
    op.add_column('rag_document_pages', sa.Column(
        'ocr_status', sa.String(length=30), server_default='not_required', nullable=False
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_engine', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_engine_version', sa.String(length=50), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_confidence', sa.Float(), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_language', sa.String(length=20), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_processed_at', sa.DateTime(timezone=True), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_version', sa.Integer(), server_default='0', nullable=False
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_review_status', sa.String(length=30),
        server_default='not_required', nullable=False,
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_reviewed_by', sa.String(length=255), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_reviewed_at', sa.DateTime(timezone=True), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'ocr_review_notes', sa.Text(), nullable=True
    ))
    op.add_column('rag_document_pages', sa.Column(
        'corrected_text', sa.Text(), nullable=True
    ))
    op.create_index(
        'ix_rag_document_pages_document_ocr_status',
        'rag_document_pages', ['document_id', 'ocr_status'], unique=False,
    )
    # Existing scanned pages become explicit OCR work, never silently usable.
    op.execute(
        "UPDATE rag_document_pages SET ocr_status = 'pending' "
        "WHERE ocr_required AND ocr_status = 'not_required'"
    )


def downgrade() -> None:
    """Drop OCR evidence columns; native extraction and chunks are untouched."""
    op.drop_index('ix_rag_document_pages_document_ocr_status',
                  table_name='rag_document_pages')
    for column in (
        'corrected_text', 'ocr_review_notes', 'ocr_reviewed_at',
        'ocr_reviewed_by', 'ocr_review_status', 'ocr_version', 'ocr_metadata',
        'ocr_processed_at', 'ocr_language', 'ocr_confidence',
        'ocr_engine_version', 'ocr_engine', 'ocr_status',
    ):
        op.drop_column('rag_document_pages', column)
