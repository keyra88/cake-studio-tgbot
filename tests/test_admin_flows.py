from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from aiogram.methods import AnswerCallbackQuery
from sqlalchemy import select, update

from bot.database.models import (
    Category, Dessert, Order, OrderItem, OrderStatus, PickupSlot, StoreSettings, User, UserRole,
)
from bot.keyboards.admin.callbacks import (
    AdminCatCB, AdminDessertCB, AdminMenuCB, AdminOrderCB, AdminRevenueCB, AdminSlotCB,
    AdminStockCB, ManageAdminCB,
)
from bot.keyboards.cart_kb import CartCB, QtyPickCB
from bot.keyboards.customer_kb import CategoryCB, DessertCB
from bot.services.cart_service import CartService
from bot.services.catalog_service import process_due_stock_visibility
from bot.utils.time import now_studio
from tests.conftest import ADMIN, CUSTOMER, SUPER_ADMIN
from tests.data import add_customer, add_dessert, stock_quantity
from tests.telegram import buttons, photo_payload, responses

pytestmark = pytest.mark.integration


async def test_super_admin_can_grant_and_revoke_admin_access(telegram, db):
    await telegram.message(CUSTOMER, "/start")
    manage = AdminMenuCB(action="manage_admins")
    panel = await telegram.message(ADMIN, "🔧 Админ-панель")
    assert manage.pack() not in buttons(panel)
    assert not await telegram.tap(ADMIN, manage)
    assert not await telegram.tap(CUSTOMER, AdminMenuCB(action="stock"))
    assert not await telegram.tap(CUSTOMER, AdminMenuCB(action="notifications"))
    assert not await telegram.message(CUSTOMER, "🔧 Админ-панель")
    super_panel = await telegram.message(SUPER_ADMIN, "🔧 Админ-панель")
    admins = await telegram.tap(SUPER_ADMIN, manage, rendered=super_panel)
    await telegram.tap(SUPER_ADMIN, ManageAdminCB(action="add"), rendered=admins)
    assert "числовой ID" in responses(await telegram.message(SUPER_ADMIN, "invalid"))
    assert "не найден" in responses(await telegram.message(SUPER_ADMIN, "999"))
    assert "назначен администратором" in responses(
        await telegram.message(SUPER_ADMIN, str(CUSTOMER)),
    )
    assert "Админ-панель" in responses(await telegram.message(CUSTOMER, "🔧 Админ-панель"))
    assert not await telegram.tap(CUSTOMER, manage)
    async with db() as session:
        assert (await session.get(User, CUSTOMER)).role == UserRole.ADMIN
    admins = await telegram.tap(SUPER_ADMIN, manage)
    assert not await telegram.tap(ADMIN, ManageAdminCB(action="remove", id=CUSTOMER))
    await telegram.tap(SUPER_ADMIN, ManageAdminCB(action="remove", id=CUSTOMER), rendered=admins)
    assert not await telegram.tap(CUSTOMER, AdminMenuCB(action="stock"))
    async with db() as session:
        assert (await session.get(User, CUSTOMER)).role == UserRole.CUSTOMER


