"""CRUD operations for categories, desserts, stock, and showcase settings."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Sequence

from sqlalchemy import case, delete, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from bot.database.models import (
    Category,
    Dessert,
    OrderItem,
    Stock,
    StockReservation,
    StoreSettings,
)
from bot.utils.cache import app_cache
from bot.utils.time import studio_naive_to_utc

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS_ID = 1
LIST_MODE_AUTO_THRESHOLD = 5
_STORE_SETTINGS_CACHE_KEY = "store_settings"
_CATEGORY_ORDER = (
    Category.sort_order.asc(),
    func.lower(Category.name),
    Category.name,
    Category.id.asc(),
)


@dataclass(frozen=True)
class _StoreSettingsSnapshot:
    stock_visible: bool
    stock_visible_at: Optional[datetime]
    showcase_list_mode: bool


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _snapshot_from_row(row: Optional[StoreSettings]) -> _StoreSettingsSnapshot:
    if row is None:
        return _StoreSettingsSnapshot(
            stock_visible=True,
            stock_visible_at=None,
            showcase_list_mode=False,
        )
    return _StoreSettingsSnapshot(
        stock_visible=row.stock_visible,
        stock_visible_at=_ensure_utc(row.stock_visible_at),
        showcase_list_mode=row.showcase_list_mode,
    )


async def _get_or_create_store_settings(session: AsyncSession) -> StoreSettings:
    row = await session.get(StoreSettings, DEFAULT_SETTINGS_ID)
    if row is None:
        row = StoreSettings(
            id=DEFAULT_SETTINGS_ID,
            stock_visible=True,
            stock_visible_at=None,
            showcase_list_mode=False,
        )
        session.add(row)
        await session.flush()
    return row


def _cache_settings(session: AsyncSession, row: Optional[StoreSettings]) -> _StoreSettingsSnapshot:
    snap = _snapshot_from_row(row)
    app_cache.set(_STORE_SETTINGS_CACHE_KEY, session, snap)
    return snap


async def _get_settings_snapshot(session: AsyncSession) -> _StoreSettingsSnapshot:
    hit, cached = app_cache.get(_STORE_SETTINGS_CACHE_KEY, session)
    if hit and isinstance(cached, _StoreSettingsSnapshot):
        return cached
    row = await session.get(StoreSettings, DEFAULT_SETTINGS_ID)
    return _cache_settings(session, row)


async def _activate_due_stock_visibility(session: AsyncSession) -> None:
    row = await session.get(StoreSettings, DEFAULT_SETTINGS_ID)
    if row is not None and not row.stock_visible:
        row.stock_visible = True
        row.stock_visible_at = None
        await session.flush()
    _cache_settings(session, row)


async def is_stock_visible(session: AsyncSession) -> bool:
    """Return whether stock is visible to customers, activating due schedules."""
    snap = await _get_settings_snapshot(session)
    if (
        not snap.stock_visible
        and snap.stock_visible_at is not None
        and datetime.now(timezone.utc) >= snap.stock_visible_at
    ):
        await _activate_due_stock_visibility(session)
        return True
    return snap.stock_visible


async def get_stock_visible_at(session: AsyncSession) -> Optional[datetime]:
    """Return scheduled UTC activation time if visibility is currently hidden."""
    if await is_stock_visible(session):
        return None
    snap = await _get_settings_snapshot(session)
    return snap.stock_visible_at


async def toggle_stock_visibility(session: AsyncSession) -> bool:
    """Toggle customer stock visibility, clearing any pending schedule."""
    row = await _get_or_create_store_settings(session)
    row.stock_visible = not row.stock_visible
    row.stock_visible_at = None
    await session.flush()
    _cache_settings(session, row)
    return row.stock_visible


async def schedule_stock_visibility(
    session: AsyncSession,
    visible_at: datetime,
) -> StoreSettings:
    """Hide stock until ``visible_at`` and schedule automatic activation."""
    row = await _get_or_create_store_settings(session)
    row.stock_visible = False
    row.stock_visible_at = studio_naive_to_utc(visible_at)
    await session.flush()
    _cache_settings(session, row)
    return row


async def cancel_scheduled_stock_visibility(session: AsyncSession) -> StoreSettings:
    """Clear scheduled stock visibility activation without revealing stock."""
    row = await _get_or_create_store_settings(session)
    row.stock_visible_at = None
    await session.flush()
    _cache_settings(session, row)
    return row


async def is_showcase_list_mode(session: AsyncSession) -> bool:
    """Return whether admin explicitly enabled flat list showcase mode."""
    snap = await _get_settings_snapshot(session)
    return snap.showcase_list_mode


async def toggle_showcase_mode(session: AsyncSession) -> bool:
    """Toggle showcase visualization mode between categories and flat list."""
    row = await _get_or_create_store_settings(session)
    row.showcase_list_mode = not row.showcase_list_mode
    await session.flush()
    _cache_settings(session, row)
    return row.showcase_list_mode


async def process_due_stock_visibility(
    session_factory: async_sessionmaker,
) -> bool:
    """Activate stock visibility in DB when the scheduled time is reached."""
    now = datetime.now(timezone.utc)
    activated = False
    async with session_factory() as session:
        result = await session.execute(
            select(StoreSettings)
            .where(
                StoreSettings.id == DEFAULT_SETTINGS_ID,
                StoreSettings.stock_visible.is_(False),
                StoreSettings.stock_visible_at.is_not(None),
                StoreSettings.stock_visible_at <= now,
            )
            .with_for_update()
        )
        row = result.scalar_one_or_none()
        if row is not None:
            row.stock_visible = True
            row.stock_visible_at = None
            activated = True
        await session.commit()

    if activated:
        app_cache.invalidate(_STORE_SETTINGS_CACHE_KEY)
    return activated


async def stock_visibility_scheduler_loop(
    session_factory: async_sessionmaker,
    interval: float = 15.0,
) -> None:
    """Background loop that reveals stock visibility at the scheduled timestamp."""
    logger.info("⏰ Stock visibility scheduler started (interval=%ss)", interval)
    while True:
        try:
            activated = await asyncio.wait_for(
                process_due_stock_visibility(session_factory),
                timeout=30.0,
            )
            if activated:
                logger.info("🟢 Stock visibility activated on schedule")
        except asyncio.CancelledError:
            logger.info("⏰ Stock visibility scheduler stopped")
            raise
        except asyncio.TimeoutError:
            logger.error("Stock visibility scheduler iteration timed out")
        except Exception:
            logger.exception("Error in stock visibility scheduler loop")
        await asyncio.sleep(interval)


async def get_categories_with_stock(session: AsyncSession) -> Sequence[Category]:
    """Return categories that have at least one in-stock dessert."""
    if not await is_stock_visible(session):
        return []
    has_in_stock_dessert = exists(
        select(1)
        .select_from(Dessert)
        .join(Stock, Stock.dessert_id == Dessert.id)
        .where(
            Dessert.category_id == Category.id,
            Stock.quantity > 0,
        )
    )
    result = await session.execute(
        select(Category)
        .where(has_in_stock_dessert)
        .order_by(*_CATEGORY_ORDER)
    )
    return result.scalars().all()


async def get_all_in_stock_desserts(session: AsyncSession) -> Sequence[Dessert]:
    """Return all desserts with stock > 0 ordered by category order and name."""
    if not await is_stock_visible(session):
        return []
    result = await session.execute(
        select(Dessert)
        .join(Stock, Stock.dessert_id == Dessert.id)
        .join(Category, Category.id == Dessert.category_id)
        .options(
            selectinload(Dessert.stock),
            selectinload(Dessert.category),
        )
        .where(Stock.quantity > 0)
        .order_by(
            *_CATEGORY_ORDER,
            func.lower(Dessert.name),
            Dessert.name,
            Dessert.id.asc(),
        )
    )
    return result.scalars().all()


async def should_use_list_showcase(
    session: AsyncSession,
    in_stock_desserts: Optional[Sequence[Dessert]] = None,
) -> tuple[bool, list[Dessert]]:
    """Return (use_list_mode, in_stock_desserts) applying auto-list threshold <= 5."""
    desserts = (
        list(in_stock_desserts)
        if in_stock_desserts is not None
        else list(await get_all_in_stock_desserts(session))
    )
    admin_list_mode = await is_showcase_list_mode(session)
    use_list = admin_list_mode or len(desserts) <= LIST_MODE_AUTO_THRESHOLD
    return use_list, desserts


async def count_in_stock_desserts(session: AsyncSession) -> int:
    """Count distinct dessert positions currently having stock > 0."""
    result = await session.execute(
        select(func.count(Stock.id)).where(Stock.quantity > 0)
    )
    return int(result.scalar_one() or 0)


async def get_all_categories(session: AsyncSession) -> Sequence[Category]:
    result = await session.execute(
        select(Category).order_by(*_CATEGORY_ORDER)
    )
    return result.scalars().all()


async def get_category(
    session: AsyncSession, category_id: int,
) -> Optional[Category]:
    return await session.get(Category, category_id)


async def get_category_by_name(
    session: AsyncSession, name: str,
) -> Optional[Category]:
    result = await session.execute(
        select(Category).where(Category.name == name)
    )
    return result.scalar_one_or_none()


async def create_category(
    session: AsyncSession, name: str,
) -> Category:
    max_order = (
        await session.execute(
            select(func.coalesce(func.max(Category.sort_order), -1))
        )
    ).scalar_one()
    category = Category(name=name, sort_order=int(max_order) + 1)
    session.add(category)
    await session.flush()
    return category


async def update_category_name(
    session: AsyncSession, category_id: int, name: str,
) -> Optional[Category]:
    category = await session.get(Category, category_id)
    if category:
        category.name = name
        await session.flush()
    return category


async def delete_category(
    session: AsyncSession, category_id: int,
) -> bool:
    """Permanently delete a category and all its desserts in batched queries."""
    category = await session.get(Category, category_id)
    if category is None:
        return False

    rows = (
        await session.execute(
            select(Dessert.id, Dessert.name).where(
                Dessert.category_id == category_id,
            )
        )
    ).all()
    if rows:
        dessert_ids = [row[0] for row in rows]
        await session.execute(
            update(OrderItem)
            .where(OrderItem.dessert_id.in_(dessert_ids))
            .values(
                dessert_name=case(
                    {did: dname for did, dname in rows},
                    value=OrderItem.dessert_id,
                ),
                dessert_id=None,
            )
        )
        await session.execute(
            delete(StockReservation).where(
                StockReservation.dessert_id.in_(dessert_ids),
            )
        )
        await session.execute(
            delete(Stock).where(Stock.dessert_id.in_(dessert_ids))
        )
        await session.execute(
            delete(Dessert).where(Dessert.id.in_(dessert_ids))
        )

    await session.execute(
        delete(Category).where(Category.id == category_id)
    )
    await session.flush()
    return True


async def get_desserts_by_ids(
    session: AsyncSession,
    dessert_ids: Sequence[int],
) -> dict[int, Dessert]:
    """Load multiple desserts with categories in a single batch query."""
    ids = list(dict.fromkeys(dessert_ids))
    if not ids:
        return {}
    result = await session.execute(
        select(Dessert)
        .options(selectinload(Dessert.category))
        .where(Dessert.id.in_(ids))
    )
    return {d.id: d for d in result.scalars().all()}


async def get_desserts_by_category(
    session: AsyncSession,
    category_id: int,
) -> Sequence[Dessert]:
    query = (
        select(Dessert)
        .options(selectinload(Dessert.stock))
        .where(Dessert.category_id == category_id)
        .order_by(Dessert.name)
    )
    result = await session.execute(query)
    return result.scalars().all()


async def get_dessert(
    session: AsyncSession, dessert_id: int,
) -> Optional[Dessert]:
    result = await session.execute(
        select(Dessert)
        .options(
            selectinload(Dessert.stock),
            selectinload(Dessert.category),
        )
        .where(Dessert.id == dessert_id)
    )
    return result.scalar_one_or_none()


async def create_dessert(
    session: AsyncSession,
    category_id: int,
    name: str,
    description: Optional[str],
    price: Decimal,
    photo_file_id: Optional[str],
) -> Dessert:
    dessert = Dessert(
        category_id=category_id,
        name=name,
        description=description,
        price=price,
        photo_file_id=photo_file_id,
    )
    session.add(dessert)
    await session.flush()

    stock = Stock(dessert_id=dessert.id, quantity=0)
    session.add(stock)
    await session.flush()
    return dessert


async def update_dessert_field(
    session: AsyncSession,
    dessert_id: int,
    field: str,
    value: Any,
) -> Optional[Dessert]:
    dessert = await session.get(Dessert, dessert_id)
    if dessert:
        setattr(dessert, field, value)
        if (
            field == "price"
            and dessert.discount_price is not None
            and dessert.discount_price >= value
        ):
            dessert.discount_price = None
        await session.flush()
    return dessert


async def set_dessert_discount(
    session: AsyncSession,
    dessert_id: int,
    discount_price: Optional[Decimal],
) -> Optional[Dessert]:
    """Set or clear a dessert's discounted price."""
    dessert = await session.get(Dessert, dessert_id)
    if dessert is None:
        return None
    if discount_price is not None and (
        discount_price <= 0 or discount_price >= dessert.price
    ):
        raise ValueError("Discount price must be > 0 and < base price")
    dessert.discount_price = discount_price
    await session.flush()
    return dessert


