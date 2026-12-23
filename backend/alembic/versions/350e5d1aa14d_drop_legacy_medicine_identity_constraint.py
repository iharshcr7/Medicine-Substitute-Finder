"""drop legacy medicine identity constraint

Revision ID: 350e5d1aa14d
Revises: 7393f89d7d48
Create Date: 2026-12-20 20:39:17.711594

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '350e5d1aa14d'
down_revision: Union[str, Sequence[str], None] = '7393f89d7d48'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Drop only the legacy medicine identity constraint.

    Medicine identity is medicines.source_product_id (unique index); brand +
    manufacturer + pack_size cannot identify a product because legitimate
    variants share it. The index backing this constraint is owned by the
    constraint and is dropped with it.
    """
    op.drop_constraint(
        'uq_medicines_brand_manufacturer_pack', 'medicines', type_='unique'
    )


def downgrade() -> None:
    """Restore the legacy constraint (fails if conflicting variants exist)."""
    op.create_unique_constraint(
        'uq_medicines_brand_manufacturer_pack',
        'medicines',
        ['brand_name', 'manufacturer_id', 'pack_size'],
    )