async def test_catalog_category_and_dessert_lifecycle(telegram, db):
    empty = await telegram.tap(ADMIN, AdminMenuCB(action="add_dessert"))
    assert any(call.show_alert and "Сначала создайте" in call.text
               for call in empty if isinstance(call, AnswerCallbackQuery))
    await telegram.tap(ADMIN, AdminMenuCB(action="add_category"))
    assert "непустое" in responses(await telegram.message(ADMIN, "   "))
    assert "создана" in responses(await telegram.message(ADMIN, "Торты"))
    assert "уже существует" in responses(await telegram.message(ADMIN, "Торты"))
    await telegram.message(ADMIN, "Пирожные")
    async with db() as session:
        cid = await session.scalar(select(Category.id).where(Category.name == "Торты"))

    catalog = await telegram.tap(ADMIN, AdminMenuCB(action="catalog"))
    category = await telegram.tap(ADMIN, AdminCatCB(action="view", id=cid), rendered=catalog)
    await telegram.tap(ADMIN, AdminCatCB(action="edit_name", id=cid), rendered=category)
    assert "уже существует" in responses(await telegram.message(ADMIN, "Пирожные"))
    await telegram.message(ADMIN, "Торты & пироги")
    category = await telegram.tap(ADMIN, AdminCatCB(action="view", id=cid))
    assert "Торты &amp; пироги" in responses(category)
    await telegram.tap(ADMIN, AdminCatCB(action="add_dessert_here", id=cid), rendered=category)
    desc = await telegram.message(ADMIN, "Ягодный торт")
    await telegram.tap(ADMIN, "admin_dessert_skip_desc", rendered=desc)
    assert "корректную цену" in responses(await telegram.message(ADMIN, "-1"))
    await telegram.message(ADMIN, "350,50")
    review = await telegram.message(ADMIN, photo=photo_payload("cake-new"))
    assert "Ягодный торт" in responses(review)
    created = await telegram.tap(ADMIN, "admin_dessert_confirm_create", rendered=review)
    assert "создан!" in responses(created)

    await telegram.tap(ADMIN, AdminCatCB(action="add_another_dessert", id=cid), rendered=created)
    await telegram.message(ADMIN, "Не сохранится")
    await telegram.message(ADMIN, "❌ Отмена")
    async with db() as session:
        cake = (await session.scalars(select(Dessert))).one()
        assert (cake.category_id, cake.description, cake.price, cake.photo_file_id) == (
            cid, None, Decimal("350.50"), "cake-new",
        )
        assert await stock_quantity(session, cake.id) == 0

    view_cb = AdminDessertCB(action="view", id=cake.id, cat_id=cid)
    for action, value in [
        ("edit_name", {"text": "Ягодный <торт>"}),
        ("edit_desc", {"text": "С лесными ягодами"}),
        ("edit_price", {"text": "400"}),
        ("edit_photo", {"photo": photo_payload("cake-updated")}),
    ]:
        card = await telegram.tap(ADMIN, view_cb)
        await telegram.tap(
            ADMIN, AdminDessertCB(action=action, id=cake.id, cat_id=cid), rendered=card,
        )
        assert "обновлено" in responses(await telegram.message(ADMIN, **value))
    card = await telegram.tap(ADMIN, view_cb)
    discount = AdminDessertCB(action="edit_discount", id=cake.id, cat_id=cid)
    await telegram.tap(ADMIN, discount, rendered=card)
    assert "процент" in responses(await telegram.message(ADMIN, "100%"))
    assert "320" in responses(await telegram.message(ADMIN, "20%"))
    async with db() as session:
        updated = await session.get(Dessert, cake.id)
        assert (updated.effective_price, updated.name, updated.description, updated.photo_file_id) == (
            Decimal("320.00"), "Ягодный <торт>", "С лесными ягодами", "cake-updated",
        )

    discount_card = await telegram.tap(ADMIN, discount)
    await telegram.tap(
        ADMIN, AdminDessertCB(action="clear_discount", id=cake.id, cat_id=cid),
        rendered=discount_card,
    )
    async with db() as session:
        assert (await session.get(Dessert, cake.id)).discount_price is None
    dessert_card = await telegram.tap(ADMIN, view_cb)
    delete_dessert = await telegram.tap(
        ADMIN, AdminDessertCB(action="confirm_delete", id=cake.id, cat_id=cid),
        rendered=dessert_card,
    )
    await telegram.tap(
        ADMIN, AdminDessertCB(action="delete", id=cake.id, cat_id=cid),
        rendered=delete_dessert,
    )
    category = await telegram.tap(ADMIN, AdminCatCB(action="view", id=cid))
    delete_category = await telegram.tap(
        ADMIN, AdminCatCB(action="confirm_delete", id=cid), rendered=category,
    )
    await telegram.tap(ADMIN, AdminCatCB(action="delete", id=cid), rendered=delete_category)
    async with db() as session:
        assert await session.get(Dessert, cake.id) is None
        assert await session.get(Category, cid) is None


