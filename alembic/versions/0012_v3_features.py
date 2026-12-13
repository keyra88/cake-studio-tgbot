"""V12: category ordering, scheduled stock visibility, showcase list mode, notification media/HTML

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "categories",
        sa.Column(
            "sort_order",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.execute(
        """
        WITH ranked AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY LOWER(name), name, id) - 1 AS pos
            FROM categories
        )
        UPDATE categories AS c
        SET sort_order = r.pos
        FROM ranked AS r
        WHERE c.id = r.id
        """
    )

    op.add_column(
        "store_settings",
        sa.Column(
            "stock_visible_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "store_settings",
        sa.Column(
            "showcase_list_mode",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )

    op.add_column(
        "notifications",
        sa.Column(
            "photo_file_id",
            sa.String(length=255),
            nullable=True,
        ),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "is_html",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("notifications", "is_html")
    op.drop_column("notifications", "photo_file_id")
    op.drop_column("store_settings", "showcase_list_mode")
    op.drop_column("store_settings", "stock_visible_at")
    op.drop_column("categories", "sort_order")
