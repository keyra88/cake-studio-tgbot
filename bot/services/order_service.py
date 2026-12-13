"""Concurrency-safe booking creation, order queries, status updates, and cancellation."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import case, delete, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings

from bot.database.models import (
    Category,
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


async def get_completed_revenue_stats(
    session: AsyncSession,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
) -> tuple[int, Decimal]:
    """Return (completed_orders_count, total_revenue) within [start_utc, end_utc)."""
    query = select(
        func.count(Order.id),
        func.coalesce(func.sum(Order.total_price), Decimal("0.00")),
    ).where(Order.status == OrderStatus.COMPLETED)
    if start_utc is not None:
        query = query.where(Order.created_at >= start_utc)
    if end_utc is not None:
        query = query.where(Order.created_at < end_utc)
    count_val, total_val = (await session.execute(query)).one()
    return int(count_val or 0), Decimal(total_val or Decimal("0.00"))


@dataclass(frozen=True)
class ItemRevenueRow:
    name: str
    quantity: int
    orders_count: int
    revenue: Decimal


@dataclass(frozen=True)
class CategoryRevenueGroup:
    category_id: int
    category_name: str
    quantity: int
    revenue: Decimal
    items: tuple[ItemRevenueRow, ...]


@dataclass(frozen=True)
class DetailedRevenueReport:
    orders_count: int
    total_revenue: Decimal
    categories: tuple[CategoryRevenueGroup, ...]


async def get_completed_revenue_breakdown(
    session: AsyncSession,
    start_utc: Optional[datetime] = None,
    end_utc: Optional[datetime] = None,
) -> DetailedRevenueReport:
    """Aggregate completed-order revenue by category and dessert in a single SQL query.

    Pre-aggregates ``order_items`` by ``(dessert_id, fallback_name)`` before joining
    dimension tables (``desserts``, ``categories``) and computing category/grand totals
    via window functions.
    """
    filtered_orders_q = select(Order.id).where(
        Order.status == OrderStatus.COMPLETED,
    )
    if start_utc is not None:
        filtered_orders_q = filtered_orders_q.where(Order.created_at >= start_utc)
    if end_utc is not None:
        filtered_orders_q = filtered_orders_q.where(Order.created_at < end_utc)
    filtered_orders = filtered_orders_q.cte("filtered_orders")

    fallback_name = case(
        (OrderItem.dessert_id.is_(None), OrderItem.dessert_name),
        else_=None,
    )
    raw_agg = (
        select(
            OrderItem.dessert_id.label("dessert_id"),
            fallback_name.label("fallback_name"),
            func.sum(OrderItem.quantity).label("qty"),
            func.sum(OrderItem.quantity * OrderItem.price_per_item).label("revenue"),
            func.count(func.distinct(OrderItem.order_id)).label("orders_count"),
        )
        .select_from(filtered_orders)
        .join(OrderItem, OrderItem.order_id == filtered_orders.c.id)
        .group_by(OrderItem.dessert_id, fallback_name)
        .cte("raw_agg")
    )

    cat_id_expr = func.coalesce(Category.id, literal(0))
    cat_name_expr = func.coalesce(Category.name, literal("Удалённые категории"))
    cat_sort_expr = func.coalesce(Category.sort_order, literal(2_147_483_647))
    item_name_expr = func.coalesce(
        Dessert.name,
        raw_agg.c.fallback_name,
        literal("Удалённый десерт"),
    )

    grouped_items = (
        select(
            cat_id_expr.label("category_id"),
            cat_name_expr.label("category_name"),
            cat_sort_expr.label("category_sort"),
            item_name_expr.label("item_name"),
            func.sum(raw_agg.c.qty).label("item_qty"),
            func.sum(raw_agg.c.revenue).label("item_revenue"),
            func.sum(raw_agg.c.orders_count).label("item_orders"),
        )
        .select_from(raw_agg)
        .outerjoin(Dessert, Dessert.id == raw_agg.c.dessert_id)
        .outerjoin(Category, Category.id == Dessert.category_id)
        .group_by(cat_id_expr, cat_name_expr, cat_sort_expr, item_name_expr)
        .cte("grouped_items")
    )

    category_revenue_expr = func.sum(grouped_items.c.item_revenue).over(
        partition_by=grouped_items.c.category_id,
    )
    category_qty_expr = func.sum(grouped_items.c.item_qty).over(
        partition_by=grouped_items.c.category_id,
    )
    grand_total_expr = func.sum(grouped_items.c.item_revenue).over()
    orders_count_subq = (
        select(func.count()).select_from(filtered_orders).scalar_subquery()
    )

    final_query = (
        select(
            grouped_items.c.category_id,
            grouped_items.c.category_name,
            grouped_items.c.item_name,
            grouped_items.c.item_qty,
            grouped_items.c.item_revenue,
            grouped_items.c.item_orders,
            category_qty_expr.label("category_qty"),
            category_revenue_expr.label("category_revenue"),
            grand_total_expr.label("grand_total"),
            orders_count_subq.label("total_orders"),
        )
        .order_by(
            category_revenue_expr.desc(),
            grouped_items.c.category_sort.asc(),
            grouped_items.c.category_name.asc(),
            grouped_items.c.item_revenue.desc(),
            grouped_items.c.item_name.asc(),
        )
    )

    rows = (await session.execute(final_query)).all()
    if not rows:
        orders_cnt, total_rev = await get_completed_revenue_stats(
            session, start_utc=start_utc, end_utc=end_utc,
        )
        return DetailedRevenueReport(
            orders_count=orders_cnt,
            total_revenue=total_rev,
            categories=(),
        )

    total_orders = int(rows[0].total_orders or 0)
    grand_total = Decimal(rows[0].grand_total or Decimal("0.00"))

    grouped: dict[int, tuple[str, int, Decimal, list[ItemRevenueRow]]] = {}
    for row in rows:
        cid = int(row.category_id)
        if cid not in grouped:
            grouped[cid] = (
                row.category_name,
                int(row.category_qty or 0),
                Decimal(row.category_revenue or Decimal("0.00")),
                [],
            )
        grouped[cid][3].append(
            ItemRevenueRow(
                name=row.item_name,
                quantity=int(row.item_qty or 0),
                orders_count=int(row.item_orders or 0),
                revenue=Decimal(row.item_revenue or Decimal("0.00")),
            )
        )

    categories = tuple(
        CategoryRevenueGroup(
            category_id=cid,
            category_name=cname,
            quantity=cqty,
            revenue=crev,
            items=tuple(citems),
        )
        for cid, (cname, cqty, crev, citems) in grouped.items()
    )
    return DetailedRevenueReport(
        orders_count=total_orders,
        total_revenue=grand_total,
        categories=categories,
    )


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