async def delete_dessert(
    session: AsyncSession, dessert_id: int,
) -> bool:
    """Permanently delete a dessert while preserving order item history."""
    dessert = await session.get(Dessert, dessert_id)
    if dessert is None:
        return False

    await session.execute(
        update(OrderItem)
        .where(OrderItem.dessert_id == dessert_id)
        .values(dessert_id=None, dessert_name=dessert.name)
    )
    await session.execute(
        delete(Stock).where(Stock.dessert_id == dessert_id)
    )
    await session.execute(
        delete(Dessert).where(Dessert.id == dessert_id)
    )
    await session.flush()
    return True


async def get_all_desserts(
    session: AsyncSession,
) -> Sequence[Dessert]:
    result = await session.execute(
        select(Dessert)
        .options(
            selectinload(Dessert.stock),
            selectinload(Dessert.category),
        )
        .order_by(Dessert.name)
    )
    return result.scalars().all()


async def get_stock_categories(
    session: AsyncSession,
) -> list[tuple[Category, int]]:
    """Return categories that have at least one dessert with counts, ordered."""
    result = await session.execute(
        select(Category, func.count(Dessert.id))
        .join(Dessert, Dessert.category_id == Category.id)
        .group_by(Category.id)
        .order_by(*_CATEGORY_ORDER)
    )
    return [(cat, int(cnt)) for cat, cnt in result.all()]