async def test_stock_admin_controls_showcase_mode_order_quantity_and_visibility(
    telegram, db, redis_client,
):
    async with db.begin() as session:
        first = Category(name="Альфа", sort_order=0)
        second = Category(name="Бета", sort_order=1)
        session.add_all((first, second))
        await session.flush()
        cakes = [await add_dessert(session, name=f"Торт {i}", category=first) for i in range(5)]
        other = await add_dessert(session, category=second, name="Медовик")
    menu = await telegram.tap(ADMIN, AdminMenuCB(action="stock"))
    reorder = await telegram.tap(ADMIN, AdminStockCB(action="reorder_cats"), rendered=menu)
    await telegram.tap(ADMIN, AdminStockCB(action="move_up", id=second.id), rendered=reorder)
    async with db() as session:
        assert (await session.scalars(select(Category.name).order_by(Category.sort_order))).all() == [
            "Бета", "Альфа",
        ]
    categories = await telegram.message(CUSTOMER, "🍰 Витрина дня")
    desserts = await telegram.tap(CUSTOMER, CategoryCB(action="view", id=first.id), rendered=categories)
    assert "Торт 0" in responses(desserts)

    await telegram.tap(ADMIN, AdminStockCB(action="toggle_showcase_mode"), rendered=menu)
    flat = await telegram.message(CUSTOMER, "🍰 Витрина дня")
    assert "Медовик" in responses(flat)
    next_page = await telegram.tap(
        CUSTOMER, DessertCB(action="list_page", page=1), rendered=flat,
    )
    assert "Торт 4" in responses(next_page)
    assert "Медовик" not in responses(next_page)

    stock = await telegram.tap(
        ADMIN, AdminStockCB(action="cat", id=second.id, cat_id=second.id), rendered=menu,
    )
    edit = AdminStockCB(action="edit", id=other.id, cat_id=second.id)
    picker = await telegram.tap(ADMIN, edit, rendered=stock)
    assert "целое число" in responses(await telegram.message(ADMIN, "-5"))
    page2 = await telegram.tap(ADMIN, QtyPickCB(action="page", mode="stock", page=1), rendered=picker)
    await telegram.tap(ADMIN, QtyPickCB(mode="stock", qty=11, page=1), rendered=page2)
    async with db() as session:
        assert await stock_quantity(session, other.id) == 11

    await telegram.tap(ADMIN, AdminStockCB(action="toggle_visibility"))
    hidden = await telegram.message(CUSTOMER, "🍰 Витрина дня")
    assert "нет доступных десертов" in responses(hidden)
    await CartService(redis_client).add_item(CUSTOMER, other.id, 1, other.name, "300.00")
    hidden_checkout = await telegram.tap(CUSTOMER, CartCB(action="checkout"))
    assert any(call.show_alert and "обновляется" in call.text
               for call in hidden_checkout if isinstance(call, AnswerCallbackQuery))
    await telegram.tap(ADMIN, AdminStockCB(action="schedule_visible"))
    assert "Неверный формат" in responses(await telegram.message(ADMIN, "tomorrow"))
    assert "время уже прошло" in responses(await telegram.message(ADMIN, "01.01.2000 09:00"))
    future = (now_studio() + timedelta(days=1)).strftime("%d.%m.%Y %H:%M")
    assert "автоматически откроется" in responses(await telegram.message(ADMIN, future))
    assert await process_due_stock_visibility(db) is False
    await telegram.tap(ADMIN, AdminStockCB(action="cancel_schedule_visible"))
    async with db() as session:
        assert (await session.get(StoreSettings, 1)).stock_visible_at is None

    await telegram.tap(ADMIN, AdminStockCB(action="schedule_visible"))
    await telegram.message(ADMIN, future)
    async with db.begin() as session:
        await session.execute(update(StoreSettings).values(
            stock_visible_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        ))
    assert await process_due_stock_visibility(db) is True
    assert await process_due_stock_visibility(db) is False
    assert "Медовик" in responses(await telegram.message(CUSTOMER, "🍰 Витрина дня"))

    reset = await telegram.tap(ADMIN, AdminStockCB(action="reset_all"))
    assert "обнулено" in responses(reset)
    async with db() as session:
        for cake in [*cakes, other]:
            assert await stock_quantity(session, cake.id) == 0


async def test_admin_can_create_edit_disable_and_delete_pickup_slot(telegram, db):
    menu = await telegram.tap(ADMIN, AdminMenuCB(action="pickup_slots"))
    day = await telegram.tap(ADMIN, AdminSlotCB(action="add"), rendered=menu)
    await telegram.tap(ADMIN, AdminSlotCB(action="set_day", day_offset=1), rendered=day)
    invalid = await telegram.message(ADMIN, "12:00–09:00")
    assert "формат" in responses(invalid)
    created = await telegram.message(ADMIN, "9:00–13:30")
    assert "09:00" in responses(created)
    async with db() as session:
        slot = (await session.scalars(select(PickupSlot))).one()
        assert (slot.day_offset, slot.start_time, slot.end_time) == (1, "09:00", "13:30")

    view = AdminSlotCB(action="view", id=slot.id)
    card = await telegram.tap(ADMIN, view)
    days = await telegram.tap(ADMIN, AdminSlotCB(action="edit_day", id=slot.id), rendered=card)
    card = await telegram.tap(
        ADMIN, AdminSlotCB(action="set_day", id=slot.id, day_offset=2), rendered=days,
    )
    await telegram.tap(ADMIN, AdminSlotCB(action="edit_time", id=slot.id), rendered=card)
    assert "15:45" in responses(await telegram.message(ADMIN, "15:45"))
    card = await telegram.tap(ADMIN, view)
    await telegram.tap(ADMIN, AdminSlotCB(action="toggle", id=slot.id), rendered=card)
    async with db() as session:
        changed = await session.get(PickupSlot, slot.id)
        assert (changed.day_offset, changed.start_time, changed.end_time, changed.is_active) == (
            2, "15:45", None, False,
        )

    card = await telegram.tap(ADMIN, view)
    confirm = await telegram.tap(ADMIN, AdminSlotCB(action="confirm_delete", id=slot.id), rendered=card)
    await telegram.tap(ADMIN, AdminSlotCB(action="delete", id=slot.id), rendered=confirm)
    async with db() as session:
        assert await session.get(PickupSlot, slot.id) is None


