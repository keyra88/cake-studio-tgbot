"""Admin handlers for daily stock quantities, visibility scheduling, and category order."""

from datetime import datetime
from typing import Optional

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.admin import (
    ITEMS_PER_PAGE,
    AdminMenuCB,
    AdminStockCB,
    admin_back_kb,
    admin_stock_categories_kb,
    admin_stock_kb,
    admin_stock_reorder_kb,
)
from bot.keyboards.cart_kb import QtyPickCB, qty_picker_kb
from bot.services.catalog_service import (
    LIST_MODE_AUTO_THRESHOLD,
    cancel_scheduled_stock_visibility,
    count_in_stock_desserts,
    get_category,
    get_dessert,
    get_desserts_by_category,
    get_stock_categories,
    get_stock_visible_at,
    is_showcase_list_mode,
    is_stock_visible,
    move_stock_category,
    reset_all_stock,
    schedule_stock_visibility,
    toggle_showcase_mode,
    toggle_stock_visibility,
    update_stock,
)
from bot.states.admin_states import (
    ScheduleStockVisibilityStates,
    StockUpdateStates,
)
from bot.utils.formatting import format_qty, h
from bot.utils.telegram import safe_edit_or_send, safe_edit_reply_markup
from bot.utils.time import STUDIO_TZ, now_studio, to_studio_tz
from bot.utils.validation import parse_qty

router = Router()


def _stock_menu_text(
    stock_visible: bool,
    scheduled_full: Optional[str],
    showcase_list_mode: bool,
    in_stock_count: int,
) -> str:
    if stock_visible:
        status_line = "🟢 <b>Витрина открыта</b> — наличие видно покупателям."
    elif scheduled_full:
        status_line = (
            "🔴 <b>Витрина скрыта</b> — наличие видят только админы.\n"
            f"⏰ Автооткрытие: <b>{scheduled_full} (МСК)</b>"
        )
    else:
        status_line = "🔴 <b>Витрина скрыта</b> — наличие видят только админы."

    if showcase_list_mode:
        mode_line = "🖼 Витрина: <b>Списком</b>"
    elif in_stock_count <= LIST_MODE_AUTO_THRESHOLD:
        mode_line = (
            "🖼 Витрина: <b>По категориям</b> "
            f"(сейчас авто-список, позиций в наличии ≤ {LIST_MODE_AUTO_THRESHOLD})"
        )
    else:
        mode_line = "🖼 Витрина: <b>По категориям</b>"

    return (
        f"🧁 <b>Наличие — Категории</b>\n\n"
        f"{status_line}\n"
        f"{mode_line}\n\n"
        f"Выберите категорию:"
    )


async def _render_stock_menu(
    target_msg: Message,
    session: AsyncSession,
    page: int = 0,
    *,
    edit: bool = True,
) -> bool:
    categories = await get_stock_categories(session)
    if not categories:
        return False

    stock_visible = await is_stock_visible(session)
    visible_at = await get_stock_visible_at(session)
    scheduled_short = (
        to_studio_tz(visible_at).strftime("%d.%m %H:%M")
        if visible_at is not None
        else None
    )
    scheduled_full = (
        to_studio_tz(visible_at).strftime("%d.%m.%Y %H:%M")
        if visible_at is not None
        else None
    )
    showcase_list_mode = await is_showcase_list_mode(session)
    in_stock_count = await count_in_stock_desserts(session)

    await safe_edit_or_send(
        target_msg,
        _stock_menu_text(
            stock_visible,
            scheduled_full,
            showcase_list_mode,
            in_stock_count,
        ),
        reply_markup=admin_stock_categories_kb(
            categories,
            page=page,
            stock_visible=stock_visible,
            scheduled_label=scheduled_short,
            showcase_list_mode=showcase_list_mode,
        ),
        edit=edit,
    )
    return True


def _admin_stock_picker_kb(back_cb: str, page: int = 0):
    return qty_picker_kb(
        max_qty=None,
        back_cb=back_cb,
        mode="stock",
        page=page,
        menu_text="🏠 В меню",
        menu_cb=AdminMenuCB(action="main").pack(),
        include_zero=True,
    )


async def _apply_stock_update(
    target_msg: Message,
    state: FSMContext,
    session: AsyncSession,
    dessert_id: int,
    dessert_name: str,
    qty: int,
    back_cb: str,
    *,
    edit: bool,
) -> None:
    await update_stock(session, dessert_id, qty)
    await state.clear()
    text = f"✅ {h(dessert_name)} — наличие обновлено: {format_qty(qty)}"
    markup = admin_back_kb(back_cb)
    if edit:
        await target_msg.edit_text(text, reply_markup=markup)
    else:
        await target_msg.answer(text, reply_markup=markup)


