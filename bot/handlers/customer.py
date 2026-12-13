"""Customer handlers: showcase browsing, order tracking."""

from typing import Optional

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import OrderStatus
from bot.keyboards.customer_kb import (
    CategoryCB,
    DessertCB,
    MyOrderCB,
    all_desserts_list_kb,
    categories_kb,
    customer_nav_kb,
    dessert_card_kb,
    desserts_kb,
    my_orders_kb,
    order_detail_kb,
    orders_filter_kb,
)
from bot.keyboards.pagination import paginate
from bot.services.catalog_service import (
    get_categories_with_stock,
    get_category,
    get_dessert,
    get_desserts_by_category,
    is_stock_visible,
    should_use_list_showcase,
)
from bot.services.order_service import (
    can_cancel_order,
    cancel_order_by_customer,
    get_order,
    get_user_orders,
)
from bot.services.reservation_service import release_user_reservations
from bot.utils.formatting import (
    NBSP,
    format_amount,
    format_order_item_line,
    format_price_html,
    format_qty,
    h,
)
from bot.utils.telegram import (
    safe_delete_message,
    safe_edit_or_send,
    send_photo_card,
)

router = Router()

STATUS_LABELS = {
    "PENDING_APPROVAL": "🕐 Ожидает подтверждения",
    "APPROVED": "✅ Подтверждён",
    "DECLINED": "❌ Отклонён",
    "COMPLETED": "🎉 Завершён",
    "CANCELLED": "🚫 Отменён",
}

CURRENT_STATUSES = [OrderStatus.PENDING_APPROVAL, OrderStatus.APPROVED]
ARCHIVE_STATUSES = [OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.DECLINED]


def _build_category_desserts_text(cat_name: str, desserts: list) -> str:
    lines = []
    for d in desserts:
        qty = d.stock.quantity if d.stock else 0
        price_str = format_price_html(d.price, d.discount_price)
        prefix = "🔥 " if d.has_discount else "• "
        lines.append(
            f"{prefix}<b>{h(d.name)}</b> — {price_str} "
            f"(🧁{NBSP}{format_qty(qty)})"
        )
    return (
        f"<b>{h(cat_name)}</b>\n\n"
        + "\n".join(lines)
        + "\n\nВыберите десерт:"
    )


def _build_list_desserts_text(desserts: list) -> str:
    lines = []
    for d in desserts:
        qty = d.stock.quantity if d.stock else 0
        price_str = format_price_html(d.price, d.discount_price)
        prefix = "🔥 " if d.has_discount else "• "
        cat_part = f"{h(d.category.name)}: " if d.category else ""
        lines.append(
            f"{prefix}{cat_part}<b>{h(d.name)}</b> — {price_str} "
            f"(🧁{NBSP}{format_qty(qty)})"
        )
    return (
        "🍰 <b>Витрина дня</b>\n\n"
        + "\n".join(lines)
        + "\n\nВыберите десерт:"
    )


