"""add rag review workflow and chunk versioning

Revision ID: 1ae4c2e81355
Revises: cbf7ca963ee9
Create Date: 2026-12-21 17:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '1ae4c2e81355'
down_revision: Union[str, Sequence[str], None] = 'cbf7ca963ee9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add explicit review/licensing states, audit, links and chunk versions."""
    # --- licensing and source verification states -------------------------
    op.add_column('rag_documents', sa.Column(
        'licence_status', sa.String(length=30), server_default='unreviewed', nullable=False
    ))
    op.add_column('rag_documents', sa.Column(
        'source_verification_status', sa.String(length=30),
        server_default='unreviewed', nullable=False,
    ))
    # Preserve existing information before removing the boolean.
    op.execute(
        "UPDATE rag_documents SET licence_status = "
        "CASE WHEN licence_verified THEN 'approved' ELSE 'unreviewed' END"
    )
    op.execute(
        "UPDATE rag_documents SET verification_status = "
        "CASE verification_status "
        "WHEN 'unverified' THEN 'pending_review' "
        "WHEN 'verified' THEN 'approved' "
        "ELSE verification_status END"
    )
    op.alter_column('rag_documents', 'verification_status',
                    server_default='pending_review')
    op.drop_column('rag_documents', 'licence_verified')

    # --- review audit ------------------------------------------------------
    op.create_table(
        'rag_document_reviews',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('reviewer_identifier', sa.String(length=255), nullable=False),
        sa.Column('review_action', sa.String(length=50), nullable=False),
        sa.Column('previous_status', sa.String(length=50), nullable=True),
        sa.Column('new_status', sa.String(length=50), nullable=False),
        sa.Column('review_reason', sa.Text(), nullable=False),
        sa.Column('reviewed_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rag_document_reviews_document_id'),
                    'rag_document_reviews', ['document_id'], unique=False)

    # --- medicine links ----------------------------------------------------
    op.create_table(
        'rag_document_medicine_links',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('medicine_id', sa.Integer(), nullable=False),
        sa.Column('link_type', sa.String(length=50), nullable=False),
        sa.Column('match_basis', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('link_status', sa.String(length=30),
                  server_default='pending_review', nullable=False),
        sa.Column('reviewed_by', sa.String(length=255), nullable=False),
        sa.Column('review_reason', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['rag_documents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['medicine_id'], ['medicines.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_rag_document_medicine_links_document_id'),
                    'rag_document_medicine_links', ['document_id'], unique=False)
    op.create_index(op.f('ix_rag_document_medicine_links_medicine_id'),
                    'rag_document_medicine_links', ['medicine_id'], unique=False)
    op.create_index(
        'uq_rag_document_medicine_links_active',
        'rag_document_medicine_links',
        ['document_id', 'medicine_id'],
        unique=True,
        postgresql_where=sa.text("link_status IN ('pending_review', 'approved')"),
    )

    # --- chunk versioning --------------------------------------------------
    op.add_column('rag_document_chunks', sa.Column(
        'chunk_version', sa.Integer(), server_default='1', nullable=False
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'is_active', sa.Boolean(), server_default='true', nullable=False
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'section_type', sa.String(length=100), nullable=True
    ))
    op.add_column('rag_document_chunks', sa.Column(
        'content_hash', sa.String(length=64), server_default='', nullable=False
    ))
    op.drop_constraint('uq_rag_document_chunks_document_chunk',
                       'rag_document_chunks', type_='unique')
    op.create_unique_constraint(
        'uq_rag_document_chunks_document_chunk_version',
        'rag_document_chunks', ['document_id', 'chunk_index', 'chunk_version'],
    )
    op.create_index('ix_rag_document_chunks_document_active',
                    'rag_document_chunks', ['document_id', 'is_active'], unique=False)


def downgrade() -> None:
    """Reverse this migration (chunk versions beyond the first are lost)."""
    op.drop_index('ix_rag_document_chunks_document_active',
                  table_name='rag_document_chunks')
    op.drop_constraint('uq_rag_document_chunks_document_chunk_version',
                       'rag_document_chunks', type_='unique')
    op.create_unique_constraint('uq_rag_document_chunks_document_chunk',
                                'rag_document_chunks', ['document_id', 'chunk_index'])
    op.drop_column('rag_document_chunks', 'content_hash')
    op.drop_column('rag_document_chunks', 'section_type')
    op.drop_column('rag_document_chunks', 'is_active')
    op.drop_column('rag_document_chunks', 'chunk_version')

    op.drop_index('uq_rag_document_medicine_links_active',
                  table_name='rag_document_medicine_links')
    op.drop_index(op.f('ix_rag_document_medicine_links_medicine_id'),
                  table_name='rag_document_medicine_links')
    op.drop_index(op.f('ix_rag_document_medicine_links_document_id'),
                  table_name='rag_document_medicine_links')
    op.drop_table('rag_document_medicine_links')

    op.drop_index(op.f('ix_rag_document_reviews_document_id'),
                  table_name='rag_document_reviews')
    op.drop_table('rag_document_reviews')

    op.add_column('rag_documents', sa.Column(
        'licence_verified', sa.Boolean(), server_default='false', nullable=False
    ))
    op.execute(
        "UPDATE rag_documents SET licence_verified = (licence_status = 'approved')"
    )
    op.execute(
        "UPDATE rag_documents SET verification_status = "
        "CASE verification_status "
        "WHEN 'pending_review' THEN 'unverified' "
        "WHEN 'approved' THEN 'verified' "
        "ELSE verification_status END"
    )
    op.alter_column('rag_documents', 'verification_status',
                    server_default='unverified')
    op.drop_column('rag_documents', 'source_verification_status')
    op.drop_column('rag_documents', 'licence_status')
