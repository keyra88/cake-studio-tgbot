from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from aiogram.methods import AnswerCallbackQuery, SendPhoto
from sqlalchemy import func, select, update

from bot.config import settings
from bot.database.models import (
    Category, Dessert, NotificationType, Order, OrderStatus, PickupSlot, StockReservation, User,
)
from bot.keyboards.admin.callbacks import AdminMenuCB, AdminOrderCB, AdminStockCB
from bot.keyboards.cart_kb import CartCB, QtyPickCB
from bot.keyboards.customer_kb import BookingCB, DessertCB, MyOrderCB
from bot.keyboards.notification_kb import NotifySubCB
from bot.keyboards.profile_kb import ProfileCB
from bot.services.cart_service import CartService
from bot.services.notification_service import get_user_subscriptions
from bot.services.order_service import get_order
from bot.services.reservation_service import release_expired_reservations
from bot.states.customer_states import BookingStates, EditCartQuantityStates
from bot.states.profile_states import EditProfileStates
from tests.conftest import ADMIN, CUSTOMER, OTHER_CUSTOMER, SUPER_ADMIN
from tests.data import add_customer, add_dessert, stock_quantity
from tests.telegram import buttons, responses

pytestmark = pytest.mark.integration
CHECKOUT = CartCB(action="checkout")
CONFIRM = BookingCB(action="confirm")


async def test_first_purchase_through_showcase_cart_and_checkout(telegram, db, redis_client):
    async with db.begin() as session:
        dessert = await add_dessert(session, photo="cake-photo")
        slot = PickupSlot(day_offset=1, start_time="12:00", end_time="13:00")
        session.add(slot)
    did = dessert.id

    welcome = await telegram.message(CUSTOMER, "/start")
    assert "Добро пожаловать" in responses(welcome)
    assert "Админ-панель" not in str(welcome[0].reply_markup)
    assert responses(await telegram.message(CUSTOMER, "/help"))
    assert settings.STUDIO_ADDRESS in responses(await telegram.message(CUSTOMER, "ℹ️ О нас"))

    showcase = await telegram.message(CUSTOMER, "🍰 Витрина дня")
    card = await telegram.tap(
        CUSTOMER, DessertCB(action="view", id=did, cat_id=0), rendered=showcase,
    )
    photo = next(call for call in card if isinstance(call, SendPhoto))
    assert photo.photo == "cake-photo"
    assert "Торт &lt;Лети&gt;" in photo.caption
    assert "300" in photo.caption and "350" in photo.caption

    picker = await telegram.tap(
        CUSTOMER, DessertCB(action="add_to_cart", id=did, cat_id=0), rendered=card,
    )
    assert "Введите число" in responses(await telegram.message(CUSTOMER, "6"))
    assert await telegram.state(CUSTOMER).get_state() == BookingStates.enter_quantity.state
    added = await telegram.tap(CUSTOMER, QtyPickCB(qty=2), rendered=picker)
    cart = await telegram.tap(CUSTOMER, CartCB(action="view"), rendered=added)
    assert "600" in responses(cart)
    assert "Десерты" in responses(cart)
    assert await CartService(redis_client).get_cart(OTHER_CUSTOMER) == []

    await telegram.tap(CUSTOMER, CHECKOUT, rendered=cart)
    assert await telegram.state(CUSTOMER).get_state() == BookingStates.enter_phone.state
    invalid = await telegram.message(CUSTOMER, "123abc")
    assert "корректный номер" in responses(invalid)
    slots = await telegram.message(CUSTOMER, "+7 (999) 123-45-67")
    async with db() as session:
        assert await stock_quantity(session, did) == 3
        assert await session.scalar(select(func.count(StockReservation.id))) == 1

    stale_slot = await telegram.tap(CUSTOMER, BookingCB(action="time_slot", value="999"))
    assert any(call.show_alert and "Слот недоступен" in call.text
               for call in stale_slot if isinstance(call, AnswerCallbackQuery))
    comment = await telegram.tap(
        CUSTOMER, BookingCB(action="time_slot", value=str(slot.id)), rendered=slots,
    )
    review = await telegram.tap(CUSTOMER, BookingCB(action="skip_comment"), rendered=comment)
    finished = await telegram.tap(CUSTOMER, CONFIRM, rendered=review)
    assert "Заказ оформлен" in responses(finished, CUSTOMER)
    assert "подтверждён" in responses(finished, CUSTOMER)
    for admin in (ADMIN, SUPER_ADMIN):
        assert "Новый заказ" in responses(finished, admin)
        assert "+79991234567" in responses(finished, admin)
    assert await telegram.state(CUSTOMER).get_state() is None
    assert await CartService(redis_client).get_cart(CUSTOMER) == []
    assert not await telegram.tap(CUSTOMER, CONFIRM)

    async with db() as session:
        oid = await session.scalar(select(Order.id))
        order = await get_order(session, oid)
        assert order.status == OrderStatus.APPROVED
        assert order.pickup_slot == f"slot:{slot.id}"
        assert order.pickup_at is not None
        assert order.total_price == Decimal("600.00")
        assert [(item.dessert_id, item.quantity, item.price_per_item)
                for item in order.items] == [(did, 2, Decimal("300.00"))]
        assert await stock_quantity(session, did) == 3
        assert await session.scalar(select(func.count(StockReservation.id))) == 0
        assert (await session.get(User, CUSTOMER)).phone_number == "+79991234567"

    tabs = await telegram.message(CUSTOMER, "🧁 Мои заказы")
    current = await telegram.tap(CUSTOMER, MyOrderCB(action="current"), rendered=tabs)
    view = MyOrderCB(action="view", id=oid)
    detail = await telegram.tap(CUSTOMER, view, rendered=current)
    assert "Торт &lt;Лети&gt;" in responses(detail)
    unauthorised = await telegram.tap(OTHER_CUSTOMER, view)
    assert any(call.show_alert and "Заказ не найден" in call.text
               for call in unauthorised if isinstance(call, AnswerCallbackQuery))
    cancel = MyOrderCB(action="cancel", id=oid)
    assert "отменён" in responses(await telegram.tap(CUSTOMER, cancel, rendered=detail))
    await telegram.tap(CUSTOMER, cancel)
    archive = await telegram.tap(CUSTOMER, MyOrderCB(action="archive"), rendered=tabs)
    assert view.pack() in buttons(archive)
    async with db() as session:
        assert (await session.get(Order, oid)).status == OrderStatus.CANCELLED
        assert await stock_quantity(session, did) == 5


