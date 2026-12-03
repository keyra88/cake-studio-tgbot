"""Admin handlers for catalog CRUD: categories, desserts, prices, and discounts."""

from decimal import Decimal, InvalidOperation
from typing import Optional

from aiogram import F, Router
from aiogram.filters import or_f
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.handlers.admin.common import is_super_admin
from bot.keyboards.admin import (
    AdminCatCB,
    AdminDessertCB,
    AdminMenuCB,
    admin_add_dessert_categories_kb,
    admin_add_dessert_done_kb,
    admin_add_dessert_step_kb,
    admin_back_kb,
    admin_categories_kb,
    admin_category_actions_kb,
    admin_category_delete_confirm_kb,
    admin_dessert_actions_kb,
    admin_dessert_delete_confirm_kb,
    admin_desserts_kb,
    admin_discount_actions_kb,
    admin_main_kb,
)
from bot.services.catalog_service import (
    create_category,
    create_dessert,
    delete_category,
    delete_dessert,
    get_all_categories,
    get_category,
    get_category_by_name,
    get_dessert,
    get_desserts_by_category,
    set_dessert_discount,
    update_category_name,
    update_dessert_field,
)
from bot.states.admin_states import (
    AddCategoryStates,
    AddDessertStates,
    DiscountDessertStates,
    EditCategoryStates,
    EditDessertStates,
)
from bot.utils.formatting import (
    format_amount,
    format_price_html,
    format_qty,
    h,
)
from bot.utils.validation import clean_text, parse_price, validate_name

router = Router()


async def _cancel_to_admin_main(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🔧 <b>Админ-панель</b>\n\nВыберите раздел:",
        reply_markup=admin_main_kb(
            is_super_admin=is_super_admin(message.from_user.id),
        ),
    )


async def _show_categories_menu(
    target_msg: Message,
    session: AsyncSession,
    page: int = 0,
    *,
    edit: bool = True,
) -> None:
    categories = await get_all_categories(session)
    text = "📋 <b>Каталог — Категории</b>\n\nВыберите категорию:"
    markup = admin_categories_kb(list(categories), page=page)
    if edit:
        await target_msg.edit_text(text, reply_markup=markup)
    else:
        await target_msg.answer(text, reply_markup=markup)


async def _render_category_card(
    target_msg: Message,
    session: AsyncSession,
    category,
    *,
    edit: bool = True,
) -> None:
    desserts = await get_desserts_by_category(session, category.id)
    text = f"📂 <b>{h(category.name)}</b>\n\nДесертов: {len(list(desserts))}"
    markup = admin_category_actions_kb(category.id)
    if edit:
        await target_msg.edit_text(text, reply_markup=markup)
    else:
        await target_msg.answer(text, reply_markup=markup)


def _build_admin_desserts_text(cat_name: str, desserts: list) -> str:
    lines = []
    for d in desserts:
        prefix = "🔥 " if d.has_discount else "• "
        price_str = format_price_html(d.price, d.discount_price)
        lines.append(f"{prefix}<b>{h(d.name)}</b> — {price_str}")
    return f"📋 <b>{h(cat_name)} — Десерты</b>\n\n" + "\n".join(lines)


def _format_admin_dessert_card(dessert) -> str:
    stock_qty = dessert.stock.quantity if dessert.stock else 0
    price_html = format_price_html(dessert.price, dessert.discount_price)
    text = (
        f"🍰 <b>{h(dessert.name)}</b>\n\n"
        f"📂 Категория: {h(dessert.category.name)}\n"
        f"🏷️ Цена: {price_html}\n"
        f"🧁 В наличии: {format_qty(stock_qty)}\n"
    )
    if dessert.description:
        text += f"\n📝 {h(dessert.description)}"
    return text


async def _prompt_dessert_price(
    target_msg: Message,
    back_cb: str,
    *,
    edit: bool = False,
) -> None:
    text = "🏷️ Введите цену (например: 1500):"
    markup = admin_back_kb(back_cb)
    if edit:
        await target_msg.edit_text(text, reply_markup=markup)
    else:
        await target_msg.answer(text, reply_markup=markup)


