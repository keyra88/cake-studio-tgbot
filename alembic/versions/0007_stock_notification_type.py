"""V7: add STOCK value to notification_type enum

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text("ALTER TYPE notification_type ADD VALUE IF NOT EXISTS 'STOCK'")
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM notification_subscriptions "
            "WHERE notification_type::text = 'STOCK'"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM notifications WHERE notification_type::text = 'STOCK'"
        )
    )
    op.execute(
        sa.text(
            "CREATE TYPE notification_type_old AS ENUM "
            "('ARRIVALS', 'ANNOUNCEMENTS')"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE notification_subscriptions "
            "ALTER COLUMN notification_type TYPE notification_type_old "
            "USING notification_type::text::notification_type_old"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE notifications "
            "ALTER COLUMN notification_type TYPE notification_type_old "
            "USING notification_type::text::notification_type_old"
        )
    )
    op.execute(sa.text("DROP TYPE notification_type"))
    op.execute(
        sa.text("ALTER TYPE notification_type_old RENAME TO notification_type")
    )