async def test_custom_pickup_can_be_approved_and_completed_by_admin(telegram, db, redis_client):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER, phone="+79991234567")
        dessert = await add_dessert(session)
    await CartService(redis_client).add_item(CUSTOMER, dessert.id, 1, dessert.name, "300.00")
    slots = await telegram.tap(CUSTOMER, CHECKOUT)
    await telegram.tap(
        CUSTOMER, BookingCB(action="time_slot", value="custom"), rendered=slots,
    )
    await telegram.message(CUSTOMER, "   ")
    assert await telegram.state(CUSTOMER).get_state() == BookingStates.select_pickup_time.state
    await telegram.message(CUSTOMER, "Завтра   в  16:00")
    assert "слишком длинный" in responses(await telegram.message(CUSTOMER, "x" * 501))
    review = await telegram.message(CUSTOMER, "Позвоните <заранее>")
    assert "Позвоните &lt;заранее&gt;" in responses(review)
    comment = await telegram.tap(CUSTOMER, BookingCB(action="back_to_comment"), rendered=review)
    assert BookingCB(action="skip_comment").pack() in buttons(comment)
    review = await telegram.message(CUSTOMER, "Позвоните <заранее>")
    new_order = await telegram.tap(CUSTOMER, CONFIRM, rendered=review)
    assert "ожидает подтверждения" in responses(new_order, CUSTOMER)
    async with db() as session:
        order = (await session.scalars(select(Order))).one()
        assert order.status == OrderStatus.PENDING_APPROVAL
        assert order.pickup_time == "Завтра в 16:00"
        assert order.pickup_at is None
        assert order.comment == "Позвоните <заранее>"

    await telegram.tap(ADMIN, AdminMenuCB(action="orders"))
    await telegram.tap(ADMIN, AdminOrderCB(action="search"))
    assert "числовой ID" in responses(await telegram.message(ADMIN, "abc"))
    found = await telegram.message(ADMIN, f"#{order.id}")
    await telegram.tap(
        ADMIN, AdminOrderCB(action="approve_custom", id=order.id), rendered=found,
    )
    assert "Неверный формат" in responses(await telegram.message(ADMIN, "31.02.2035 17:00"))
    approved = await telegram.message(ADMIN, "25.09.2035 15:30")
    assert settings.STUDIO_ADDRESS in responses(approved, CUSTOMER)
    assert settings.STUDIO_MAP_URL in responses(approved, CUSTOMER)
    async with db() as session:
        stored = await session.get(Order, order.id)
        assert stored.status == OrderStatus.APPROVED
        assert stored.pickup_at == datetime(2035, 9, 25, 12, 30, tzinfo=timezone.utc)

    view = await telegram.tap(ADMIN, AdminOrderCB(action="view", id=order.id))
    complete = AdminOrderCB(action="set_status", id=order.id, status="COMPLETED")
    await telegram.tap(ADMIN, complete, rendered=view)
    declined = AdminOrderCB(action="set_status", id=order.id, status="DECLINED")
    stale = await telegram.tap(ADMIN, declined)
    assert any(call.show_alert for call in stale if isinstance(call, AnswerCallbackQuery))
    async with db() as session:
        assert (await session.get(Order, order.id)).status == OrderStatus.COMPLETED
        assert await stock_quantity(session, dessert.id) == 4