async def _show_dessert_confirm(
    target_msg: Message,
    state: FSMContext,
    photo_file_id: Optional[str],
    *,
    edit: bool = False,
) -> None:
    await state.update_data(photo_file_id=photo_file_id)
    await state.set_state(AddDessertStates.confirm)

    data = await state.get_data()
    summary = (
        f"📋 <b>Подтверждение</b>\n\n"
        f"🍰 Название: {h(data['name'])}\n"
        f"🏷️ Цена: {h(data['price'])}₽\n"
    )
    if data.get("description"):
        summary += f"📝 Описание: {h(data['description'])}\n"
    if photo_file_id:
        summary += "📷 Фото: прикреплено\n"
    summary += "\nВсё верно?"

    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✅ Создать",
        callback_data="admin_dessert_confirm_create",
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data="admin_dessert_back:photo",
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    if edit:
        await target_msg.edit_text(summary, reply_markup=builder.as_markup())
    else:
        await target_msg.answer(summary, reply_markup=builder.as_markup())


@router.callback_query(AdminMenuCB.filter(F.action == "catalog"))
async def admin_catalog(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await _show_categories_menu(callback.message, session, page=0, edit=True)
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "list"))
async def admin_cat_list(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    session: AsyncSession,
) -> None:
    await _show_categories_menu(
        callback.message, session, page=callback_data.id, edit=True,
    )
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "view"))
async def admin_cat_view(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    category = await get_category(session, callback_data.id)
    if not category:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    await _render_category_card(callback.message, session, category, edit=True)
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "edit_name"))
async def admin_cat_edit_name_start(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    category = await get_category(session, callback_data.id)
    if not category:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    back_cb = AdminCatCB(action="view", id=category.id).pack()
    await state.set_state(EditCategoryStates.enter_name)
    await state.update_data(cat_id=category.id, back_cb=back_cb)
    await callback.message.edit_text(
        f"✏️ <b>{h(category.name)}</b>\n\nВведите новое название категории:",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(EditCategoryStates.enter_name, StateTextFilter())
async def admin_cat_edit_name_save(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    cat_id = data["cat_id"]
    back_cb = data.get("back_cb") or AdminCatCB(action="view", id=cat_id).pack()

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Редактирование отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    name = validate_name(message.text, min_len=1, max_len=100)
    if not name:
        await message.answer(
            "⚠️ Введите непустое название категории (до 100 символов):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    existing = await get_category_by_name(session, name)
    if existing and existing.id != cat_id:
        await message.answer(
            f"⚠️ Категория «{h(name)}» уже существует. Введите другое название:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    category = await update_category_name(session, cat_id, name)
    await state.clear()
    if not category:
        await message.answer(
            "Категория не найдена.",
            reply_markup=admin_back_kb(AdminMenuCB(action="catalog").pack()),
        )
        return

    await message.answer(
        f"✅ Название категории обновлено на «{h(category.name)}»!",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminCatCB.filter(F.action == "confirm_delete"))
async def admin_cat_confirm_delete(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    session: AsyncSession,
) -> None:
    category = await get_category(session, callback_data.id)
    if not category:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    desserts = await get_desserts_by_category(session, callback_data.id)
    count = len(list(desserts))
    extra = (
        f"\nБудут также удалены все её десерты ({format_qty(count)})."
        if count > 0
        else ""
    )
    await callback.message.edit_text(
        f"⚠️ Вы уверены, что хотите <b>полностью удалить</b> категорию «{h(category.name)}»?{extra}",
        reply_markup=admin_category_delete_confirm_kb(category.id),
    )
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "delete"))
async def admin_cat_delete(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    session: AsyncSession,
) -> None:
    deleted = await delete_category(session, callback_data.id)
    if not deleted:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    await callback.answer("Категория удалена 🗑")
    await _show_categories_menu(callback.message, session, page=0, edit=True)


@router.callback_query(AdminDessertCB.filter(F.action == "list"))
async def admin_dessert_list(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    session: AsyncSession,
) -> None:
    desserts = list(await get_desserts_by_category(session, callback_data.cat_id))
    category = await get_category(session, callback_data.cat_id)
    cat_name = category.name if category else "Категория"

    if not desserts:
        await callback.answer("В этой категории нет десертов", show_alert=True)
        return

    await callback.message.edit_text(
        _build_admin_desserts_text(cat_name, desserts),
        reply_markup=admin_desserts_kb(
            desserts, callback_data.cat_id, callback_data.page,
        ),
    )
    await callback.answer()


@router.callback_query(AdminDessertCB.filter(F.action == "view"))
async def admin_dessert_view(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    dessert = await get_dessert(session, callback_data.id)
    if not dessert:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    await callback.message.edit_text(
        _format_admin_dessert_card(dessert),
        reply_markup=admin_dessert_actions_kb(dessert.id, callback_data.cat_id),
    )
    await callback.answer()


@router.callback_query(AdminDessertCB.filter(F.action == "confirm_delete"))
async def admin_dessert_confirm_delete(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    session: AsyncSession,
) -> None:
    dessert = await get_dessert(session, callback_data.id)
    if not dessert:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    await callback.message.edit_text(
        f"⚠️ Вы уверены, что хотите <b>полностью удалить</b> десерт «{h(dessert.name)}»?",
        reply_markup=admin_dessert_delete_confirm_kb(
            dessert.id, callback_data.cat_id,
        ),
    )
    await callback.answer()


@router.callback_query(AdminDessertCB.filter(F.action == "delete"))
async def admin_dessert_delete(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    session: AsyncSession,
) -> None:
    deleted = await delete_dessert(session, callback_data.id)
    if not deleted:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    await callback.answer("Десерт удалён 🗑")
    desserts = list(await get_desserts_by_category(session, callback_data.cat_id))
    category = await get_category(session, callback_data.cat_id)
    cat_name = category.name if category else "Категория"

    if desserts:
        await callback.message.edit_text(
            _build_admin_desserts_text(cat_name, desserts),
            reply_markup=admin_desserts_kb(
                desserts, callback_data.cat_id, callback_data.page,
            ),
        )
        return

    if category:
        await _render_category_card(callback.message, session, category, edit=True)
        return

    await _show_categories_menu(callback.message, session, page=0, edit=True)


@router.callback_query(
    AdminDessertCB.filter(
        F.action.in_({"edit_name", "edit_desc", "edit_price", "edit_photo"}),
    ),
)
async def admin_dessert_edit_start(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    state: FSMContext,
) -> None:
    field_map = {
        "edit_name": ("name", "Введите новое название:"),
        "edit_desc": ("description", "Введите новое описание:"),
        "edit_price": ("price", "Введите новую цену (число):"),
        "edit_photo": ("photo_file_id", "Отправьте новое фото:"),
    }
    field, prompt = field_map[callback_data.action]
    back_cb = AdminDessertCB(
        action="view", id=callback_data.id, cat_id=callback_data.cat_id,
    ).pack()

    await state.set_state(EditDessertStates.enter_value)
    await state.update_data(
        dessert_id=callback_data.id,
        cat_id=callback_data.cat_id,
        edit_field=field,
        back_cb=back_cb,
    )
    await callback.message.edit_text(
        f"✏️ {prompt}",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(
    EditDessertStates.enter_value,
    or_f(F.photo, StateTextFilter()),
)
async def admin_dessert_edit_value(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminDessertCB(
        action="view", id=data["dessert_id"], cat_id=data["cat_id"],
    ).pack()

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Редактирование отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    field = data["edit_field"]

    if field == "photo_file_id":
        if not message.photo:
            await message.answer(
                "📷 Пожалуйста, отправьте фото.",
                reply_markup=admin_back_kb(back_cb),
            )
            return
        value = message.photo[-1].file_id
    elif field == "price":
        value = parse_price(message.text)
        if value is None:
            await message.answer(
                "🏷️ Введите корректную цену (от 0.01 до 1 000 000 ₽).",
                reply_markup=admin_back_kb(back_cb),
            )
            return
    elif field == "name":
        value = validate_name(message.text, min_len=1, max_len=150)
        if not value:
            await message.answer(
                "⚠️ Введите непустое название десерта (до 150 символов).",
                reply_markup=admin_back_kb(back_cb),
            )
            return
    else:
        raw_desc = (message.text or "").strip()
        if not raw_desc:
            value = None
        else:
            value = clean_text(raw_desc, max_len=800)
            if value is None:
                await message.answer(
                    "⚠️ Описание слишком длинное (максимум 800 символов).",
                    reply_markup=admin_back_kb(back_cb),
                )
                return

    await update_dessert_field(session, data["dessert_id"], field, value)
    await state.clear()

    field_labels = {
        "name": "Название",
        "description": "Описание",
        "price": "Цена",
        "photo_file_id": "Фото",
    }
    await message.answer(
        f"✅ {field_labels.get(field, field)} обновлено!",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminDessertCB.filter(F.action == "edit_discount"))
async def admin_dessert_discount_start(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    dessert = await get_dessert(session, callback_data.id)
    if not dessert:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    await state.set_state(DiscountDessertStates.enter_discount)
    await state.update_data(
        dessert_id=dessert.id,
        cat_id=callback_data.cat_id,
    )
    current_info = (
        f"Текущая скидка: {format_price_html(dessert.price, dessert.discount_price)}\n\n"
        if dessert.has_discount
        else f"Текущая цена: <b>{format_amount(dessert.price)}₽</b>\n\n"
    )
    await callback.message.edit_text(
        f"⚡️ <b>Скидка — {h(dessert.name)}</b>\n\n"
        f"{current_info}"
        f"Введите новую цену со скидкой (меньше {format_amount(dessert.price)}₽) "
        f"или процент скидки (например: <code>20%</code>).\n"
        f"Чтобы убрать скидку, введите <code>0</code> или нажмите кнопку ниже:",
        reply_markup=admin_discount_actions_kb(
            dessert.id, callback_data.cat_id, dessert.has_discount,
        ),
    )
    await callback.answer()


@router.callback_query(AdminDessertCB.filter(F.action == "clear_discount"))
async def admin_dessert_clear_discount(
    callback: CallbackQuery,
    callback_data: AdminDessertCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    dessert = await set_dessert_discount(session, callback_data.id, None)
    if not dessert:
        await callback.answer("Десерт не найден", show_alert=True)
        return

    dessert = await get_dessert(session, callback_data.id)
    await callback.answer("Скидка удалена ✅")
    await callback.message.edit_text(
        _format_admin_dessert_card(dessert),
        reply_markup=admin_dessert_actions_kb(dessert.id, callback_data.cat_id),
    )


@router.message(DiscountDessertStates.enter_discount, StateTextFilter())
async def admin_dessert_discount_value(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = AdminDessertCB(
        action="view", id=data["dessert_id"], cat_id=data["cat_id"],
    ).pack()

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    dessert = await get_dessert(session, data["dessert_id"])
    if not dessert:
        await state.clear()
        await message.answer(
            "Десерт не найден.",
            reply_markup=admin_back_kb(AdminMenuCB(action="catalog").pack()),
        )
        return

    raw = (message.text or "").strip().replace(",", ".")
    if raw == "0":
        await set_dessert_discount(session, dessert.id, None)
        await state.clear()
        await message.answer(
            f"✅ Скидка для «{h(dessert.name)}» удалена.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    try:
        if raw.endswith("%"):
            pct = Decimal(raw[:-1].strip())
            if not pct.is_finite() or pct <= 0 or pct >= 100:
                raise ValueError
            new_price = (
                dessert.price * (Decimal("100") - pct) / Decimal("100")
            ).quantize(Decimal("0.01"))
        else:
            parsed = parse_price(raw)
            if parsed is None:
                raise ValueError
            new_price = parsed

        if new_price <= 0 or new_price >= dessert.price:
            raise ValueError
    except (InvalidOperation, ValueError):
        await message.answer(
            f"⚠️ Введите цену больше 0 и меньше {format_amount(dessert.price)}₽, "
            f"процент от 1% до 99% (например: <code>20%</code>), "
            f"или <code>0</code> для отмены скидки.",
            reply_markup=admin_discount_actions_kb(
                dessert.id, data["cat_id"], dessert.has_discount,
            ),
        )
        return

    await set_dessert_discount(session, dessert.id, new_price)
    await state.clear()
    await message.answer(
        f"✅ Скидка для «{h(dessert.name)}» установлена: "
        f"{format_price_html(dessert.price, new_price)}",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminMenuCB.filter(F.action == "add_category"))
async def admin_add_category_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="main").pack()
    await state.set_state(AddCategoryStates.enter_name)
    await state.update_data(back_cb=back_cb)
    await callback.message.edit_text(
        "📂 Введите название новой категории:",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "add_from_catalog"))
async def admin_add_category_from_catalog(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="catalog").pack()
    await state.set_state(AddCategoryStates.enter_name)
    await state.update_data(back_cb=back_cb)
    await callback.message.edit_text(
        "📂 Введите название новой категории:",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(AddCategoryStates.enter_name, StateTextFilter())
async def admin_add_category_name(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()

    if message.text == "❌ Отмена":
        await _cancel_to_admin_main(message, state)
        return

    name = validate_name(message.text, min_len=1, max_len=100)
    if not name:
        await message.answer(
            "⚠️ Введите непустое название категории (до 100 символов):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    existing = await get_category_by_name(session, name)
    if existing:
        await message.answer(
            f"⚠️ Категория «{h(name)}» уже существует. Введите другое название:",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    category = await create_category(session, name)
    await state.set_state(AddCategoryStates.enter_name)
    await state.update_data(back_cb=back_cb)
    await message.answer(
        f"✅ Категория «{h(category.name)}» создана!\n\n"
        f"Введите название следующей категории или нажмите «Назад»:",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminMenuCB.filter(F.action == "add_dessert"))
async def admin_add_dessert_start(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    categories = await get_all_categories(session)
    if not categories:
        await callback.answer(
            "Сначала создайте хотя бы одну категорию!", show_alert=True,
        )
        return

    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    await state.set_state(AddDessertStates.select_category)
    await state.update_data(back_cb=back_cb)
    await callback.message.edit_text(
        "➕ <b>Добавление десерта</b>\n\nВыберите категорию:",
        reply_markup=admin_add_dessert_categories_kb(
            list(categories), back_cb,
        ),
    )
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "add_dessert_here"))
async def admin_add_dessert_here(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    state: FSMContext,
) -> None:
    back_cb = AdminCatCB(action="view", id=callback_data.id).pack()
    await state.set_state(AddDessertStates.enter_name)
    await state.update_data(category_id=callback_data.id, back_cb=back_cb)
    await callback.message.edit_text(
        "✏️ Введите название десерта:",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.callback_query(AdminCatCB.filter(F.action == "add_another_dessert"))
async def admin_add_another_dessert(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    await state.set_state(AddDessertStates.enter_name)
    await state.update_data(category_id=callback_data.id, back_cb=back_cb)
    await callback.message.edit_text(
        "✏️ Введите название десерта:",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.callback_query(
    AddDessertStates.select_category,
    AdminCatCB.filter(F.action == "select_for_dessert"),
)
async def admin_add_dessert_category(
    callback: CallbackQuery,
    callback_data: AdminCatCB,
    state: FSMContext,
) -> None:
    await state.update_data(category_id=callback_data.id)
    await state.set_state(AddDessertStates.enter_name)
    await callback.message.edit_text(
        "✏️ Введите название десерта:",
        reply_markup=admin_back_kb(AdminMenuCB(action="add_dessert").pack()),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("admin_dessert_back:"))
async def admin_add_dessert_step_back(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    step = callback.data.split(":", 1)[1]
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    if step == "name":
        await state.set_state(AddDessertStates.enter_name)
        name_back = (
            back_cb
            if back_cb.startswith("ac:view:")
            else AdminMenuCB(action="add_dessert").pack()
        )
        await callback.message.edit_text(
            "✏️ Введите название десерта:",
            reply_markup=admin_back_kb(name_back),
        )
    elif step == "desc":
        await state.set_state(AddDessertStates.enter_description)
        await callback.message.edit_text(
            "📝 Введите описание десерта (или нажмите «Пропустить»):",
            reply_markup=admin_add_dessert_step_kb(
                back_cb="admin_dessert_back:name",
                skip_cb="admin_dessert_skip_desc",
            ),
        )
    elif step == "price":
        await state.set_state(AddDessertStates.enter_price)
        await _prompt_dessert_price(
            callback.message, "admin_dessert_back:desc", edit=True,
        )
    elif step == "photo":
        await state.set_state(AddDessertStates.upload_photo)
        await callback.message.edit_text(
            "📷 Отправьте фото десерта (или нажмите «Пропустить»):",
            reply_markup=admin_add_dessert_step_kb(
                back_cb="admin_dessert_back:price",
                skip_cb="admin_dessert_skip_photo",
            ),
        )
    await callback.answer()


@router.message(AddDessertStates.enter_name, StateTextFilter())
async def admin_add_dessert_name(
    message: Message,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    if message.text == "❌ Отмена":
        await _cancel_to_admin_main(message, state)
        return

    name = validate_name(message.text, min_len=1, max_len=150)
    if not name:
        await message.answer(
            "⚠️ Введите название десерта (до 150 символов):",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    await state.update_data(name=name)
    await state.set_state(AddDessertStates.enter_description)
    await message.answer(
        "📝 Введите описание десерта (или нажмите «Пропустить»):",
        reply_markup=admin_add_dessert_step_kb(
            back_cb="admin_dessert_back:name",
            skip_cb="admin_dessert_skip_desc",
        ),
    )


@router.callback_query(
    AddDessertStates.enter_description,
    F.data == "admin_dessert_skip_desc",
)
async def admin_add_dessert_skip_desc(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.update_data(description=None)
    await state.set_state(AddDessertStates.enter_price)
    await _prompt_dessert_price(
        callback.message, "admin_dessert_back:desc", edit=True,
    )
    await callback.answer()


@router.message(AddDessertStates.enter_description, StateTextFilter())
async def admin_add_dessert_desc(
    message: Message,
    state: FSMContext,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_to_admin_main(message, state)
        return

    if message.text == "⏭ Пропустить":
        desc = None
    else:
        desc = clean_text(message.text, max_len=800)
        if desc is None:
            await message.answer(
                "⚠️ Введите описание (до 800 символов) или нажмите «Пропустить».",
                reply_markup=admin_add_dessert_step_kb(
                    back_cb="admin_dessert_back:name",
                    skip_cb="admin_dessert_skip_desc",
                ),
            )
            return
    await state.update_data(description=desc)
    await state.set_state(AddDessertStates.enter_price)
    await _prompt_dessert_price(message, "admin_dessert_back:desc", edit=False)


@router.message(AddDessertStates.enter_price, StateTextFilter())
async def admin_add_dessert_price(
    message: Message,
    state: FSMContext,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_to_admin_main(message, state)
        return

    price = parse_price(message.text)
    if price is None:
        await message.answer(
            "🏷️ Введите корректную цену (от 0.01 до 1 000 000 ₽).",
            reply_markup=admin_back_kb("admin_dessert_back:desc"),
        )
        return

    await state.update_data(price=str(price))
    await state.set_state(AddDessertStates.upload_photo)
    await message.answer(
        "📷 Отправьте фото десерта (или нажмите «Пропустить»):",
        reply_markup=admin_add_dessert_step_kb(
            back_cb="admin_dessert_back:price",
            skip_cb="admin_dessert_skip_photo",
        ),
    )


@router.callback_query(
    AddDessertStates.upload_photo,
    F.data == "admin_dessert_skip_photo",
)
async def admin_add_dessert_skip_photo(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await _show_dessert_confirm(callback.message, state, None, edit=True)
    await callback.answer()


@router.message(
    AddDessertStates.upload_photo,
    or_f(F.photo, StateTextFilter()),
)
async def admin_add_dessert_photo(
    message: Message,
    state: FSMContext,
) -> None:
    if message.text == "❌ Отмена":
        await _cancel_to_admin_main(message, state)
        return

    if message.text == "⏭ Пропустить":
        photo_file_id = None
    elif message.photo:
        photo_file_id = message.photo[-1].file_id
    else:
        await message.answer(
            "📷 Отправьте фото или нажмите «Пропустить».",
            reply_markup=admin_add_dessert_step_kb(
                back_cb="admin_dessert_back:price",
                skip_cb="admin_dessert_skip_photo",
            ),
        )
        return

    await _show_dessert_confirm(message, state, photo_file_id, edit=False)


@router.callback_query(
    AddDessertStates.confirm,
    F.data == "admin_dessert_confirm_create",
)
async def admin_add_dessert_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    dessert = await create_dessert(
        session=session,
        category_id=data["category_id"],
        name=data["name"],
        description=data.get("description"),
        price=Decimal(data["price"]),
        photo_file_id=data.get("photo_file_id"),
    )
    await state.set_state(None)
    await state.update_data(back_cb=back_cb)
    await callback.message.edit_text(
        f"✅ Десерт «{h(dessert.name)}» создан! (ID: {dessert.id})\n\n"
        f"Вы можете продолжить добавление или вернуться назад:",
        reply_markup=admin_add_dessert_done_kb(dessert.category_id, back_cb),
    )
    await callback.answer()


@router.callback_query(
    AddDessertStates.confirm,
    F.data == "admin_dessert_cancel_create",
)
async def admin_add_dessert_cancel(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    back_cb = data.get("back_cb") or AdminMenuCB(action="main").pack()
    await state.clear()
    if back_cb.startswith("ac:view:"):
        cat_id = int(back_cb.split(":")[2])
        category = await get_category(session, cat_id)
        if category:
            await _render_category_card(
                callback.message, session, category, edit=True,
            )
            await callback.answer("Отменено")
            return

    await callback.message.edit_text(
        "🔧 <b>Админ-панель</b>\n\nВыберите раздел:",
        reply_markup=admin_main_kb(
            is_super_admin=is_super_admin(callback.from_user.id),
        ),
    )
    await callback.answer("Отменено")
