"""V10: add performance indexes for orders, items, desserts, and scheduler

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_desserts_category_id", "desserts", ["category_id"])
    op.create_index(
        "ix_orders_user_created",
        "orders",
        ["user_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_orders_status_created",
        "orders",
        ["status", sa.text("created_at DESC")],
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_index("ix_order_items_dessert_id", "order_items", ["dessert_id"])
    op.create_index(
        "ix_notifications_scheduled_due",
        "notifications",
        ["scheduled_at"],
        postgresql_where=sa.text("status = 'SCHEDULED'"),
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_scheduled_due", table_name="notifications")
    op.drop_index("ix_order_items_dessert_id", table_name="order_items")
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_index("ix_orders_status_created", table_name="orders")
    op.drop_index("ix_orders_user_created", table_name="orders")
    op.drop_index("ix_desserts_category_id", table_name="desserts")
