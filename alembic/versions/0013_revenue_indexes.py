"""V13: PostgreSQL covering/partial indexes for high-volume revenue queries

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-13

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_orders_completed_created_cover
            ON orders (created_at)
            INCLUDE (id, total_price)
            WHERE status = 'COMPLETED'
            """
        )
        op.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_order_items_order_agg_cover
            ON order_items (order_id)
            INCLUDE (dessert_id, dessert_name, quantity, price_per_item)
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_order_items_order_agg_cover")
        op.execute("DROP INDEX IF EXISTS ix_orders_completed_created_cover")