async def test_cart_refreshes_prices_and_supports_quantity_removal_and_clear(
    telegram, db, redis_client,
):
    async with db.begin() as session:
        dessert = await add_dessert(session)
    did = dessert.id
    item = DessertCB(action="add_to_cart", id=did)
    await telegram.tap(CUSTOMER, item)
    assert "текстовое" in responses(await telegram.message(
        CUSTOMER, sticker={"file_id": "sticker", "file_unique_id": "s", "type": "regular",
                           "width": 10, "height": 10, "is_animated": False, "is_video": False},
    ))
    await telegram.message(CUSTOMER, "2")
    await telegram.tap(CUSTOMER, item)
    await telegram.tap(CUSTOMER, QtyPickCB(qty=1))
    cart_service = CartService(redis_client)
    assert (await cart_service.get_cart(CUSTOMER))[0]["quantity"] == 3
    async with db.begin() as session:
        await session.execute(update(Dessert).where(Dessert.id == did).values(
            name="Новое название", price=Decimal("400.00"), discount_price=None,
        ))
    cart = await telegram.message(CUSTOMER, "🛒 Корзина")
    assert "Новое название" in responses(cart)
    assert await cart_service.get_total(CUSTOMER) == Decimal("1200.00")
    edit = CartCB(action="edit_qty", dessert_id=did)
    await telegram.tap(CUSTOMER, edit, rendered=cart)
    await telegram.message(CUSTOMER, "9")
    assert await telegram.state(CUSTOMER).get_state() == EditCartQuantityStates.enter_quantity.state
    await telegram.tap(CUSTOMER, QtyPickCB(mode="edit", qty=4))
    assert (await cart_service.get_cart(CUSTOMER))[0]["quantity"] == 4
    await telegram.tap(CUSTOMER, edit)
    await telegram.message(CUSTOMER, "0")
    assert await cart_service.get_cart(CUSTOMER) == []
    await telegram.tap(CUSTOMER, item)
    await telegram.message(CUSTOMER, "1")
    await telegram.tap(CUSTOMER, CartCB(action="remove", dessert_id=did))
    assert await cart_service.get_cart(CUSTOMER) == []
    await telegram.tap(CUSTOMER, item)
    await telegram.message(CUSTOMER, "1")
    await telegram.tap(CUSTOMER, CartCB(action="clear"))
    assert await cart_service.get_cart(CUSTOMER) == []
    empty = await telegram.tap(CUSTOMER, CHECKOUT)
    assert any(call.text == "Корзина пуста" for call in empty if isinstance(call, AnswerCallbackQuery))


