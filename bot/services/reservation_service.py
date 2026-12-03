"""Temporary checkout stock reservations and background cleanup."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from aiogram import Bot
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.config import settings
from bot.database.models import Dessert, Stock, StockReservation
from bot.services.catalog_service import is_stock_visible
from bot.utils.formatting import format_qty, h
from bot.utils.telegram import safe_send_message

logger = logging.getLogger(__name__)

RESERVATION_TTL_MINUTES = settings.RESERVATION_TTL_MINUTES
CLEANUP_ITERATION_TIMEOUT = 30.0


async def release_reservation_row(
    session: AsyncSession,
    reservation: StockReservation,
) -> None:
    """Restore reserved stock for one reservation row and remove it."""
    stock_result = await session.execute(
        select(Stock)
        .where(Stock.dessert_id == reservation.dessert_id)
        .with_for_update()
    )
    stock = stock_result.scalar_one_or_none()
    if stock is not None:
        stock.quantity += reservation.quantity
    await session.execute(
        delete(StockReservation).where(StockReservation.id == reservation.id)
    )


async def release_user_reservations(
    session: AsyncSession,
    user_id: int,
) -> int:
    """Release all active stock reservations for a user back to stock."""
    result = await session.execute(
        select(StockReservation)
        .where(StockReservation.user_id == user_id)
        .order_by(StockReservation.dessert_id.asc())
        .with_for_update()
    )
    reservations = result.scalars().all()
    if not reservations:
        return 0

    for res in reservations:
        await release_reservation_row(session, res)
    await session.flush()
    return len(reservations)


async def reserve_cart_items(
    session: AsyncSession,
    user_id: int,
    items: list[dict],
    ttl_minutes: int = RESERVATION_TTL_MINUTES,
) -> tuple[bool, list[str], Optional[datetime]]:
    """Atomically reserve cart items for a user for ttl_minutes.

    Releases any prior holds of this user first, then locks stock rows in
    deterministic order. Returns (ok, shortage_messages, expires_at).
    """
    await release_user_reservations(session, user_id)

    if not await is_stock_visible(session):
        return False, ["  • Витрина сейчас скрыта на обновление"], None

    sorted_items = sorted(items, key=lambda it: it["dessert_id"])
    locked_rows: list[tuple[dict, Optional[Dessert], Optional[Stock]]] = []
    shortages: list[str] = []

    for item in sorted_items:
        dessert_id = item["dessert_id"]
        stock_result = await session.execute(
            select(Stock)
            .where(Stock.dessert_id == dessert_id)
            .with_for_update()
        )
        stock = stock_result.scalar_one_or_none()
        dessert = await session.get(Dessert, dessert_id)
        available = stock.quantity if dessert and stock is not None else 0
        if available <= 0:
            shortages.append(f"  • «{h(item['name'])}» — нет в наличии")
        elif item["quantity"] > available:
            shortages.append(
                f"  • «{h(item['name'])}» — доступно {format_qty(available)} "
                f"(в корзине {format_qty(item['quantity'])})"
            )
        locked_rows.append((item, dessert, stock))

    if shortages:
        return False, shortages, None

    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)
    for item, dessert, stock in locked_rows:
        assert stock is not None and dessert is not None
        qty = item["quantity"]
        stock.quantity -= qty
        session.add(
            StockReservation(
                user_id=user_id,
                dessert_id=dessert.id,
                quantity=qty,
                expires_at=expires_at,
            )
        )

    await session.flush()
    return True, [], expires_at


async def has_active_user_reservations(
    session: AsyncSession,
    user_id: int,
) -> bool:
    """Return True if the user currently holds at least one unexpired reservation."""
    now = datetime.now(timezone.utc)
    result = await session.execute(
        select(StockReservation.id)
        .where(
            StockReservation.user_id == user_id,
            StockReservation.expires_at > now,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def release_expired_reservations(
    session_factory: async_sessionmaker,
    bot: Optional[Bot] = None,
) -> int:
    """Restore stock for expired reservations and optionally notify affected users."""
    now = datetime.now(timezone.utc)
    released = 0
    expired_user_ids: set[int] = set()
    async with session_factory() as session:
        result = await session.execute(
            select(StockReservation)
            .where(StockReservation.expires_at <= now)
            .order_by(StockReservation.dessert_id.asc())
            .with_for_update(skip_locked=True)
        )
        expired = result.scalars().all()
        for res in expired:
            expired_user_ids.add(res.user_id)
            await release_reservation_row(session, res)
            released += 1
        await session.commit()

    if bot is not None and expired_user_ids:
        notice_text = (
            f"⏳ <b>Время {RESERVATION_TTL_MINUTES}-минутного резерва истекло</b>\n\n"
            f"Зарезервированные десерты возвращены в наличие. "
            f"Откройте 🛒 Корзину, чтобы оформить заказ заново."
        )
        for uid in sorted(expired_user_ids):
            await safe_send_message(
                bot,
                uid,
                notice_text,
                context="reservation_expired",
            )
    return released


async def reservation_cleanup_loop(
    session_factory: async_sessionmaker,
    interval: float = 15.0,
    iteration_timeout: float = CLEANUP_ITERATION_TIMEOUT,
    bot: Optional[Bot] = None,
) -> None:
    """Background loop that releases expired checkout stock reservations."""
    logger.info(
        "⏳ Reservation cleanup loop started (interval=%ss, timeout=%ss)",
        interval,
        iteration_timeout,
    )
    while True:
        try:
            count = await asyncio.wait_for(
                release_expired_reservations(session_factory, bot=bot),
                timeout=iteration_timeout,
            )
            if count:
                logger.info(
                    "♻️ Released %d expired checkout reservation(s)",
                    count,
                )
        except asyncio.CancelledError:
            logger.info("⏳ Reservation cleanup loop stopped")
            raise
        except asyncio.TimeoutError:
            logger.error(
                "Reservation cleanup iteration timed out after %.1fs",
                iteration_timeout,
            )
        except Exception:
            logger.exception("Error in reservation cleanup loop")
        await asyncio.sleep(interval)
