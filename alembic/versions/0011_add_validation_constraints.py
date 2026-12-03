"""V11: add validation CHECK constraints on desserts, stock, and order_items

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        "dessert_price_positive",
        "desserts",
        "price > 0",
    )
    op.create_check_constraint(
        "stock_quantity_max",
        "stock",
        "quantity <= 100000",
    )
    op.create_check_constraint(
        "order_item_quantity_positive",
        "order_items",
        "quantity > 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        "order_item_quantity_positive",
        "order_items",
        type_="check",
    )
    op.drop_constraint(
        "stock_quantity_max",
        "stock",
        type_="check",
    )
    op.drop_constraint(
        "dessert_price_positive",
        "desserts",
        type_="check",
    )
