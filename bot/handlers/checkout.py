"""Checkout flow handlers: contact details, pickup slot selection, and order confirmation."""

from datetime import datetime
from decimal import Decimal
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.handlers.cart import (
    build_cart_text,
    format_cart_item_line,
    send_cart_message,
    sync_cart_with_db,
)
from bot.keyboards.admin import admin_order_actions_kb
from bot.keyboards.cart_kb import CartCB, cart_view_kb
from bot.keyboards.common_kb import contact_kb, main_menu_kb
from bot.keyboards.customer_kb import (
    BookingCB,
    booking_comment_kb,
    booking_confirm_kb,
    customer_nav_kb,
    pickup_time_kb,
)
from bot.services.cart_service import CartService
from bot.services.catalog_service import is_stock_visible
from bot.services.order_service import (
    InsufficientStockError,
    create_booking,
    get_order,
)
from bot.services.profile_service import (
    get_profile,
    update_profile_name,
    update_profile_phone,
)
from bot.services.reservation_service import (
    RESERVATION_TTL_MINUTES,
    has_active_user_reservations,
    release_user_reservations,
    reserve_cart_items,
)
from bot.services.slot_service import (
    compute_slot_pickup_at,
    get_active_pickup_slots,
    get_pickup_slot,
)
from bot.services.user_service import (
    ensure_user,
    get_all_admin_ids,
    is_user_admin,
)
from bot.states.customer_states import BookingStates
from bot.utils.formatting import (
    format_amount,
    format_order_item_line,
    format_qty,
    h,
)
from bot.utils.telegram import (
    safe_delete_message,
    safe_edit_or_send,
    safe_send_message,
)
from bot.utils.time import to_studio_tz
from bot.utils.validation import clean_text, validate_name, validate_phone

router = Router()


def _format_reserve_until(expires_raw: Optional[str]) -> Optional[str]:
    if not expires_raw:
        return None
    try:
        dt = datetime.fromisoformat(expires_raw)
    except ValueError:
        return None
    return to_studio_tz(dt).strftime("%H:%M")


async def _ensure_active_reservation(
    session: AsyncSession,
    state: FSMContext,
    user_id: int,
    target_msg: Message,
    redis: Redis,
    *,
    callback: Optional[CallbackQuery] = None,
) -> bool:
    """Verify the user still holds an unexpired reservation; reset to cart if expired."""
    if await has_active_user_reservations(session, user_id):
        return True

    await state.clear()
    await release_user_reservations(session, user_id)
    is_admin = await is_user_admin(session, user_id)
    if callback is not None:
        await callback.answer(
            f"Время {RESERVATION_TTL_MINUTES}-минутного резерва истекло ⏳",
            show_alert=True,
        )
        await safe_delete_message(target_msg)
    await target_msg.answer(
        f"⏳ <b>Время {RESERVATION_TTL_MINUTES}-минутного резерва истекло.</b>\n"
        f"Зарезервированные десерты возвращены в наличие.\n\n"
        f"Вы возвращены в корзину для повторного оформления:",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )
    await send_cart_message(target_msg, redis, user_id, session=session)
    return False


async def _cancel_checkout_message(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    text: str = "❌ Оформление отменено.",
) -> None:
    """Clear FSM state, release stock holds, and show main menu."""
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    is_admin = await is_user_admin(session, message.from_user.id)
    await message.answer(text, reply_markup=main_menu_kb(is_admin=is_admin))


async def _ask_pickup_time(
    target_msg: Message,
    state: FSMContext,
    session: AsyncSession,
    prompt_prefix: str = "",
    *,
    edit: bool = False,
) -> None:
    """Transition FSM to pickup time selection and render available slots."""
    slots = await get_active_pickup_slots(session)
    await state.set_state(BookingStates.select_pickup_time)
    text = f"{prompt_prefix}🕐 Выберите время самовывоза:"
    markup = pickup_time_kb(slots)
    await safe_edit_or_send(target_msg, text, reply_markup=markup, edit=edit)