async def move_stock_category(
    session: AsyncSession,
    category_id: int,
    direction: str,
) -> Optional[int]:
    """Move a stock category up or down in display order. Returns new 0-based index."""
    stock_cats = await get_stock_categories(session)
    stock_ids = [cat.id for cat, _ in stock_cats]
    if category_id not in stock_ids:
        return None

    idx = stock_ids.index(category_id)
    if direction == "up":
        if idx == 0:
            return 0
        new_idx = idx - 1
    elif direction == "down":
        if idx >= len(stock_ids) - 1:
            return idx
        new_idx = idx + 1
    else:
        return idx

    stock_ids[idx], stock_ids[new_idx] = stock_ids[new_idx], stock_ids[idx]

    all_cats = await get_all_categories(session)
    stock_set = set(stock_ids)
    ordered_ids = stock_ids + [c.id for c in all_cats if c.id not in stock_set]

    cats_by_id = {c.id: c for c in all_cats}
    for pos, cid in enumerate(ordered_ids):
        cat = cats_by_id.get(cid)
        if cat is not None and cat.sort_order != pos:
            cat.sort_order = pos

    await session.flush()
    return new_idx


async def update_stock(
    session: AsyncSession, dessert_id: int, quantity: int,
) -> Stock:
    result = await session.execute(
        select(Stock).where(Stock.dessert_id == dessert_id)
    )
    stock = result.scalar_one_or_none()
    if stock:
        stock.quantity = quantity
        await session.flush()
    else:
        stock = Stock(dessert_id=dessert_id, quantity=quantity)
        session.add(stock)
        await session.flush()
    return stock


async def reset_all_stock(session: AsyncSession) -> None:
    await session.execute(delete(StockReservation))
    await session.execute(update(Stock).values(quantity=0))
    await session.flush()
