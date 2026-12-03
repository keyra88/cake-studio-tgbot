"""Pickup time slot parsing, timestamp computation, and CRUD operations."""

import re
from datetime import datetime, timedelta
from typing import Optional, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import PickupSlot
from bot.utils.time import STUDIO_TZ, now_studio, studio_naive_to_utc

TIME_RANGE_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})(?:\s*[-–—]\s*(\d{1,2}):(\d{2}))?\s*$"
)


def parse_time_slot_input(raw: str) -> tuple[str, Optional[str]]:
    """Parse 'HH:MM' or 'HH:MM - HH:MM' slot string into normalized strings."""
    match = TIME_RANGE_RE.match(raw or "")
    if not match:
        raise ValueError("Invalid time slot format")

    sh, sm = int(match.group(1)), int(match.group(2))
    if not (0 <= sh <= 23 and 0 <= sm <= 59):
        raise ValueError("Invalid start time")

    start_str = f"{sh:02d}:{sm:02d}"
    if match.group(3) is None:
        return start_str, None

    eh, em = int(match.group(3)), int(match.group(4))
    if not (0 <= eh <= 23 and 0 <= em <= 59):
        raise ValueError("Invalid end time")
    if (eh, em) <= (sh, sm):
        raise ValueError("End time must be after start time")

    return start_str, f"{eh:02d}:{em:02d}"


def compute_slot_pickup_at(
    slot: PickupSlot,
    reference_now: Optional[datetime] = None,
) -> datetime:
    """Compute exact UTC pickup start timestamp from a PickupSlot in studio TZ."""
    now_local = (
        reference_now.astimezone(STUDIO_TZ)
        if reference_now is not None
        else now_studio()
    )
    hour_str, min_str = slot.start_time.split(":")
    target_date = (now_local + timedelta(days=slot.day_offset)).date()
    pickup_local = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        int(hour_str),
        int(min_str),
        0,
        tzinfo=STUDIO_TZ,
    )
    return studio_naive_to_utc(pickup_local)


async def get_active_pickup_slots(session: AsyncSession) -> Sequence[PickupSlot]:
    """Return active pickup slots ordered by day offset and start time."""
    result = await session.execute(
        select(PickupSlot)
        .where(PickupSlot.is_active.is_(True))
        .order_by(
            PickupSlot.day_offset.asc(),
            PickupSlot.start_time.asc(),
            PickupSlot.id.asc(),
        )
    )
    return result.scalars().all()


async def get_all_pickup_slots(session: AsyncSession) -> Sequence[PickupSlot]:
    """Return all pickup slots ordered by day offset and start time."""
    result = await session.execute(
        select(PickupSlot).order_by(
            PickupSlot.day_offset.asc(),
            PickupSlot.start_time.asc(),
            PickupSlot.id.asc(),
        )
    )
    return result.scalars().all()


async def get_pickup_slot(
    session: AsyncSession,
    slot_id: int,
) -> Optional[PickupSlot]:
    """Return a PickupSlot by ID."""
    return await session.get(PickupSlot, slot_id)


async def create_pickup_slot(
    session: AsyncSession,
    day_offset: int,
    start_time: str,
    end_time: Optional[str],
) -> PickupSlot:
    """Create and persist a new active pickup slot."""
    slot = PickupSlot(
        day_offset=day_offset,
        start_time=start_time,
        end_time=end_time,
        is_active=True,
    )
    session.add(slot)
    await session.flush()
    return slot


async def update_pickup_slot_time(
    session: AsyncSession,
    slot_id: int,
    start_time: str,
    end_time: Optional[str],
) -> Optional[PickupSlot]:
    """Update the start and optional end time of a pickup slot."""
    slot = await session.get(PickupSlot, slot_id)
    if slot:
        slot.start_time = start_time
        slot.end_time = end_time
        await session.flush()
    return slot


async def update_pickup_slot_day(
    session: AsyncSession,
    slot_id: int,
    day_offset: int,
) -> Optional[PickupSlot]:
    """Update the day offset (today/tomorrow) of a pickup slot."""
    slot = await session.get(PickupSlot, slot_id)
    if slot:
        slot.day_offset = day_offset
        await session.flush()
    return slot


async def toggle_pickup_slot(
    session: AsyncSession,
    slot_id: int,
) -> Optional[PickupSlot]:
    """Toggle active state of a pickup slot."""
    slot = await session.get(PickupSlot, slot_id)
    if slot:
        slot.is_active = not slot.is_active
        await session.flush()
    return slot


async def delete_pickup_slot(
    session: AsyncSession,
    slot_id: int,
) -> bool:
    """Delete a pickup slot by ID, returning True if it existed."""
    slot = await session.get(PickupSlot, slot_id)
    if slot is None:
        return False
    await session.execute(delete(PickupSlot).where(PickupSlot.id == slot_id))
    await session.flush()
    return True