@router.callback_query(CartCB.filter(F.action == "checkout"))
async def checkout_start(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    redis: Redis,
) -> None:
    cart_svc = CartService(redis)
    items = await sync_cart_with_db(cart_svc, session, callback.from_user.id)
    if not items:
        await send_cart_message(
            callback.message, redis, callback.from_user.id,
            session=session, edit=True,
        )
        await callback.answer("Корзина пуста", show_alert=True)
        return

    if not await is_stock_visible(session):
        await release_user_reservations(session, callback.from_user.id)
        await callback.answer(
            "Витрина сейчас обновляется администратором. "
            "Попробуйте оформить заказ чуть позже 😔",
            show_alert=True,
        )
        return

    await ensure_user(
        session,
        user_id=callback.from_user.id,
        full_name=callback.from_user.full_name,
        username=callback.from_user.username,
    )

    reserved, shortages, expires_at = await reserve_cart_items(
        session, callback.from_user.id, items,
    )
    if not reserved:
        total = await cart_svc.get_total(callback.from_user.id)
        warning_text = (
            "⚠️ <b>Недостаточно товара в наличии:</b>\n"
            + "\n".join(shortages)
            + "\n\nИзмените количество или удалите недоступные позиции:\n\n"
            + build_cart_text(items, total)
        )
        await safe_edit_or_send(
            callback.message,
            warning_text,
            reply_markup=cart_view_kb(items),
        )
        await callback.answer(
            "Недостаточно товара в наличии. Проверьте корзину.",
            show_alert=True,
        )
        return

    user = await get_profile(session, callback.from_user.id)
    has_name = bool(user and user.full_name)
    has_phone = bool(user and user.phone_number)
    expires_iso = expires_at.isoformat() if expires_at else None

    await state.update_data(
        cart_items=items,
        customer_name=user.full_name if has_name else None,
        customer_phone=user.phone_number if has_phone else None,
        reserve_expires_at=expires_iso,
    )

    until_str = _format_reserve_until(expires_iso)
    reserve_note = (
        f"\n\n⏳ <i>Резерв действителен до <b>{until_str}</b> (МСК) — "
        f"на {RESERVATION_TTL_MINUTES} минут.</i>"
        if until_str
        else (
            f"\n\n⏳ <i>Десерты зарезервированы за вами на "
            f"{RESERVATION_TTL_MINUTES} минут.</i>"
        )
    )

    if not has_name:
        await state.set_state(BookingStates.enter_name)
        await callback.message.edit_text(
            f"👤 Введите ваше имя для бронирования:{reserve_note}",
            reply_markup=customer_nav_kb(CartCB(action="view").pack()),
        )
    elif not has_phone:
        await state.set_state(BookingStates.enter_phone)
        await safe_delete_message(callback.message)
        await callback.message.answer(
            f"👤 Имя: <b>{h(user.full_name)}</b>\n\n"
            f"📱 Поделитесь номером телефона или введите его вручную:"
            f"{reserve_note}",
            reply_markup=contact_kb(),
        )
    else:
        slots = await get_active_pickup_slots(session)
        await state.set_state(BookingStates.select_pickup_time)
        await callback.message.edit_text(
            f"👤 Имя: <b>{h(user.full_name)}</b>\n"
            f"📱 Телефон: <b>{h(user.phone_number)}</b>\n\n"
            f"🕐 Выберите время самовывоза:{reserve_note}",
            reply_markup=pickup_time_kb(slots),
        )
    await callback.answer()