async def test_admin_revenue_respects_status_and_local_date_boundaries(telegram, db):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        cake = await add_dessert(session)
        # 21:00 UTC is midnight in the studio, so the end of May 5 is exclusive.
        for day, hour, status, amount in [
            (4, 20, OrderStatus.COMPLETED, "800.00"),
            (4, 21, OrderStatus.COMPLETED, "300.00"),
            (5, 20, OrderStatus.COMPLETED, "600.00"),
            (5, 21, OrderStatus.COMPLETED, "900.00"),
            (5, 12, OrderStatus.APPROVED, "700.00"),
            (5, 12, OrderStatus.CANCELLED, "750.00"),
        ]:
            session.add(Order(
                user_id=CUSTOMER, status=status, customer_name="Покупатель",
                customer_phone="+79990001122", pickup_time="Завтра", total_price=Decimal(amount),
                created_at=datetime(2030, 5, day, hour, tzinfo=timezone.utc),
                items=[OrderItem(dessert_id=cake.id, dessert_name=cake.name,
                                 quantity=1, price_per_item=Decimal(amount))],
            ))
    pending = await telegram.tap(ADMIN, AdminOrderCB(action="by_status", status="PENDING_APPROVAL"))
    assert any(call.show_alert and "Заказов с таким статусом нет" in call.text
               for call in pending if isinstance(call, AnswerCallbackQuery))
    approved = await telegram.tap(ADMIN, AdminOrderCB(action="by_status", status="APPROVED"))
    order_buttons = [cb for cb in buttons(approved) if cb.startswith("aor:view:")]
    assert len(order_buttons) == 1

    report_menu = await telegram.tap(ADMIN, AdminMenuCB(action="revenue"))
    all_time = await telegram.tap(
        ADMIN, AdminRevenueCB(action="preset", period="all"), rendered=report_menu,
    )
    assert "Завершённых заказов: <b>4</b>" in responses(all_time)
    await telegram.tap(ADMIN, AdminRevenueCB(action="custom"), rendered=report_menu)
    assert "раньше даты начала" in responses(
        await telegram.message(ADMIN, "06.05.2030 - 05.05.2030"),
    )
    assert "Неверная дата" in responses(await telegram.message(ADMIN, "31.02.2030"))
    summary = await telegram.message(ADMIN, "05.05.2030")
    assert "Завершённых заказов: <b>2</b>" in responses(summary)
    assert "Выручка: <b>900₽</b>" in responses(summary)
    assert "Средний чек: <b>450₽</b>" in responses(summary)
    details = await telegram.tap(
        ADMIN, AdminRevenueCB(action="detail", period="20300505-20300505"), rendered=summary,
    )
    rendered = responses(details)
    assert "Торт &lt;Лети&gt;" in rendered and "Десерты" in rendered
    assert "900₽" in rendered and "100.0%" in rendered


async def test_revenue_detail_paginates_a_large_category_without_losing_items(telegram, db):
    names = [f"Десерт {index:02} " + "x" * 115 for index in range(35)]
    async with db.begin() as session:
        await add_customer(session, CUSTOMER)
        session.add(Order(
            user_id=CUSTOMER, status=OrderStatus.COMPLETED, customer_name="Покупатель",
            customer_phone="+79990001122", pickup_time="Завтра", total_price=Decimal("35"),
            items=[OrderItem(dessert_name=name, quantity=1, price_per_item=Decimal("1"))
                   for name in names],
        ))
    summary = await telegram.tap(ADMIN, AdminRevenueCB(action="preset", period="all"))
    first = await telegram.tap(
        ADMIN, AdminRevenueCB(action="detail", period="all"), rendered=summary,
    )
    second = await telegram.tap(
        ADMIN, AdminRevenueCB(action="detail", period="all", page=1), rendered=first,
    )
    pages = [responses(first, ADMIN), responses(second, ADMIN)]
    assert "Страница 1 из 2" in pages[0] and "Страница 2 из 2" in pages[1]
    assert all(len(page) <= 4096 for page in pages)
    assert all(sum(page.count(name) for page in pages) == 1 for name in names)