@pytest.mark.parametrize("exit_action", ["cancel", "menu", "back_to_cart", "expired", "hidden"])
async def test_checkout_exit_releases_stock_and_keeps_cart(
    telegram, db, redis_client, exit_action,
):
    async with db.begin() as session:
        await add_customer(session, CUSTOMER, phone="+79991234567")
        dessert = await add_dessert(session)
    cart = CartService(redis_client)
    await cart.add_item(CUSTOMER, dessert.id, 2, dessert.name, "300.00")
    await telegram.tap(CUSTOMER, CHECKOUT)
    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 3

    if exit_action == "cancel":
        assert "отменено" in responses(await telegram.tap(CUSTOMER, BookingCB(action="cancel")))
    elif exit_action == "menu":
        assert "Главное меню" in responses(await telegram.tap(CUSTOMER, "go_main_menu"))
    elif exit_action == "back_to_cart":
        await telegram.tap(CUSTOMER, BookingCB(action="time_slot", value="custom"))
        await telegram.tap(CUSTOMER, BookingCB(action="back_to_time"))
        assert (await telegram.state(CUSTOMER).get_data())["custom_time"] is False
        back = await telegram.tap(CUSTOMER, BookingCB(action="back_to_cart"))
        assert CHECKOUT.pack() in buttons(back)
    elif exit_action == "expired":
        async with db.begin() as session:
            await session.execute(update(StockReservation).values(
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ))
        assert await release_expired_reservations(db, telegram.bot) == 1
        assert "резерва истекло" in responses(telegram.calls, CUSTOMER)
        assert await release_expired_reservations(db, telegram.bot) == 0
        click = await telegram.tap(CUSTOMER, BookingCB(action="time_slot", value="custom"))
        assert "истекло" in responses(click)
    else:
        await telegram.tap(CUSTOMER, BookingCB(action="time_slot", value="custom"))
        await telegram.message(CUSTOMER, "Завтра в обед")
        await telegram.tap(CUSTOMER, BookingCB(action="skip_comment"))
        await telegram.tap(ADMIN, AdminStockCB(action="toggle_visibility"))
        assert "Не удалось подтвердить" in responses(await telegram.tap(CUSTOMER, CONFIRM))
    assert await telegram.state(CUSTOMER).get_state() is None
    assert (await cart.get_cart(CUSTOMER))[0]["quantity"] == 2
    async with db() as session:
        assert await stock_quantity(session, dessert.id) == 5
        assert await session.scalar(select(func.count(StockReservation.id))) == 0
        assert await session.scalar(select(func.count(Order.id))) == 0


async def test_checkout_shortage_preserves_cart_without_partial_reservation(
    telegram, db, redis_client,
):
    async with db.begin() as session:
        first = await add_dessert(session, stock=5)
        category = await session.get(Category, first.category_id)
        second = await add_dessert(session, category=category, name="Медовик", stock=1)
    cart = CartService(redis_client)
    for dessert in (first, second):
        await cart.add_item(CUSTOMER, dessert.id, 2, dessert.name, "300.00")
    rejected = await telegram.tap(CUSTOMER, CHECKOUT)
    assert "Недостаточно товара" in responses(rejected)
    assert "Медовик" in responses(rejected)
    assert len(await cart.get_cart(CUSTOMER)) == 2
    async with db() as session:
        assert await stock_quantity(session, first.id) == 5
        assert await stock_quantity(session, second.id) == 1
        assert await session.scalar(select(func.count(StockReservation.id))) == 0


async def test_profile_validation_and_contact_share(telegram, db):
    missing = await telegram.message(CUSTOMER, "👤 Профиль")
    assert "Профиль не найден" in responses(missing)
    await telegram.message(CUSTOMER, "/start")
    profile = await telegram.message(CUSTOMER, "👤 Профиль")
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_name"), rendered=profile)
    assert "корректное имя" in responses(await telegram.message(CUSTOMER, "x"))
    await telegram.message(CUSTOMER, "  Анна   <Лети> ")
    profile = await telegram.tap(CUSTOMER, ProfileCB(action="view"))
    assert "Анна &lt;Лети&gt;" in responses(profile)
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_phone"), rendered=profile)
    assert "корректный номер" in responses(await telegram.message(CUSTOMER, "abc"))
    assert await telegram.state(CUSTOMER).get_state() == EditProfileStates.enter_phone.state
    await telegram.message(CUSTOMER, contact={
        "first_name": "Анна", "phone_number": "+79990001122", "user_id": CUSTOMER,
    })
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_phone"))
    assert "Профиль" in responses(await telegram.message(CUSTOMER, "🔙 Назад"))
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_phone"))
    await telegram.message(CUSTOMER, "❌ Отмена")
    assert await telegram.state(CUSTOMER).get_state() is None
    async with db() as session:
        user = await session.get(User, CUSTOMER)
        assert user.full_name == "Анна <Лети>"
        assert user.phone_number == "+79990001122"


