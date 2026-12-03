"""CRUD operations for categories, desserts, and stock."""

from decimal import Decimal
from typing import Any, Optional, Sequence

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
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

DEFAULT_SETTINGS_ID = 1
_STOCK_VISIBLE_CACHE_KEY = "stock_visible"


async def is_stock_visible(session: AsyncSession) -> bool:
    """Return whether entered stock quantities are visible to customers."""
    hit, cached = app_cache.get(_STOCK_VISIBLE_CACHE_KEY, session)
    if hit:
        return bool(cached)

    settings_row = await session.get(StoreSettings, DEFAULT_SETTINGS_ID)
    visible = settings_row.stock_visible if settings_row is not None else True
    app_cache.set(_STOCK_VISIBLE_CACHE_KEY, session, visible)
    return visible


async def toggle_stock_visibility(session: AsyncSession) -> bool:
    """Toggle customer stock visibility and return the new boolean state."""
    settings_row = await session.get(StoreSettings, DEFAULT_SETTINGS_ID)
    if settings_row is None:
        settings_row = StoreSettings(
            id=DEFAULT_SETTINGS_ID, stock_visible=False,
        )
        session.add(settings_row)
    else:
        settings_row.stock_visible = not settings_row.stock_visible
    await session.flush()
    app_cache.set(_STOCK_VISIBLE_CACHE_KEY, session, settings_row.stock_visible)
    return settings_row.stock_visible


async def get_categories_with_stock(session: AsyncSession) -> Sequence[Category]:
    """Return categories that have at least one in-stock dessert."""
    if not await is_stock_visible(session):
        return []
    result = await session.execute(
        select(Category)
        .join(Dessert, Dessert.category_id == Category.id)
        .join(Stock, Stock.dessert_id == Dessert.id)
        .where(Stock.quantity > 0)
        .distinct()
        .order_by(Category.name)
    )
    return result.scalars().all()


async def get_all_categories(session: AsyncSession) -> Sequence[Category]:
    result = await session.execute(
        select(Category).order_by(Category.name)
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
    category = Category(name=name)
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
    """Return categories that have at least one dessert with counts."""
    result = await session.execute(
        select(Category, func.count(Dessert.id))
        .join(Dessert, Dessert.category_id == Category.id)
        .group_by(Category.id)
        .order_by(func.lower(Category.name), Category.name)
    )
    return [(cat, int(cnt)) for cat, cnt in result.all()]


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