@router.message(
    BookingStates.enter_name,
    StateTextFilter(),
)
async def checkout_enter_name(
    message: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_checkout_message(message, state, session)
        return

    if not await _ensure_active_reservation(
        session, state, message.from_user.id, message, redis,
    ):
        return

    name = validate_name(message.text)
    if not name:
        await message.answer(
            "⚠️ Введите корректное имя (от 2 до 100 символов):",
            reply_markup=customer_nav_kb(CartCB(action="view").pack()),
        )
        return

    await update_profile_name(session, message.from_user.id, name)
    await state.update_data(customer_name=name)

    data = await state.get_data()
    if not data.get("customer_phone"):
        await state.set_state(BookingStates.enter_phone)
        await message.answer(
            f"👤 Имя: <b>{h(name)}</b>\n\n"
            f"📱 Поделитесь номером телефона или введите его вручную:",
            reply_markup=contact_kb(),
        )
    else:
        await _ask_pickup_time(message, state, session)


@router.message(BookingStates.enter_phone, F.contact)
async def checkout_phone_contact(
    message: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await _ensure_active_reservation(
        session, state, message.from_user.id, message, redis,
    ):
        return
    phone = message.contact.phone_number
    await update_profile_phone(session, message.from_user.id, phone)
    await state.update_data(customer_phone=phone)
    await _ask_pickup_time(
        message, state, session, f"📱 Телефон: <b>{h(phone)}</b>\n\n",
    )


@router.message(
    BookingStates.enter_phone,
    StateTextFilter(),
)
async def checkout_phone_text(
    message: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if message.text in ("❌ Отмена", "🔘 В меню"):
        await _cancel_checkout_message(
            message,
            state,
            session,
            "🔘 <b>Главное меню</b>\n\nВыберите действие 👇",
        )
        return

    if message.text == "🔙 Назад":
        await _cancel_checkout_message(message, state, session, "🛒 Возврат в корзину:")
        await send_cart_message(
            message, redis, message.from_user.id, session=session,
        )
        return

    if not await _ensure_active_reservation(
        session, state, message.from_user.id, message, redis,
    ):
        return

    phone = validate_phone(message.text)
    if not phone:
        await message.answer(
            "⚠️ Введите корректный номер телефона "
            "(например: <code>+7 999 123-45-67</code>) "
            "или нажмите «Отправить контакт»:",
            reply_markup=contact_kb(),
        )
        return

    await update_profile_phone(session, message.from_user.id, phone)
    await state.update_data(customer_phone=phone)
    await _ask_pickup_time(
        message, state, session, f"📱 Телефон: <b>{h(phone)}</b>\n\n",
    )


@router.callback_query(
    BookingCB.filter(F.action == "back_to_cart"),
)
async def checkout_back_to_cart(
    callback: CallbackQuery,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, callback.from_user.id)
    await send_cart_message(
        callback.message, redis, callback.from_user.id,
        session=session, edit=True,
    )
    await callback.answer()


@router.callback_query(
    BookingCB.filter(F.action == "back_to_time"),
)
async def checkout_back_to_time(
    callback: CallbackQuery,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await _ensure_active_reservation(
        session,
        state,
        callback.from_user.id,
        callback.message,
        redis,
        callback=callback,
    ):
        return
    await state.update_data(custom_time=False)
    await _ask_pickup_time(callback.message, state, session, edit=True)
    await callback.answer()


@router.callback_query(
    BookingStates.confirm,
    BookingCB.filter(F.action == "back_to_comment"),
)
async def checkout_back_to_comment(
    callback: CallbackQuery,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await _ensure_active_reservation(
        session,
        state,
        callback.from_user.id,
        callback.message,
        redis,
        callback=callback,
    ):
        return
    data = await state.get_data()
    await state.set_state(BookingStates.enter_comment)
    await callback.message.edit_text(
        f"🕐 Время: <b>{h(data.get('pickup_time', '—'))}</b>\n\n"
        f"💬 Добавьте комментарий или нажмите «Пропустить»:",
        reply_markup=booking_comment_kb(),
    )
    await callback.answer()


@router.callback_query(
    BookingStates.select_pickup_time,
    BookingCB.filter(F.action == "time_slot"),
)
async def checkout_time_selected(
    callback: CallbackQuery,
    callback_data: BookingCB,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await _ensure_active_reservation(
        session,
        state,
        callback.from_user.id,
        callback.message,
        redis,
        callback=callback,
    ):
        return
    if callback_data.value == "custom":
        await state.update_data(custom_time=True, pickup_at=None)
        await callback.message.edit_text(
            "✏️ Введите желаемое время самовывоза\n"
            "(например: «Сегодня в 15:30» или «Завтра к 12:00»):",
            reply_markup=customer_nav_kb(
                BookingCB(action="back_to_time").pack(),
            ),
        )
        await callback.answer()
        return

    try:
        slot_id = int(callback_data.value)
    except ValueError:
        slot_id = 0

    slot = await get_pickup_slot(session, slot_id) if slot_id else None
    if not slot or not slot.is_active:
        slots = await get_active_pickup_slots(session)
        await callback.message.edit_text(
            "🕐 Этот слот больше недоступен. Выберите другое время:",
            reply_markup=pickup_time_kb(slots),
        )
        await callback.answer("Слот недоступен", show_alert=True)
        return

    pickup_time_text = slot.display_label
    pickup_at = compute_slot_pickup_at(slot)
    await state.update_data(
        pickup_time=pickup_time_text,
        pickup_slot=f"slot:{slot.id}",
        pickup_at=pickup_at.isoformat(),
        custom_time=False,
    )
    await state.set_state(BookingStates.enter_comment)
    await callback.message.edit_text(
        f"🕐 Время: <b>{h(pickup_time_text)}</b>\n\n"
        f"💬 Добавьте комментарий или нажмите «Пропустить»:",
        reply_markup=booking_comment_kb(),
    )
    await callback.answer()


@router.message(
    BookingStates.select_pickup_time,
    StateTextFilter(),
)
async def checkout_time_custom(
    message: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_checkout_message(message, state, session)
        return

    data = await state.get_data()
    if not data.get("custom_time"):
        return

    if not await _ensure_active_reservation(
        session, state, message.from_user.id, message, redis,
    ):
        return

    pickup_text = clean_text(" ".join((message.text or "").split()), max_len=200)
    if not pickup_text:
        await message.answer(
            "✏️ Введите желаемое время самовывоза (до 200 символов):",
            reply_markup=customer_nav_kb(
                BookingCB(action="back_to_time").pack(),
            ),
        )
        return

    await state.update_data(
        pickup_time=pickup_text,
        pickup_slot="custom",
        pickup_at=None,
        custom_time=False,
    )
    await state.set_state(BookingStates.enter_comment)
    await message.answer(
        f"🕐 Время: <b>{h(pickup_text)}</b>\n\n"
        f"💬 Добавьте комментарий или нажмите «Пропустить»:",
        reply_markup=booking_comment_kb(),
    )


async def _show_booking_confirm(
    target_msg: Message,
    state: FSMContext,
    comment: Optional[str],
    *,
    edit: bool = False,
) -> None:
    await state.update_data(comment=comment)
    await state.set_state(BookingStates.confirm)

    data = await state.get_data()
    cart_items = data.get("cart_items", [])
    total = sum(
        Decimal(item["price"]) * item["quantity"]
        for item in cart_items
    )

    items_text = "\n".join(
        format_cart_item_line(item)
        for item in cart_items
    )

    summary = (
        f"<b>Подтверждение заказа</b>\n\n"
        f"🍰 Состав:\n{items_text}\n\n"
        f"Итого: <b>{format_amount(total)}₽</b>\n\n"
        f"🕐 Самовывоз: {h(data['pickup_time'])}\n"
        f"Имя: {h(data['customer_name'])}\n"
        f"Телефон: {h(data['customer_phone'])}\n"
    )
    if comment:
        summary += f"💬 Комментарий: {h(comment)}\n"

    pickup_slot = data.get("pickup_slot", "")
    if pickup_slot == "custom":
        summary += "\n⚠️ Заказ с индивидуальным временем требует подтверждения менеджером.\n"
    until_str = _format_reserve_until(data.get("reserve_expires_at"))
    if until_str:
        summary += f"\n⏳ Резерв действителен до <b>{until_str}</b> (МСК).\n"
    summary += "\nВсё верно? Подтвердите заказ 👇"

    await safe_edit_or_send(
        target_msg,
        summary,
        reply_markup=booking_confirm_kb(),
        edit=edit,
    )


@router.callback_query(
    BookingStates.enter_comment,
    BookingCB.filter(F.action == "skip_comment"),
)
async def checkout_skip_comment(
    callback: CallbackQuery,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await _ensure_active_reservation(
        session,
        state,
        callback.from_user.id,
        callback.message,
        redis,
        callback=callback,
    ):
        return
    await _show_booking_confirm(callback.message, state, None, edit=True)
    await callback.answer()


@router.message(
    BookingStates.enter_comment,
    StateTextFilter(),
)
async def checkout_comment(
    message: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_checkout_message(message, state, session)
        return

    if not await _ensure_active_reservation(
        session, state, message.from_user.id, message, redis,
    ):
        return

    if message.text == "⏭ Пропустить":
        comment = None
    else:
        comment = clean_text(message.text, max_len=500)
        if comment is None:
            await message.answer(
                "💬 Комментарий слишком длинный (максимум 500 символов). "
                "Введите покороче или нажмите «Пропустить»:",
                reply_markup=booking_comment_kb(),
            )
            return
    await _show_booking_confirm(message, state, comment, edit=False)


@router.message(BookingStates.confirm, F.text == "❌ Отмена")
async def checkout_confirm_reply_cancel(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await _cancel_checkout_message(message, state, session)


@router.callback_query(
    BookingStates.confirm,
    BookingCB.filter(F.action == "confirm"),
)
async def checkout_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    redis: Redis,
    bot: Bot,
) -> None:
    if not await _ensure_active_reservation(
        session,
        state,
        callback.from_user.id,
        callback.message,
        redis,
        callback=callback,
    ):
        return

    data = await state.get_data()
    cart_items = data.get("cart_items", [])
    pickup_slot = data.get("pickup_slot", "custom")
    auto_approve = pickup_slot != "custom"
    pickup_at_raw = data.get("pickup_at")
    pickup_at = datetime.fromisoformat(pickup_at_raw) if pickup_at_raw else None

    items_for_booking = [
        {"dessert_id": item["dessert_id"], "quantity": item["quantity"]}
        for item in cart_items
    ]

    try:
        order = await create_booking(
            session=session,
            user_id=callback.from_user.id,
            customer_name=data["customer_name"],
            customer_phone=data["customer_phone"],
            pickup_time=data["pickup_time"],
            comment=data.get("comment"),
            items=items_for_booking,
            pickup_slot=pickup_slot,
            auto_approve=auto_approve,
            pickup_at=pickup_at,
        )
    except InsufficientStockError as e:
        await session.rollback()
        await state.clear()
        await release_user_reservations(session, callback.from_user.id)
        is_admin = await is_user_admin(session, callback.from_user.id)
        await safe_delete_message(callback.message)
        await callback.message.answer(
            f"😔 Не удалось подтвердить заказ — возможно, истекло время "
            f"{RESERVATION_TTL_MINUTES}-минутного резерва или «{h(e.dessert_name)}» "
            f"недостаточно в наличии.\n"
            f"Доступно: {format_qty(e.available)} (в заказе: {format_qty(e.requested)})\n\n"
            f"Вы возвращены в корзину для проверки заказа:",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        await send_cart_message(
            callback.message, redis, callback.from_user.id, session=session,
        )
        await callback.answer()
        return

    cart_svc = CartService(redis)
    await cart_svc.clear_cart(callback.from_user.id)
    await state.clear()

    loaded_order = await get_order(session, order.id)
    order_items = loaded_order.items if loaded_order else order.items
    customer_items_text = "\n".join(
        format_order_item_line(
            name=it.display_name,
            quantity=it.quantity,
            unit_price=it.price_per_item,
            category_name=(
                it.dessert.category.name
                if it.dessert and it.dessert.category
                else None
            ),
        )
        for it in order_items
    )

    is_admin = await is_user_admin(session, callback.from_user.id)
    status_text = "✅ подтверждён" if auto_approve else "🕐 ожидает подтверждения"
    await callback.message.edit_text(
        f"✅ <b>Заказ оформлен!</b>\n\n"
        f"Номер заказа: <b>#{order.id}</b>\n"
        f"🍰 Состав:\n{customer_items_text}\n\n"
        f"Итого: <b>{format_amount(order.total_price)}₽</b>\n"
        f"🕐 Самовывоз: {h(order.pickup_time)}\n"
        f"Статус: {status_text}\n\n"
        f"🌸 Спасибо за заказ!",
    )
    await callback.message.answer(
        "Вернуться в меню 👇",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )

    customer_username = (
        loaded_order.user.username
        if loaded_order and loaded_order.user and loaded_order.user.username
        else callback.from_user.username
    )
    username_text = f"@{customer_username}" if customer_username else "—"
    admin_text = (
        f"🔔 <b>Новый заказ #{order.id}</b>\n\n"
        f"{h(data['customer_name'])} ({h(username_text)})\n"
        f"{h(data['customer_phone'])}\n"
        f"🍰 Состав:\n{customer_items_text}\n\n"
        f"Итого: <b>{format_amount(order.total_price)}₽</b>\n"
        f"🕐 Самовывоз: {h(order.pickup_time)}\n"
        f"Статус: {status_text}\n"
    )
    if data.get("comment"):
        admin_text += f"💬 {h(data['comment'])}\n"

    all_admin_ids = await get_all_admin_ids(session)
    for aid in all_admin_ids:
        await safe_send_message(
            bot,
            aid,
            admin_text,
            reply_markup=admin_order_actions_kb(order.id, order.status.value),
            context=f"new_order:{order.id}:admin",
        )

    await callback.answer()


@router.callback_query(BookingCB.filter(F.action == "cancel"))
async def cancel_checkout(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, callback.from_user.id)
    is_admin = await is_user_admin(session, callback.from_user.id)
    await callback.message.edit_text("❌ Оформление отменено.")
    await callback.message.answer(
        "Вернуться в меню 👇",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )
    await callback.answer()


@router.message(
    StateFilter(
        BookingStates.enter_name,
        BookingStates.enter_phone,
        BookingStates.select_pickup_time,
        BookingStates.enter_comment,
    ),
    ~F.text,
    ~F.contact,
)
async def checkout_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