async def test_subscription_menu_toggles_all_types_independently(telegram, db):
    menu = await telegram.message(CUSTOMER, "/notifications")
    assert "0 из 3" in responses(menu)
    info = await telegram.tap(CUSTOMER, NotifySubCB(action="info"), rendered=menu)
    assert "типах уведомлений" in responses(info)
    menu = await telegram.tap(CUSTOMER, NotifySubCB(action="menu"), rendered=info)
    for index, ntype in enumerate(NotificationType, 1):
        menu = await telegram.tap(
            CUSTOMER, NotifySubCB(action="toggle", ntype=ntype.value), rendered=menu,
        )
        assert f"{index} из 3" in responses(menu)
    await telegram.tap(
        CUSTOMER, NotifySubCB(action="toggle", ntype=NotificationType.STOCK.value),
        rendered=menu,
    )
    stale = await telegram.tap(CUSTOMER, NotifySubCB(action="toggle", ntype="INVALID"))
    assert any(call.show_alert for call in stale if isinstance(call, AnswerCallbackQuery))
    async with db() as session:
        assert await get_user_subscriptions(session, CUSTOMER) == {
            NotificationType.ARRIVALS, NotificationType.ANNOUNCEMENTS,
        }


@pytest.mark.parametrize("reentry_command", [None, "/start", "/notifications"])
async def test_profile_name_is_reused_at_checkout(telegram, db, redis_client, reentry_command):
    await telegram.message(CUSTOMER, "/start")
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_name"))
    await telegram.message(CUSTOMER, "Имя для заказа")
    await telegram.tap(CUSTOMER, ProfileCB(action="edit_phone"))
    await telegram.message(CUSTOMER, "+7 999 123-45-67")
    if reentry_command:
        await telegram.message(CUSTOMER, reentry_command)
    async with db.begin() as session:
        dessert = await add_dessert(session)
    await CartService(redis_client).add_item(CUSTOMER, dessert.id, 1, dessert.name, "300.00")

    pickup = await telegram.tap(CUSTOMER, CHECKOUT)
    assert "Выберите время самовывоза" in responses(pickup)
    assert "+79991234567" in responses(pickup)
    data = await telegram.state(CUSTOMER).get_data()
    assert data["customer_name"] == "Имя для заказа"
    assert "Имя для заказа" in responses(pickup)

    await telegram.tap(
        CUSTOMER, BookingCB(action="time_slot", value="custom"), rendered=pickup,
    )
    comment = await telegram.message(CUSTOMER, "Завтра в обед")
    review = await telegram.tap(CUSTOMER, BookingCB(action="skip_comment"), rendered=comment)
    finished = await telegram.tap(CUSTOMER, CONFIRM, rendered=review)
    assert "Имя для заказа" in responses(finished, ADMIN)
    async with db() as session:
        assert (await session.get(User, CUSTOMER)).full_name == "Имя для заказа"
        assert await session.scalar(select(Order.customer_name)) == "Имя для заказа"


async def test_checkout_accepts_shared_contact_and_stores_cart_and_fsm_with_ttl(
    telegram, db, redis_client, redis_backend,
):
    async with db.begin() as session:
        dessert = await add_dessert(session)
    await telegram.message(CUSTOMER, "/start")
    await CartService(redis_client).add_item(CUSTOMER, dessert.id, 1, dessert.name, "300.00")
    await telegram.tap(CUSTOMER, CHECKOUT)
    await telegram.message(CUSTOMER, contact={
        "first_name": "Customer", "phone_number": "+79992225566", "user_id": CUSTOMER,
    })
    state = telegram.state(CUSTOMER)
    assert await state.get_state() == BookingStates.select_pickup_time.state
    assert (await state.get_data())["customer_phone"] == "+79992225566"

    _, prefix = redis_backend
    assert 0 < await redis_client.ttl(f"{prefix}:cart:{CUSTOMER}") <= 86_400
    for part in ("state", "data"):
        key = state.storage.key_builder.build(state.key, part)
        assert 0 < await redis_client.ttl(key) <= 3600
