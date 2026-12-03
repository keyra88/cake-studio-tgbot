"""V3: allow deleting desserts and categories safely

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "order_items",
        sa.Column("dessert_name", sa.String(255), nullable=True),
    )
    op.execute(
        "UPDATE order_items SET dessert_name = d.name "
        "FROM desserts d WHERE order_items.dessert_id = d.id"
    )
    op.alter_column(
        "order_items",
        "dessert_id",
        existing_type=sa.Integer(),
        nullable=True,
    )
    op.drop_constraint(
        "order_items_dessert_id_fkey", "order_items", type_="foreignkey",
    )
    op.create_foreign_key(
        "order_items_dessert_id_fkey",
        "order_items",
        "desserts",
        ["dessert_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.drop_constraint(
        "stock_dessert_id_fkey", "stock", type_="foreignkey",
    )
    op.create_foreign_key(
        "stock_dessert_id_fkey",
        "stock",
        "desserts",
        ["dessert_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "stock_dessert_id_fkey", "stock", type_="foreignkey",
    )
    op.create_foreign_key(
        "stock_dessert_id_fkey",
        "stock",
        "desserts",
        ["dessert_id"],
        ["id"],
    )

    op.execute("DELETE FROM order_items WHERE dessert_id IS NULL")
    op.drop_constraint(
        "order_items_dessert_id_fkey", "order_items", type_="foreignkey",
    )
    op.alter_column(
        "order_items",
        "dessert_id",
        existing_type=sa.Integer(),
        nullable=False,
    )
    op.create_foreign_key(
        "order_items_dessert_id_fkey",
        "order_items",
        "desserts",
        ["dessert_id"],
        ["id"],
    )
    op.drop_column("order_items", "dessert_name")
