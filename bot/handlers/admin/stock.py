"""Admin handlers for daily stock quantities and showcase visibility."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.admin import (
    AdminMenuCB,
    AdminStockCB,
    admin_back_kb,
    admin_stock_categories_kb,
    admin_stock_kb,
)
from bot.keyboards.cart_kb import QtyPickCB, qty_picker_kb
from bot.services.catalog_service import (
    get_category,
    get_dessert,
    get_desserts_by_category,
    get_stock_categories,
    is_stock_visible,
    reset_all_stock,
    toggle_stock_visibility,
    update_stock,
)
from bot.states.admin_states import StockUpdateStates
from bot.utils.formatting import format_qty, h
from bot.utils.telegram import safe_edit_reply_markup
from bot.utils.validation import parse_qty

router = Router()


def _stock_menu_text(stock_visible: bool) -> str:
    status_line = (
        "🟢 <b>Витрина открыта</b> — наличие видно покупателям."
        if stock_visible
        else "🔴 <b>Витрина скрыта</b> — наличие видят только админы."
    )
    return (
        f"🧁 <b>Наличие — Категории</b>\n\n"
        f"{status_line}\n\n"
        f"Выберите категорию:"
    )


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
    categories = await get_stock_categories(session)
    if not categories:
        await callback.answer("Нет активных десертов", show_alert=True)
        return

    stock_visible = await is_stock_visible(session)
    await callback.message.edit_text(
        _stock_menu_text(stock_visible),
        reply_markup=admin_stock_categories_kb(
            categories, stock_visible=stock_visible,
        ),
    )
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "cats_page"))
async def admin_stock_cats_page(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    categories = await get_stock_categories(session)
    if not categories:
        await callback.answer("Нет активных десертов", show_alert=True)
        return

    stock_visible = await is_stock_visible(session)
    await callback.message.edit_text(
        _stock_menu_text(stock_visible),
        reply_markup=admin_stock_categories_kb(
            categories, page=callback_data.page, stock_visible=stock_visible,
        ),
    )
    await callback.answer()


@router.callback_query(AdminStockCB.filter(F.action == "toggle_visibility"))
async def admin_stock_toggle_visibility(
    callback: CallbackQuery,
    callback_data: AdminStockCB,
    session: AsyncSession,
) -> None:
    new_visible = await toggle_stock_visibility(session)
    categories = await get_stock_categories(session)
    notice = (
        "Наличие открыто для покупателей ✅"
        if new_visible
        else "Наличие скрыто от покупателей 🙈"
    )
    if not categories:
        await callback.answer(notice, show_alert=True)
        return

    await callback.message.edit_text(
        _stock_menu_text(new_visible),
        reply_markup=admin_stock_categories_kb(
            categories, page=callback_data.page, stock_visible=new_visible,
        ),
    )
    await callback.answer(notice)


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