async def render_showcase(
    target_msg: Message,
    session: AsyncSession,
    *,
    page: int = 0,
    edit: bool = False,
    empty_reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> None:
    """Render showcase in either category mode or flat list mode."""
    use_list, in_stock_desserts = await should_use_list_showcase(session)
    if not in_stock_desserts:
        await safe_edit_or_send(
            target_msg,
            "😔 Пока нет доступных десертов. Загляните позже!",
            reply_markup=empty_reply_markup,
            edit=edit,
        )
        return

    if use_list:
        page_items, _, _ = paginate(in_stock_desserts, page)
        if not page_items and page > 0:
            page = 0
            page_items, _, _ = paginate(in_stock_desserts, page)
        await safe_edit_or_send(
            target_msg,
            _build_list_desserts_text(page_items),
            reply_markup=all_desserts_list_kb(in_stock_desserts, page=page),
            edit=edit,
        )
        return

    categories = list(await get_categories_with_stock(session))
    if not categories:
        await safe_edit_or_send(
            target_msg,
            "😔 Пока нет доступных категорий. Загляните позже!",
            reply_markup=empty_reply_markup,
            edit=edit,
        )
        return

    await safe_edit_or_send(
        target_msg,
        "🍰 <b>Витрина дня</b>\n\nВыберите категорию:",
        reply_markup=categories_kb(categories, page=page),
        edit=edit,
    )


@router.message(F.text == "🍰 Витрина дня")
async def show_showcase(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await render_showcase(message, session, page=0, edit=False)


@router.callback_query(CategoryCB.filter(F.action == "list"))
async def on_category_page(
    callback: CallbackQuery,
    callback_data: CategoryCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await render_showcase(
        callback.message, session, page=callback_data.page, edit=True,
    )
    await callback.answer()


@router.callback_query(CategoryCB.filter(F.action == "view"))
async def on_category_view(
    callback: CallbackQuery,
    callback_data: CategoryCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    if not await is_stock_visible(session):
        await callback.answer(
            "Витрина сейчас обновляется. Загляните позже! 😔",
            show_alert=True,
        )
        return
    desserts = await get_desserts_by_category(session, callback_data.id)
    in_stock = [d for d in desserts if d.stock and d.stock.quantity > 0]
    if not in_stock:
        await callback.answer(
            "В этой категории пока ничего нет в наличии 😔",
            show_alert=True,
        )
        return
    category = await get_category(session, callback_data.id)
    cat_name = category.name if category else "Категория"
    await callback.message.edit_text(
        _build_category_desserts_text(cat_name, in_stock),
        reply_markup=desserts_kb(in_stock, callback_data.id),
    )
    await callback.answer()


@router.callback_query(DessertCB.filter(F.action == "list_page"))
async def on_dessert_page(
    callback: CallbackQuery,
    callback_data: DessertCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    if callback_data.cat_id == 0:
        await render_showcase(
            callback.message, session, page=callback_data.page, edit=True,
        )
        await callback.answer()
        return

    if not await is_stock_visible(session):
        await callback.answer(
            "Витрина сейчас обновляется. Загляните позже! 😔",
            show_alert=True,
        )
        return
    desserts = await get_desserts_by_category(session, callback_data.cat_id)
    in_stock = [d for d in desserts if d.stock and d.stock.quantity > 0]
    if not in_stock:
        await callback.answer(
            "В этой категории пока ничего нет в наличии 😔",
            show_alert=True,
        )
        return
    category = await get_category(session, callback_data.cat_id)
    cat_name = category.name if category else "Категория"
    text = _build_category_desserts_text(cat_name, in_stock)
    kb = desserts_kb(in_stock, callback_data.cat_id, callback_data.page)
    await safe_edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.callback_query(DessertCB.filter(F.action == "view"))
async def on_dessert_view(
    callback: CallbackQuery,
    callback_data: DessertCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    if not await is_stock_visible(session):
        await callback.answer(
            "Витрина сейчас обновляется. Загляните позже! 😔",
            show_alert=True,
        )
        return
    dessert = await get_dessert(session, callback_data.id)
    if not dessert:
        await callback.answer("Десерт не найден 😔", show_alert=True)
        return

    stock_qty = dessert.stock.quantity if dessert.stock else 0
    price_html = format_price_html(dessert.price, dessert.discount_price)
    title_prefix = "🔥 " if dessert.has_discount else "🍰 "
    text = (
        f"{title_prefix}<b>{h(dessert.name)}</b>\n\n"
        f"Категория: {h(dessert.category.name)}\n"
        f"🏷️ Цена: {price_html}\n"
        f"🧁 В наличии: <b>{format_qty(stock_qty)}</b>\n"
    )
    if dessert.description:
        text += f"\n📝 {h(dessert.description)}\n"

    kb = dessert_card_kb(dessert.id, callback_data.cat_id, callback_data.page)

    if dessert.photo_file_id:
        await send_photo_card(
            callback.message,
            dessert.photo_file_id,
            text,
            reply_markup=kb,
        )
        await safe_delete_message(callback.message)
    else:
        await safe_edit_or_send(callback.message, text, reply_markup=kb)
    await callback.answer()


@router.message(F.text == "🧁 Мои заказы")
async def show_my_orders(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await message.answer(
        "🧁 <b>Мои заказы</b>\n\nВыберите раздел:",
        reply_markup=orders_filter_kb(),
    )


@router.callback_query(MyOrderCB.filter(F.action == "list"))
async def on_orders_filter(callback: CallbackQuery) -> None:
    await callback.message.edit_text(
        "🧁 <b>Мои заказы</b>\n\nВыберите раздел:",
        reply_markup=orders_filter_kb(),
    )
    await callback.answer()


@router.callback_query(MyOrderCB.filter(F.action == "current"))
async def on_orders_current(
    callback: CallbackQuery,
    callback_data: MyOrderCB,
    session: AsyncSession,
) -> None:
    orders = await get_user_orders(
        session, callback.from_user.id, statuses=CURRENT_STATUSES,
    )
    if not orders:
        await callback.message.edit_text(
            "📋 У вас нет текущих заказов.",
            reply_markup=orders_filter_kb(),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        "📋 <b>Текущие заказы</b>",
        reply_markup=my_orders_kb(
            list(orders), page=callback_data.page, filter_type="current",
        ),
    )
    await callback.answer()


@router.callback_query(MyOrderCB.filter(F.action == "archive"))
async def on_orders_archive(
    callback: CallbackQuery,
    callback_data: MyOrderCB,
    session: AsyncSession,
) -> None:
    orders = await get_user_orders(
        session, callback.from_user.id, statuses=ARCHIVE_STATUSES,
    )
    if not orders:
        await callback.message.edit_text(
            "📁 Архив заказов пуст.",
            reply_markup=orders_filter_kb(),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        "📁 <b>Архив заказов</b>",
        reply_markup=my_orders_kb(
            list(orders), page=callback_data.page, filter_type="archive",
        ),
    )
    await callback.answer()


@router.callback_query(MyOrderCB.filter(F.action == "view"))
async def on_order_view(
    callback: CallbackQuery,
    callback_data: MyOrderCB,
    session: AsyncSession,
) -> None:
    order = await get_order(
        session, callback_data.id, user_id=callback.from_user.id,
    )
    if not order:
        await callback.answer("Заказ не найден 😔", show_alert=True)
        return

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
    text = (
        f"<b>Заказ #{order.id}</b>\n\n"
        f"Статус: {STATUS_LABELS.get(order.status.value, order.status.value)}\n"
        f"🕐 Самовывоз: {h(order.pickup_time)}\n\n"
        f"🍰 Состав:\n{items_text}\n\n"
        f"Итого: <b>{format_amount(order.total_price)}₽</b>\n"
    )
    if order.comment:
        text += f"💬 Комментарий: {h(order.comment)}\n"

    cancelable = can_cancel_order(order)
    back_filter = "current"
    if order.status in (OrderStatus.COMPLETED, OrderStatus.CANCELLED, OrderStatus.DECLINED):
        back_filter = "archive"

    await callback.message.edit_text(
        text,
        reply_markup=order_detail_kb(
            order.id, can_cancel=cancelable, back_filter=back_filter,
        ),
    )
    await callback.answer()


@router.callback_query(MyOrderCB.filter(F.action == "cancel"))
async def on_order_cancel(
    callback: CallbackQuery,
    callback_data: MyOrderCB,
    session: AsyncSession,
) -> None:
    order = await cancel_order_by_customer(
        session, callback_data.id, callback.from_user.id,
    )
    if order is None:
        await callback.answer("Заказ не найден 😔", show_alert=True)
        return
    if order.status != OrderStatus.CANCELLED:
        await callback.answer(
            "Этот заказ нельзя отменить — до самовывоза менее 2 часов "
            "или заказ уже обрабатывается.",
            show_alert=True,
        )
        return

    await callback.message.edit_text(
        f"🚫 Заказ #{order.id} отменён.\n"
        f"Количество товара возвращено в наличие.",
        reply_markup=customer_nav_kb(MyOrderCB(action="list", page=0).pack()),
    )
    await callback.answer("Заказ отменён ✅")
