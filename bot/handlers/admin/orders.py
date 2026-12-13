"""Admin handlers for viewing and updating customer orders."""

from datetime import datetime
from typing import Sequence

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import Order, OrderStatus
from bot.filters.text import StateTextFilter
from bot.keyboards.admin import (
    AdminMenuCB,
    AdminOrderCB,
    admin_back_kb,
    admin_order_actions_kb,
    admin_orders_filter_kb,
    admin_orders_kb,
)
from bot.services.order_service import (
    get_all_orders,
    get_order,
    update_order_status,
)
from bot.states.admin_states import ApproveOrderStates, SearchOrderStates
from bot.texts import order_status_message
from bot.utils.formatting import format_amount, format_order_item_line, h
from bot.utils.telegram import safe_send_message
from bot.utils.time import STUDIO_TZ
from bot.utils.validation import parse_qty

router = Router()

STATUS_LABELS = {
    "PENDING_APPROVAL": "🕐 Ожидает подтверждения",
    "APPROVED": "✅ Подтверждён",
    "COMPLETED": "🎉 Завершён",
    "CANCELLED": "🚫 Отменён",
    "DECLINED": "❌ Отклонён",
}

ORDER_FILTER_TITLES = {
    "PENDING_APPROVAL": "🕐 Ожидают подтверждения",
    "APPROVED": "✅ Подтверждённые",
    "COMPLETED": "🎉 Завершённые",
    "CANCELLED": "🚫 Отменённые",
    "DECLINED": "❌ Отклонённые",
    "ALL": "📋 Все заказы",
}


async def _fetch_orders(
    session: AsyncSession,
    status_filter: str,
) -> Sequence[Order]:
    if status_filter == "ALL":
        return await get_all_orders(session)
    return await get_all_orders(session, status=OrderStatus(status_filter))


def _format_admin_order_text(
    order: Order,
    status_text: str,
    *,
    include_username: bool = False,
    include_comment: bool = False,
) -> str:
    items_text = "\n".join(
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
        for it in order.items
    )
    customer_line = h(order.customer_name)
    if include_username:
        username_text = (
            f"@{order.user.username}"
            if order.user and order.user.username
            else "—"
        )
        customer_line = f"{customer_line} ({h(username_text)})"

    text = (
        f"<b>Заказ #{order.id}</b>\n\n"
        f"Статус: {status_text}\n"
        f"{customer_line}\n"
        f"{h(order.customer_phone)}\n"
        f"🕐 Самовывоз: {h(order.pickup_time)}\n\n"
        f"🍰 Состав:\n{items_text}\n\n"
        f"Итого: <b>{format_amount(order.total_price)}₽</b>\n"
    )
    if include_comment and order.comment:
        text += f"💬 Комментарий: {h(order.comment)}\n"
    return text


@router.callback_query(AdminMenuCB.filter(F.action == "orders"))
async def admin_orders(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "<b>Заказы</b>\n\nВыберите статус для просмотра или найдите заказ по ID:",
        reply_markup=admin_orders_filter_kb(),
    )
    await callback.answer()


