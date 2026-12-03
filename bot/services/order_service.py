"""Concurrency-safe booking creation, order queries, status updates, and cancellation."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings

from bot.database.models import (
    Dessert,
    Order,
    OrderItem,
    OrderStatus,
    Stock,
    StockReservation,
)
from bot.services.catalog_service import is_stock_visible
from bot.services.reservation_service import (
    release_reservation_row,
    release_user_reservations,
)
from bot.utils.time import (
    STUDIO_TZ,
    now_studio,
    studio_naive_to_utc,
    to_studio_tz,
)


class InsufficientStockError(Exception):
    """Raised when a booking requests more items than currently in stock."""

    def __init__(
        self,
        dessert_name: str,
        available: int,
        requested: int,
    ) -> None:
        self.dessert_name = dessert_name
        self.available = available
        self.requested = requested
        super().__init__(
            f"Недостаточно «{dessert_name}» в наличии: "
            f"доступно {available}, запрошено {requested}"
        )


def _deduct_stock_or_raise(
    stock: Optional[Stock],
    dessert: Optional[Dessert],
    dessert_id: int,
    requested_qty: int,
) -> None:
    if stock is None or not dessert or stock.quantity < requested_qty:
        available = stock.quantity if dessert and stock is not None else 0
        name = dessert.name if dessert else f"ID {dessert_id}"
        raise InsufficientStockError(name, available, requested_qty)
    stock.quantity -= requested_qty


TERMINAL_ORDER_STATUSES = (
    OrderStatus.CANCELLED,
    OrderStatus.DECLINED,
    OrderStatus.COMPLETED,
)


async def _restore_order_items_stock(
    session: AsyncSession,
    items: Sequence[OrderItem],
) -> None:
    """Return quantities from order items back to stock in sorted dessert_id order."""
    qty_by_dessert: dict[int, int] = {}
    for item in items:
        if item.dessert_id is None:
            continue
        qty_by_dessert[item.dessert_id] = (
            qty_by_dessert.get(item.dessert_id, 0) + item.quantity
        )
    if not qty_by_dessert:
        return

    stock_result = await session.execute(
        select(Stock)
        .where(Stock.dessert_id.in_(sorted(qty_by_dessert)))
        .order_by(Stock.dessert_id.asc())
        .with_for_update()
    )
    for stock in stock_result.scalars().all():
        stock.quantity += qty_by_dessert[stock.dessert_id]


async def create_booking(
    session: AsyncSession,
    user_id: int,
    customer_name: str,
    customer_phone: str,
    pickup_time: str,
    comment: Optional[str],
    items: list[dict],
    pickup_slot: Optional[str] = None,
    auto_approve: bool = False,
    pickup_at: Optional[datetime] = None,
) -> Order:
    """Create a booking with atomic stock reservation.

    Uses ``SELECT … FOR UPDATE`` to lock each stock row before
    decrementing so that concurrent bookings cannot oversell.
    Consumes active temporary checkout reservations if present.
    """
    now = datetime.now(timezone.utc)
    if not await is_stock_visible(session):
        await release_user_reservations(session, user_id)
        first_item = items[0] if items else None
        first_id = first_item["dessert_id"] if first_item else 0
        dessert = await session.get(Dessert, first_id) if first_id else None
        name = dessert.name if dessert else "Витрина обновляется"
        requested_qty = first_item["quantity"] if first_item else 0
        raise InsufficientStockError(name, 0, requested_qty)

    res_result = await session.execute(
        select(StockReservation)
        .where(StockReservation.user_id == user_id)
        .order_by(StockReservation.dessert_id.asc())
        .with_for_update()
    )
    user_reservations = {
        res.dessert_id: res for res in res_result.scalars().all()
    }

    total_price = Decimal("0.00")
    order_items: list[OrderItem] = []

    for item in sorted(items, key=lambda it: it["dessert_id"]):
        dessert_id: int = item["dessert_id"]
        requested_qty: int = item["quantity"]

        result = await session.execute(
            select(Stock)
            .where(Stock.dessert_id == dessert_id)
            .with_for_update()
        )
        stock = result.scalar_one_or_none()
        dessert = await session.get(Dessert, dessert_id)

        existing_res = user_reservations.pop(dessert_id, None)
        if existing_res is not None:
            expires_at = (
                existing_res.expires_at.replace(tzinfo=timezone.utc)
                if existing_res.expires_at.tzinfo is None
                else existing_res.expires_at
            )
            if expires_at > now:
                if stock is None or not dessert:
                    if stock is not None:
                        stock.quantity += existing_res.quantity
                    await session.execute(
                        delete(StockReservation).where(
                            StockReservation.id == existing_res.id,
                        )
                    )
                    name = dessert.name if dessert else f"ID {dessert_id}"
                    raise InsufficientStockError(name, 0, requested_qty)

                diff = requested_qty - existing_res.quantity
                if diff > 0 and stock.quantity < diff:
                    available = existing_res.quantity + stock.quantity
                    raise InsufficientStockError(
                        dessert.name,
                        available,
                        requested_qty,
                    )
                stock.quantity -= diff
                await session.execute(
                    delete(StockReservation).where(
                        StockReservation.id == existing_res.id,
                    )
                )
            else:
                if stock is not None:
                    stock.quantity += existing_res.quantity
                await session.execute(
                    delete(StockReservation).where(
                        StockReservation.id == existing_res.id,
                    )
                )
                _deduct_stock_or_raise(stock, dessert, dessert_id, requested_qty)
        else:
            _deduct_stock_or_raise(stock, dessert, dessert_id, requested_qty)

        assert dessert is not None
        unit_price = dessert.effective_price
        total_price += unit_price * requested_qty

        order_items.append(
            OrderItem(
                dessert_id=dessert_id,
                dessert_name=dessert.name,
                quantity=requested_qty,
                price_per_item=unit_price,
            )
        )

    for leftover_res in user_reservations.values():
        await release_reservation_row(session, leftover_res)

    status = OrderStatus.APPROVED if auto_approve else OrderStatus.PENDING_APPROVAL
    normalized_pickup_at = (
        studio_naive_to_utc(pickup_at) if pickup_at is not None else None
    )
    order = Order(
        user_id=user_id,
        status=status,
        customer_name=customer_name,
        customer_phone=customer_phone,
        pickup_time=pickup_time,
        pickup_slot=pickup_slot,
        pickup_at=normalized_pickup_at,
        comment=comment,
        total_price=total_price,
        items=order_items,
    )
    session.add(order)
    await session.flush()
    await session.refresh(order, attribute_names=["items"])

    return order


async def update_order_status(
    session: AsyncSession,
    order_id: int,
    new_status: OrderStatus,
    pickup_time: Optional[str] = None,
    pickup_at: Optional[datetime] = None,
) -> Optional[Order]:
    """Update order status under row lock and restore stock on CANCELLED/DECLINED."""
    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
        .with_for_update(of=Order)
    )
    order = result.scalar_one_or_none()
    if order is None:
        return None

    if order.status in TERMINAL_ORDER_STATUSES:
        return order

    if new_status in (OrderStatus.CANCELLED, OrderStatus.DECLINED):
        await _restore_order_items_stock(session, order.items)

    order.status = new_status
    if pickup_time is not None:
        order.pickup_time = pickup_time
    if pickup_at is not None:
        order.pickup_at = studio_naive_to_utc(pickup_at)
    await session.flush()
    return order


async def get_user_orders(
    session: AsyncSession,
    user_id: int,
    statuses: Optional[list[OrderStatus]] = None,
) -> Sequence[Order]:
    """Return orders belonging to user_id, optionally filtered by statuses."""
    query = (
        select(Order)
        .options(
            selectinload(Order.items)
            .selectinload(OrderItem.dessert)
            .selectinload(Dessert.category),
        )
        .where(Order.user_id == user_id)
        .order_by(Order.created_at.desc())
    )
    if statuses:
        query = query.where(Order.status.in_(statuses))
    result = await session.execute(query)
    return result.scalars().all()


async def get_order(
    session: AsyncSession,
    order_id: int,
    *,
    user_id: Optional[int] = None,
) -> Optional[Order]:
    """Return an order with items and user loaded, optionally scoped to a user."""
    query = (
        select(Order)
        .options(
            selectinload(Order.items)
            .selectinload(OrderItem.dessert)
            .selectinload(Dessert.category),
            selectinload(Order.user),
        )
        .where(Order.id == order_id)
    )
    if user_id is not None:
        query = query.where(Order.user_id == user_id)
    result = await session.execute(query)
    return result.scalar_one_or_none()


async def get_all_orders(
    session: AsyncSession,
    status: Optional[OrderStatus] = None,
) -> Sequence[Order]:
    """Return all orders, optionally filtered by a single status."""
    query = (
        select(Order)
        .options(
            selectinload(Order.items)
            .selectinload(OrderItem.dessert)
            .selectinload(Dessert.category),
        )
        .order_by(Order.created_at.desc())
    )
    if status:
        query = query.where(Order.status == status)
    result = await session.execute(query)
    return result.scalars().all()


def _parse_cancellation_deadline(order: Order) -> Optional[datetime]:
    """Return the cancellation deadline in studio TZ for an order, or None if unknown."""
    window = timedelta(hours=settings.CANCEL_WINDOW_HOURS)
    if order.pickup_at is not None:
        return to_studio_tz(order.pickup_at) - window

    created_local = (
        to_studio_tz(order.created_at)
        if order.created_at is not None
        else now_studio()
    )
    if order.pickup_slot == "today_morning":
        pickup_start = created_local.replace(hour=9, minute=0, second=0, microsecond=0)
        return pickup_start - window
    if order.pickup_slot == "tomorrow_morning":
        tomorrow = created_local + timedelta(days=1)
        pickup_start = tomorrow.replace(hour=9, minute=0, second=0, microsecond=0)
        return pickup_start - window

    try:
        dt = datetime.strptime(order.pickup_time, "%d.%m.%Y %H:%M")
        dt = dt.replace(tzinfo=STUDIO_TZ)
        return dt - window
    except (ValueError, TypeError):
        return None


def can_cancel_order(order: Order) -> bool:
    """Check whether the customer can cancel this order.

    Cancellation allowed only for PENDING_APPROVAL or APPROVED orders
    and only if more than 2 hours remain before pickup time.
    """
    if order.status not in (OrderStatus.PENDING_APPROVAL, OrderStatus.APPROVED):
        return False

    deadline = _parse_cancellation_deadline(order)
    if deadline is None:
        return False

    return now_studio() < deadline


async def cancel_order_by_customer(
    session: AsyncSession,
    order_id: int,
    user_id: int,
) -> Optional[Order]:
    """Cancel an order atomically under row lock within the 2-hour window."""
    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id, Order.user_id == user_id)
        .with_for_update(of=Order)
    )
    order = result.scalar_one_or_none()
    if order is None:
        return None

    if not can_cancel_order(order):
        return order

    await _restore_order_items_stock(session, order.items)
    order.status = OrderStatus.CANCELLED
    await session.flush()
    return order
