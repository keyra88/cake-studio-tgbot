"""V9: add SENDING value to notification_status enum

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text("ALTER TYPE notification_status ADD VALUE IF NOT EXISTS 'SENDING'")
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE notifications SET status = 'CANCELLED' "
            "WHERE status::text = 'SENDING'"
        )
    )
    op.execute(
        sa.text(
            "CREATE TYPE notification_status_old AS ENUM "
            "('SCHEDULED', 'SENT', 'CANCELLED')"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE notifications "
            "ALTER COLUMN status DROP DEFAULT"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE notifications "
            "ALTER COLUMN status TYPE notification_status_old "
            "USING status::text::notification_status_old"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE notifications "
            "ALTER COLUMN status SET DEFAULT 'SCHEDULED'"
        )
    )
    op.execute(sa.text("DROP TYPE notification_status"))
    op.execute(
        sa.text("ALTER TYPE notification_status_old RENAME TO notification_status")
    )
