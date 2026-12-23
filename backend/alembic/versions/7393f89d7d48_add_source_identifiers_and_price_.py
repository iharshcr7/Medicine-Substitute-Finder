"""add source identifiers and price provenance

Revision ID: 7393f89d7d48
Revises: 824cbfcb93e2
Create Date: 2026-12-20 20:19:28.571508

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7393f89d7d48'
down_revision: Union[str, Sequence[str], None] = '824cbfcb93e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('medicines', sa.Column('source_product_id', sa.String(length=100), nullable=True))
    op.create_index(
        'uq_medicines_source_product_id', 'medicines', ['source_product_id'], unique=True
    )

    # No validated pack information means no per-unit price can be computed.
    op.alter_column(
        'price_history', 'price_per_unit',
        existing_type=sa.Numeric(precision=12, scale=4), nullable=True,
    )
    op.add_column('price_history', sa.Column(
        'effective_date_basis', sa.String(length=30),
        server_default='source', nullable=False,
    ))
    op.add_column('price_history', sa.Column(
        'source_price_id', sa.String(length=255), nullable=True,
    ))
    op.create_index(
        'uq_price_history_source_price_id', 'price_history', ['source_price_id'], unique=True
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_price_history_source_price_id', table_name='price_history')
    op.drop_column('price_history', 'source_price_id')
    op.drop_column('price_history', 'effective_date_basis')
    op.alter_column(
        'price_history', 'price_per_unit',
        existing_type=sa.Numeric(precision=12, scale=4), nullable=False,
    )
    op.drop_index('uq_medicines_source_product_id', table_name='medicines')
    op.drop_column('medicines', 'source_product_id')
