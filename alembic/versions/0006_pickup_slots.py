"""V6: configurable pickup slots and fixed pickup_at timestamp on orders

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-02

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pickup_slots_table = op.create_table(
        "pickup_slots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day_offset", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.String(length=5), nullable=False),
        sa.Column("end_time", sa.String(length=5), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.bulk_insert(
        pickup_slots_table,
        [
            {
                "day_offset": 0,
                "start_time": "09:00",
                "end_time": "13:00",
                "is_active": True,
            },
            {
                "day_offset": 1,
                "start_time": "09:00",
                "end_time": "13:00",
                "is_active": True,
            },
        ],
    )
    op.add_column(
        "orders",
        sa.Column("pickup_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("orders", "pickup_at")
    op.drop_table("pickup_slots")