@router.callback_query(AdminOrderCB.filter(F.action == "search"))
async def admin_order_search_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="orders").pack()
    await state.set_state(SearchOrderStates.enter_order_id)
    await callback.message.edit_text(
        "🔍 <b>Поиск заказа по ID</b>\n\n"
        "Введите номер заказа (например: <code>42</code> или <code>#42</code>):",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(SearchOrderStates.enter_order_id, StateTextFilter())
async def admin_order_search_result(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    back_cb = AdminMenuCB(action="orders").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Поиск отменён.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    raw = (message.text or "").strip().lstrip("#").strip()
    order_id = parse_qty(raw, lo=1, hi=1_000_000_000)
    if order_id is None:
        await message.answer(
            "⚠️ Введите корректный числовой ID заказа (например: <code>42</code>):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    order = await get_order(session, order_id)
    if not order:
        await message.answer(
            f"⚠️ Заказ <b>#{order_id}</b> не найден.\n"
            "Введите другой номер или вернитесь назад:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    await state.clear()
    status_text = STATUS_LABELS.get(order.status.value, order.status.value)
    text = _format_admin_order_text(
        order, status_text, include_username=True, include_comment=True,
    )
    await message.answer(
        text,
        reply_markup=admin_order_actions_kb(
            order.id, order.status.value, back_status="ALL",
        ),
    )


@router.callback_query(AdminOrderCB.filter(F.action == "by_status"))
async def admin_orders_by_status(
    callback: CallbackQuery,
    callback_data: AdminOrderCB,
    session: AsyncSession,
) -> None:
    status_filter = callback_data.status
    orders = await _fetch_orders(session, status_filter)
    title = ORDER_FILTER_TITLES.get(status_filter, "🧾 Заказы")

    if not orders:
        await callback.answer("Заказов с таким статусом нет", show_alert=True)
        return

    await callback.message.edit_text(
        f"🧾 <b>{title}</b>",
        reply_markup=admin_orders_kb(
            list(orders), page=0, status_filter=status_filter,
        ),
    )
    await callback.answer()


@router.callback_query(AdminOrderCB.filter(F.action == "list"))
async def admin_orders_list(
    callback: CallbackQuery,
    callback_data: AdminOrderCB,
    session: AsyncSession,
) -> None:
    status_filter = callback_data.status or "ALL"
    orders = await _fetch_orders(session, status_filter)

    if not orders:
        await callback.message.edit_text(
            "🧾 Заказов с таким статусом пока нет.\n\nВыберите статус:",
            reply_markup=admin_orders_filter_kb(),
        )
        await callback.answer()
        return

    title = ORDER_FILTER_TITLES.get(status_filter, "🧾 Заказы")
    await callback.message.edit_text(
        f"🧾 <b>{title}</b>",
        reply_markup=admin_orders_kb(
            list(orders),
            page=callback_data.page,
            status_filter=status_filter,
        ),
    )
    await callback.answer()


@router.callback_query(AdminOrderCB.filter(F.action == "view"))
async def admin_order_view(
    callback: CallbackQuery,
    callback_data: AdminOrderCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    order = await get_order(session, callback_data.id)
    if not order:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    status_text = STATUS_LABELS.get(order.status.value, order.status.value)
    text = _format_admin_order_text(
        order, status_text, include_username=True, include_comment=True,
    )
    back_status = callback_data.status or "ALL"
    await callback.message.edit_text(
        text,
        reply_markup=admin_order_actions_kb(
            order.id, order.status.value, back_status=back_status,
        ),
    )
    await callback.answer()


@router.callback_query(AdminOrderCB.filter(F.action == "set_status"))
async def admin_order_set_status(
    callback: CallbackQuery,
    callback_data: AdminOrderCB,
    session: AsyncSession,
    bot: Bot,
) -> None:
    new_status = OrderStatus(callback_data.status)
    order = await update_order_status(session, callback_data.id, new_status)

    if not order:
        await callback.answer("Заказ не найден", show_alert=True)
        return

    actual_status_text = STATUS_LABELS.get(
        order.status.value, order.status.value,
    )
    if order.status != new_status:
        await callback.answer(
            f"Заказ уже в финальном статусе: {actual_status_text}",
            show_alert=True,
        )
        loaded_order = await get_order(session, callback_data.id)
        if loaded_order:
            await callback.message.edit_text(
                _format_admin_order_text(
                    loaded_order,
                    actual_status_text,
                    include_username=True,
                    include_comment=True,
                ),
                reply_markup=admin_order_actions_kb(
                    loaded_order.id, loaded_order.status.value,
                ),
            )
        return

    await callback.answer(f"Статус обновлён: {actual_status_text}")

    order = await get_order(session, callback_data.id)
    text = _format_admin_order_text(
        order,
        actual_status_text,
        include_username=True,
        include_comment=True,
    )
    await callback.message.edit_text(
        text,
        reply_markup=admin_order_actions_kb(order.id, order.status.value),
    )

    msg = order_status_message(new_status, order)
    if msg:
        await safe_send_message(
            bot,
            order.user_id,
            msg,
            context=f"order:{order.id}:status",
        )


@router.callback_query(AdminOrderCB.filter(F.action == "approve_custom"))
async def admin_approve_custom_start(
    callback: CallbackQuery,
    callback_data: AdminOrderCB,
    state: FSMContext,
) -> None:
    back_cb = AdminOrderCB(action="view", id=callback_data.id).pack()
    await state.set_state(ApproveOrderStates.enter_pickup_date)
    await state.update_data(order_id=callback_data.id)
    await callback.message.edit_text(
        f"📅 Заказ #{callback_data.id}\n\n"
        f"Введите дату и время самовывоза в формате:\n"
        f"<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
        f"Например: <code>25.09.2026 12:00</code>",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(ApproveOrderStates.enter_pickup_date, StateTextFilter())
async def admin_approve_custom_date(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
) -> None:
    data = await state.get_data()
    order_id = data["order_id"]
    back_cb = AdminOrderCB(action="view", id=order_id).pack()

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    try:
        dt = datetime.strptime(message.text.strip(), "%d.%m.%Y %H:%M")
    except ValueError:
        await message.answer(
            "⚠️ Неверный формат. Введите дату в формате:\n"
            "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
            "Например: <code>25.09.2026 12:00</code>",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    pickup_at = dt.replace(tzinfo=STUDIO_TZ)
    pickup_time_text = dt.strftime("%d.%m.%Y %H:%M")

    order = await update_order_status(
        session,
        order_id,
        OrderStatus.APPROVED,
        pickup_time=pickup_time_text,
        pickup_at=pickup_at,
    )

    if not order:
        await state.clear()
        await message.answer(
            "Заказ не найден.",
            reply_markup=admin_back_kb(AdminMenuCB(action="orders").pack()),
        )
        return

    await state.clear()
    if order.status != OrderStatus.APPROVED:
        actual_status_text = STATUS_LABELS.get(
            order.status.value, order.status.value,
        )
        await message.answer(
            f"⚠️ Заказ #{order_id} уже в финальном статусе: {actual_status_text}",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    await message.answer(
        f"✅ Заказ #{order_id} подтвержден!\n"
        f"📅 Дата самовывоза: {pickup_time_text}",
        reply_markup=admin_back_kb(back_cb),
    )

    msg = order_status_message(OrderStatus.APPROVED, order)
    if msg:
        await safe_send_message(
            bot,
            order.user_id,
            msg,
            context=f"order:{order_id}:approve_custom",
        )
