"""add users and admin audit

Revision ID: 61de2137bb86
Revises: 1ae4c2e81355
Create Date: 2026-12-21 18:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '61de2137bb86'
down_revision: Union[str, Sequence[str], None] = '1ae4c2e81355'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create accounts and the administrative audit trail."""
    op.create_table(
        'users',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('role', sa.String(length=30), server_default='read_only', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)

    op.create_table(
        'admin_audit_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), nullable=True),
        sa.Column('actor_email', sa.String(length=255), nullable=True),
        sa.Column('actor_role', sa.String(length=30), nullable=True),
        sa.Column('action', sa.String(length=100), nullable=False),
        sa.Column('target_user_id', sa.Integer(), nullable=True),
        sa.Column('previous_state', sa.String(length=100), nullable=True),
        sa.Column('new_state', sa.String(length=100), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['target_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )

    op.add_column('rag_document_reviews', sa.Column(
        'actor_user_id', sa.Integer(), nullable=True
    ))
    op.add_column('rag_document_reviews', sa.Column(
        'actor_role', sa.String(length=30), nullable=True
    ))
    op.create_foreign_key(
        'fk_rag_document_reviews_actor_user_id', 'rag_document_reviews',
        'users', ['actor_user_id'], ['id'], ondelete='SET NULL',
    )


def downgrade() -> None:
    """Drop only the account/audit additions."""
    op.drop_constraint('fk_rag_document_reviews_actor_user_id',
                       'rag_document_reviews', type_='foreignkey')
    op.drop_column('rag_document_reviews', 'actor_role')
    op.drop_column('rag_document_reviews', 'actor_user_id')
    op.drop_table('admin_audit_events')
    op.drop_index(op.f('ix_users_email'), table_name='users')
    op.drop_table('users')
