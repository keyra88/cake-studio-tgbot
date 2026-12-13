import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from bot.database.models import (
    Category, Dessert, Order, OrderItem, OrderStatus, Stock, StockReservation,
)
from bot.middlewares.db import DbSessionMiddleware
from bot.services.catalog_service import delete_category, delete_dessert
from bot.services.order_service import (
    InsufficientStockError, cancel_order_by_customer, create_booking, get_order,
    update_order_status,
)
from bot.services.reservation_service import (
    has_active_user_reservations, release_expired_reservations, reserve_cart_items,
)
from tests.conftest import CUSTOMER, OTHER_CUSTOMER, alembic_config
from tests.data import add_customer, add_dessert, stock_quantity

pytestmark = pytest.mark.integration


def cart_item(dessert, qty):
    return {"dessert_id": dessert.id, "quantity": qty, "name": dessert.name}


async def book(session, user_id, items, *, approved=True):
    return await create_booking(
        session, user_id, "Покупатель", "+79990001122", "Завтра", None, items,
        auto_approve=approved,
        pickup_at=datetime.now(timezone.utc) + timedelta(days=1),
    )


async def observe_blocking(session, pid):
    async with asyncio.timeout(5):
        while not await session.scalar(text("SELECT cardinality(pg_blocking_pids(:pid))"),
                                       {"pid": pid}):
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("operation", ["reserve", "book"])
async def test_two_customers_competing_for_the_last_item(db, operation):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        await add_customer(session, OTHER_CUSTOMER)
        dessert = await add_dessert(session, stock=1)
    items = [cart_item(dessert, 1)]

    async def place_order(session, user_id):
        if operation == "reserve":
            reserved, _, _ = await reserve_cart_items(session, user_id, items)
            return reserved
        try:
            await book(session, user_id, items)
        except InsufficientStockError as exc:
            assert (exc.available, exc.requested) == (0, 1)
            await session.rollback()
            return False
        return True

    async with db() as first, db() as second, db() as observer:
        assert await place_order(first, CUSTOMER)
        pid = await second.scalar(text("SELECT pg_backend_pid()"))
        second_attempt = asyncio.create_task(place_order(second, OTHER_CUSTOMER))
        try:
            await observe_blocking(observer, pid)
            await first.commit()
            assert await asyncio.wait_for(second_attempt, 5) is False
            await second.commit()
        finally:
            if not second_attempt.done():
                second_attempt.cancel()
                await asyncio.gather(second_attempt, return_exceptions=True)

    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 0
        model = StockReservation if operation == "reserve" else Order
        assert (await session.scalars(select(model.user_id))).all() == [CUSTOMER]


@pytest.mark.parametrize("new_quantity", [1, 2, 4])
@pytest.mark.parametrize("expired", [False, True])
async def test_booking_reconciles_old_hold_and_uses_current_discount(db, new_quantity, expired):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        dessert = await add_dessert(session)
        assert (await reserve_cart_items(session, CUSTOMER, [cart_item(dessert, 2)]))[0]
        if expired:
            await session.execute(update(StockReservation).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ))
        current = await session.get(Dessert, dessert.id)
        current.discount_price = Decimal("280.00")

    async with db.begin() as session:
        assert await has_active_user_reservations(session, CUSTOMER) is not expired
        order = await book(session, CUSTOMER, [cart_item(dessert, new_quantity)])
        assert order.total_price == Decimal("280.00") * new_quantity
        assert order.items[0].quantity == new_quantity
        assert order.items[0].price_per_item == Decimal("280.00")

    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 5 - new_quantity
        assert not await has_active_user_reservations(session, CUSTOMER)
        assert await session.scalar(select(func.count(StockReservation.id))) == 0


