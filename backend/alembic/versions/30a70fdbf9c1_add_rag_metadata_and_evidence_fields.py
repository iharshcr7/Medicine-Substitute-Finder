"""add rag metadata and evidence fields

Revision ID: 30a70fdbf9c1
Revises: 61de2137bb86
Create Date: 2026-12-21 20:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '30a70fdbf9c1'
down_revision: Union[str, Sequence[str], None] = '61de2137bb86'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add editable metadata and structured evidence storage."""
    op.add_column('rag_documents', sa.Column('description', sa.Text(), nullable=True))
    op.add_column('rag_documents', sa.Column(
        'source_evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_documents', sa.Column(
        'licence_evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=True
    ))
    op.add_column('rag_documents', sa.Column(
        'licence_expires_at', sa.Date(), nullable=True
    ))


def downgrade() -> None:
    """Drop only the fields added by this migration."""
    op.drop_column('rag_documents', 'licence_expires_at')
    op.drop_column('rag_documents', 'licence_evidence')
    op.drop_column('rag_documents', 'source_evidence')
    op.drop_column('rag_documents', 'description')