@router.callback_query(AdminMenuCB.filter(F.action == "stock"))
async def admin_stock(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    rendered = await _render_stock_menu(callback.message, session, page=0, edit=True)
    if not rendered:
        await callback.answer("Нет активных десертов", show_alert=True)
        return
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "cats_page"))
async def admin_stock_cats_page(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    rendered = await _render_stock_menu(
        callback.message, session, page=callback_data.page, edit=True,
    )
    if not rendered:
        await callback.answer("Нет активных десертов", show_alert=True)
        return
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "toggle_visibility"))
async def admin_stock_toggle_visibility(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    new_visible = await toggle_stock_visibility(session)
    notice = (
        "Наличие открыто для покупателей ✅"
        if new_visible
        else "Наличие скрыто от покупателей 🙈"
    )
    rendered = await _render_stock_menu(
        callback.message, session, page=callback_data.page, edit=True,
    )
    if not rendered:
        await callback.answer(notice, show_alert=True)
        return
    await callback.answer(notice)


@router.callback_query(AdminStockCB.filter(F.action == "toggle_showcase_mode"))
async def admin_stock_toggle_showcase_mode(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    new_list_mode = await toggle_showcase_mode(session)
    notice = (
        "Витрина переключена в режим списка 📋"
        if new_list_mode
        else "Витрина переключена в режим категорий 📂"
    )
    rendered = await _render_stock_menu(
        callback.message, session, page=callback_data.page, edit=True,
    )
    if not rendered:
        await callback.answer(notice, show_alert=True)
        return
    await callback.answer(notice)


@router.callback_query(AdminStockCB.filter(F.action == "schedule_visible"))
async def admin_stock_schedule_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="stock").pack()
    await state.set_state(ScheduleStockVisibilityStates.enter_datetime)
    await callback.message.edit_text(
        "⏰ <b>Отложенная активация видимости наличия</b>\n\n"
        "Введите дату и время (МСК), когда витрина должна автоматически открыться:\n"
        "• <code>ДД.ММ.ГГГГ ЧЧ:ММ</code> (например: <code>25.12.2026 09:00</code>)\n"
        "• или только время на сегодня: <code>ЧЧ:ММ</code> (например: <code>09:30</code>)",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(ScheduleStockVisibilityStates.enter_datetime, StateTextFilter())
async def admin_stock_schedule_save(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    back_cb = AdminMenuCB(action="stock").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Отменено.", reply_markup=admin_back_kb(back_cb))
        return

    raw = (message.text or "").strip()
    now = now_studio()
    dt_msk: Optional[datetime] = None
    try:
        dt_msk = datetime.strptime(raw, "%d.%m.%Y %H:%M").replace(tzinfo=STUDIO_TZ)
    except ValueError:
        try:
            t = datetime.strptime(raw, "%H:%M")
            dt_msk = now.replace(
                hour=t.hour, minute=t.minute, second=0, microsecond=0,
            )
        except ValueError:
            dt_msk = None

    if dt_msk is None:
        await message.answer(
            "⚠️ Неверный формат. Введите <code>ДД.ММ.ГГГГ ЧЧ:ММ</code> "
            "или <code>ЧЧ:ММ</code> (МСК):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    if dt_msk <= now:
        await message.answer(
            "⚠️ Указанное время уже прошло. Введите будущее время (МСК):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    await schedule_stock_visibility(session, dt_msk)
    await state.clear()
    await message.answer(
        f"✅ Витрина скрыта и автоматически откроется "
        f"<b>{dt_msk.strftime('%d.%m.%Y %H:%M')} (МСК)</b>.",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminStockCB.filter(F.action == "cancel_schedule_visible"))
async def admin_stock_cancel_schedule(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    await cancel_scheduled_stock_visibility(session)
    rendered = await _render_stock_menu(
        callback.message, session, page=callback_data.page, edit=True,
    )
    if not rendered:
        await callback.answer("Таймер отменён", show_alert=True)
        return
    await callback.answer("Отложенное открытие отменено 🚫")


@router.callback_query(AdminStockCB.filter(F.action == "reorder_cats"))
async def admin_stock_reorder_cats(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    categories = await get_stock_categories(session)
    if len(categories) < 2:
        await callback.answer("Недостаточно категорий для сортировки", show_alert=True)
        return
    await safe_edit_or_send(
        callback.message,
        "↕️ <b>Порядок категорий в наличии</b>\n\n"
        "Используйте ⬆️ и ⬇️ для изменения порядка (также влияет на порядок в витрине):",
        reply_markup=admin_stock_reorder_kb(categories, page=callback_data.page),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action.in_({"move_up", "move_down"})))
async def admin_stock_move_category(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    direction = "up" if callback_data.action == "move_up" else "down"
    new_idx = await move_stock_category(session, callback_data.id, direction)
    categories = await get_stock_categories(session)
    if not categories:
        await callback.answer("Категории не найдены", show_alert=True)
        return

    new_page = (
        new_idx // ITEMS_PER_PAGE
        if new_idx is not None
        else callback_data.page
    )
    await safe_edit_or_send(
        callback.message,
        "↕️ <b>Порядок категорий в наличии</b>\n\n"
        "Используйте ⬆️ и ⬇️ для изменения порядка (также влияет на порядок в витрине):",
        reply_markup=admin_stock_reorder_kb(categories, page=new_page),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "noop"))
async def admin_stock_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action.in_({"cat", "list"})))
async def admin_stock_list(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    cat_id = callback_data.cat_id or callback_data.id
    category = await get_category(session, cat_id)
    desserts = await get_desserts_by_category(session, cat_id)
    if not desserts:
        await callback.answer(
            "В этой категории нет десертов", show_alert=True,
        )
        return

    cat_name = category.name if category else "Категория"
    await callback.message.edit_text(
        f"🧁 <b>Наличие — {h(cat_name)}</b>\n\nВыберите десерт для изменения:",
        reply_markup=admin_stock_kb(
            list(desserts), cat_id=cat_id, page=callback_data.page,
        ),
    )
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "edit"))
async def admin_stock_edit(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    dessert = await get_dessert(session, callback_data.id)
    if not dessert:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    cat_id = callback_data.cat_id or dessert.category_id
    current_qty = dessert.stock.quantity if dessert.stock else 0
    back_cb = AdminStockCB(
        action="list", cat_id=cat_id, page=callback_data.page,
    ).pack()
    await state.set_state(StockUpdateStates.enter_quantity)
    await state.update_data(
        dessert_id=dessert.id,
        dessert_name=dessert.name,
        cat_id=cat_id,
        page=callback_data.page,
        back_cb=back_cb,
    )
    await callback.message.edit_text(
        f"🧁 <b>{h(dessert.name)}</b>\n"
        f"Текущее количество: {format_qty(current_qty)}\n\n"
        f"Выберите количество кнопкой или введите число вручную:",
        reply_markup=_admin_stock_picker_kb(back_cb),
    )
    await callback.answer()


@router.callback_query(
    StockUpdateStates.enter_quantity,
    QtyPickCB.filter((F.action == "page") & (F.mode == "stock")),
)
async def admin_stock_qty_page(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="stock").pack()
    await safe_edit_reply_markup(
        callback.message,
        reply_markup=_admin_stock_picker_kb(back_cb, page=callback_data.page),
    )
    await callback.answer()


@router.callback_query(
    StockUpdateStates.enter_quantity,
    QtyPickCB.filter((F.action == "pick") & (F.mode == "stock")),
)
async def admin_stock_qty_pick(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="stock").pack()
    await _apply_stock_update(
        callback.message,
        state,
        session,
        data["dessert_id"],
        data["dessert_name"],
        callback_data.qty,
        back_cb,
        edit=True,
    )
    await callback.answer("Обновлено ✅")


@router.message(StockUpdateStates.enter_quantity, StateTextFilter())
async def admin_stock_set(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="stock").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    qty = parse_qty(message.text, lo=0, hi=10_000)
    if qty is None:
        await message.answer(
            "🧁 Введите целое число от 0 до 10 000 или выберите кнопкой:",
            reply_markup=_admin_stock_picker_kb(back_cb),
        )
        return

    await _apply_stock_update(
        message,
        state,
        session,
        data["dessert_id"],
        data["dessert_name"],
        qty,
        back_cb,
        edit=False,
    )


@router.callback_query(AdminStockCB.filter(F.action == "reset_all"))
async def admin_stock_reset(
    callback: CallbackQuery,
    session: AsyncSession,
) -> None:
    await reset_all_stock(session)
    await callback.message.edit_text(
        "🔄 Наличие обнулено для всех десертов.",
        reply_markup=admin_back_kb(AdminMenuCB(action="stock").pack()),
    )
    await callback.answer("Обнулено ✅")