async def test_cancellation_race_returns_stock_once(db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        dessert = await add_dessert(session)
        order = await book(session, CUSTOMER, [cart_item(dessert, 2)])

    async with db() as customer, db() as admin, db() as observer:
        result = await cancel_order_by_customer(customer, order.id, CUSTOMER)
        assert result.status == OrderStatus.CANCELLED
        pid = await admin.scalar(text("SELECT pg_backend_pid()"))
        stale_decline = asyncio.create_task(update_order_status(admin, order.id, OrderStatus.DECLINED))
        try:
            await observe_blocking(observer, pid)
            await customer.commit()
            after = await asyncio.wait_for(stale_decline, 5)
            assert after.status == OrderStatus.CANCELLED
            await admin.commit()
        finally:
            if not stale_decline.done():
                stale_decline.cancel()
                await asyncio.gather(stale_decline, return_exceptions=True)

    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 5
        assert (await session.get(Order, order.id)).status == OrderStatus.CANCELLED


async def test_declining_order_restores_stock_and_retains_history_after_dessert_deletion(db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        dessert = await add_dessert(session)
        order = await book(session, CUSTOMER, [cart_item(dessert, 2)], approved=False)
    async with db.begin() as session:
        declined = await update_order_status(session, order.id, OrderStatus.DECLINED)
        assert declined.status == OrderStatus.DECLINED
        assert await stock_quantity(session, dessert.id) == 5
        assert await delete_dessert(session, dessert.id)
    async with db() as session:
        stored = await get_order(session, order.id)
        assert [(item.dessert_id, item.display_name, item.quantity)
                for item in stored.items] == [(None, dessert.name, 2)]


async def test_db_middleware_does_not_commit_partial_booking_on_error(db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        first = await add_dessert(session, stock=5)
        category = await session.get(Category, first.category_id)
        second = await add_dessert(session, name="Медовик", stock=1, category=category)

    async def booking_handler(_event, data):
        await book(data["session"], CUSTOMER, [cart_item(first, 1), cart_item(second, 2)])

    with pytest.raises(InsufficientStockError, match="Медовик"):
        await DbSessionMiddleware(db)(booking_handler, None, {})

    async with db() as session:
        assert await stock_quantity(session, first.id) == 5
        assert await stock_quantity(session, second.id) == 1
        assert await session.scalar(select(func.count(Order.id))) == 0


@pytest.mark.parametrize("row, constraint", [
    ("price", "dessert_price_positive"),
    ("discount", "dessert_discount_price_valid"),
    ("stock", "stock_quantity_non_negative"),
    ("order_item", "order_item_quantity_positive"),
])
async def test_migrated_postgres_checks_reject_invalid_values(db, row, constraint):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        dessert = await add_dessert(session)
        order = await book(session, CUSTOMER, [cart_item(dessert, 1)])
    statements = {
        "price": update(Dessert).values(price=0, discount_price=None),
        "discount": update(Dessert).values(discount_price=350),
        "stock": update(Stock).values(quantity=-1),
        "order_item": update(OrderItem).where(OrderItem.order_id == order.id).values(quantity=0),
    }
    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin() as session:
            await session.execute(statements[row])


async def test_upgrade_preserves_legacy_rows_and_backfills_category_order(database_factory):
    async with database_factory("0011") as (engine, upgrade):
        async with engine.begin() as conn:
            await conn.execute(text("INSERT INTO categories(name) VALUES ('Zulu'), ('beta'), ('Alpha')"))
            await conn.execute(text("INSERT INTO store_settings(id, stock_visible) VALUES (1, false)"))
            await conn.execute(text(
                "INSERT INTO notifications(notification_type,text,status) "
                "VALUES ('ARRIVALS','<legacy>','SCHEDULED')"
            ))
        await upgrade("head")
        await upgrade("head")

        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == (
                ScriptDirectory.from_config(alembic_config()).get_current_head()
            )
            ranked = (await conn.execute(text(
                "SELECT name, sort_order FROM categories ORDER BY sort_order"
            ))).all()
            assert ranked == [("Alpha", 0), ("beta", 1), ("Zulu", 2)]
            assert (await conn.execute(text(
                "SELECT stock_visible, stock_visible_at, showcase_list_mode FROM store_settings"
            ))).one() == (False, None, False)
            assert (await conn.execute(text(
                "SELECT text, photo_file_id, is_html FROM notifications"
            ))).one() == ("<legacy>", None, False)
            indexes = (await conn.scalars(text(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
            ))).all()
            assert {"ix_orders_completed_created_cover", "ix_order_items_order_agg_cover"} <= set(indexes)


async def test_expiry_worker_skips_locked_reservation_then_releases_it_once(db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        dessert = await add_dessert(session)
        reserved, _, _ = await reserve_cart_items(session, CUSTOMER, [cart_item(dessert, 2)])
        assert reserved
        await session.execute(update(StockReservation).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        ))

    async with db() as lock_holder:
        held = await lock_holder.scalar(select(StockReservation.id).with_for_update())
        assert held is not None
        assert await asyncio.wait_for(release_expired_reservations(db), 5) == 0
    assert await release_expired_reservations(db) == 1
    assert await release_expired_reservations(db) == 0
    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 5


async def test_deleting_nonempty_category_cleans_up_stock_and_preserves_order_items(db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        await add_customer(session, OTHER_CUSTOMER)
        cake = await add_dessert(session)
        category = await session.get(Category, cake.category_id)
        pie = await add_dessert(session, category=category, name="Пирог")
        order = await book(session, CUSTOMER, [cart_item(cake, 1), cart_item(pie, 2)])
        assert (await reserve_cart_items(session, OTHER_CUSTOMER, [cart_item(pie, 1)]))[0]

    async with db.begin() as session:
        assert await delete_category(session, category.id)
        assert not await delete_category(session, category.id)
    async with db() as session:
        assert await session.get(Category, category.id) is None
        assert await session.scalar(select(func.count(Dessert.id))) == 0
        assert await session.scalar(select(func.count(Stock.id))) == 0
        assert await session.scalar(select(func.count(StockReservation.id))) == 0
        saved = await get_order(session, order.id)
        assert {(item.display_name, item.quantity, item.dessert_id) for item in saved.items} == {
            (cake.name, 1, None), (pie.name, 2, None),
        }
