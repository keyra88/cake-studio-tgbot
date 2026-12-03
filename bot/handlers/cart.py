"""Cart handlers: view cart, add/remove items, and update item quantities."""

from decimal import Decimal
from typing import Optional

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.cart_kb import (
    CartCB,
    QtyPickCB,
    added_to_cart_kb,
    cart_empty_kb,
    cart_view_kb,
    qty_picker_kb,
)
from bot.keyboards.common_kb import main_menu_kb
from bot.keyboards.customer_kb import (
    DessertCB,
    categories_kb,
    customer_nav_kb,
)
from bot.services.cart_service import CartService
from bot.services.catalog_service import (
    get_categories_with_stock,
    get_dessert,
    get_desserts_by_ids,
    is_stock_visible,
)
from bot.services.reservation_service import release_user_reservations
from bot.services.user_service import is_user_admin
from bot.states.customer_states import BookingStates, EditCartQuantityStates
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
    safe_edit_reply_markup,
)

router = Router()


def format_cart_item_line(item: dict) -> str:
    qty = item["quantity"]
    unit_price = Decimal(item["price"])
    orig_raw = item.get("original_price")
    orig_price = Decimal(orig_raw) if orig_raw is not None else None
    return format_order_item_line(
        name=item["name"],
        quantity=qty,
        unit_price=unit_price,
        category_name=item.get("category_name"),
        original_unit_price=orig_price,
    )


def build_cart_text(items: list[dict], total: Decimal) -> str:
    """Build the cart display text."""
    lines = [format_cart_item_line(item) for item in items]
    return (
        "🛒 <b>Ваша корзина</b>\n\n"
        + "\n".join(lines)
        + f"\n\nИтого: <b>{format_amount(total)}₽</b>"
    )


async def sync_cart_with_db(
    cart_svc: CartService,
    session: AsyncSession,
    user_id: int,
) -> list[dict]:
    items = await cart_svc.get_cart(user_id)
    if not items:
        return []
    desserts_by_id = await get_desserts_by_ids(
        session, [item["dessert_id"] for item in items],
    )
    updates: dict[int, dict] = {}
    for item in items:
        dessert = desserts_by_id.get(item["dessert_id"])
        if dessert is None:
            await cart_svc.remove_item(user_id, item["dessert_id"])
        else:
            updates[dessert.id] = {
                "name": dessert.name,
                "price": str(dessert.effective_price),
                "original_price": (
                    str(dessert.price) if dessert.has_discount else None
                ),
                "category_name": (
                    dessert.category.name if dessert.category else None
                ),
            }
    if updates:
        return await cart_svc.sync_items(user_id, updates)
    return await cart_svc.get_cart(user_id)


async def send_cart_message(
    message: Message,
    redis: Redis,
    user_id: int,
    *,
    session: AsyncSession | None = None,
    edit: bool = False,
) -> None:
    """Display the current cart contents or empty-cart prompt."""
    cart_svc = CartService(redis)
    if session is not None:
        items = await sync_cart_with_db(cart_svc, session, user_id)
    else:
        items = await cart_svc.get_cart(user_id)
    if not items:
        text = "🛒 Ваша корзина пуста."
        markup = cart_empty_kb()
    else:
        total = await cart_svc.get_total(user_id)
        text = build_cart_text(items, total)
        markup = cart_view_kb(items)

    await safe_edit_or_send(message, text, reply_markup=markup, edit=edit)


@router.message(F.text == "🛒 Корзина")
async def show_cart(
    message: Message, state: FSMContext, redis: Redis, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await send_cart_message(
        message, redis, message.from_user.id, session=session,
    )


@router.callback_query(CartCB.filter(F.action == "view"))
async def cart_view_cb(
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


@router.callback_query(CartCB.filter(F.action == "remove"))
async def cart_remove(
    callback: CallbackQuery,
    callback_data: CartCB,
    redis: Redis,
    session: AsyncSession,
) -> None:
    cart_svc = CartService(redis)
    await cart_svc.remove_item(callback.from_user.id, callback_data.dessert_id)
    await callback.answer("✅ Удалено из корзины")
    await send_cart_message(
        callback.message, redis, callback.from_user.id,
        session=session, edit=True,
    )


@router.callback_query(CartCB.filter(F.action == "clear"))
async def cart_clear(callback: CallbackQuery, redis: Redis) -> None:
    cart_svc = CartService(redis)
    await cart_svc.clear_cart(callback.from_user.id)
    await callback.message.edit_text(
        "🛒 Корзина очищена.",
        reply_markup=cart_empty_kb(),
    )
    await callback.answer("Корзина очищена ✅")


@router.callback_query(CartCB.filter(F.action == "edit_qty"))
async def cart_edit_qty_start(
    callback: CallbackQuery,
    callback_data: CartCB,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await is_stock_visible(session):
        await callback.answer(
            "Витрина сейчас обновляется. Изменение количества временно недоступно 😔",
            show_alert=True,
        )
        return

    cart_svc = CartService(redis)
    items = await cart_svc.get_cart(callback.from_user.id)
    item = next(
        (i for i in items if i["dessert_id"] == callback_data.dessert_id),
        None,
    )
    if not item:
        await callback.answer("Позиция не найдена в корзине", show_alert=True)
        return

    dessert = await get_dessert(session, callback_data.dessert_id)
    max_qty = dessert.stock.quantity if dessert and dessert.stock else 0

    await state.set_state(EditCartQuantityStates.enter_quantity)
    await state.update_data(
        edit_dessert_id=callback_data.dessert_id,
        edit_dessert_name=item["name"],
        edit_dessert_price=item["price"],
        edit_max_qty=max_qty,
        edit_current_qty=item["quantity"],
    )

    await callback.message.edit_text(
        f"✏️ <b>{h(item['name'])}</b>\n"
        f"Текущее количество: {format_qty(item['quantity'])}\n"
        f"В наличии: {format_qty(max_qty)}\n\n"
        f"Выберите количество кнопкой или введите число вручную (от 0 до {max_qty}):",
        reply_markup=qty_picker_kb(
            max_qty,
            CartCB(action="view").pack(),
            mode="edit",
        ),
    )
    await callback.answer()


async def _apply_cart_edit_qty(
    user_id: int,
    target_msg: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
    qty: int,
    *,
    edit: bool,
) -> Optional[str]:
    cart_svc = CartService(redis)
    data = await state.get_data()
    dessert_id = data["edit_dessert_id"]
    dessert = await get_dessert(session, dessert_id) if qty > 0 else None
    max_qty = dessert.stock.quantity if dessert and dessert.stock else 0

    if qty > 0 and not await is_stock_visible(session):
        await state.clear()
        return "Витрина сейчас обновляется. Изменение количества недоступно 😔"

    if qty < 0 or (qty > 0 and qty > max_qty):
        if edit:
            return f"Доступно не более {format_qty(max_qty)}"
        await target_msg.answer(
            f"⚠️ Введите число от 0 до {max_qty}.",
            reply_markup=qty_picker_kb(
                max_qty,
                CartCB(action="view").pack(),
                mode="edit",
            ),
        )
        return None

    if qty == 0:
        await cart_svc.remove_item(user_id, dessert_id)
        notice = f"🗑 {data['edit_dessert_name']} удалено из корзины."
        plain_notice = f"🗑 {h(data['edit_dessert_name'])} удалено из корзины."
    else:
        await cart_svc.update_item_quantity(user_id, dessert_id, qty)
        notice = f"✅ {data['edit_dessert_name']} — {format_qty(qty)}"
        plain_notice = f"✅ {h(data['edit_dessert_name'])} — {format_qty(qty)}"

    await state.clear()
    if edit:
        await send_cart_message(
            target_msg, redis, user_id, session=session, edit=True,
        )
        return notice

    is_admin = await is_user_admin(session, user_id)
    await target_msg.answer(
        plain_notice,
        reply_markup=main_menu_kb(is_admin=is_admin),
    )
    await send_cart_message(
        target_msg, redis, user_id, session=session,
    )
    return None


@router.callback_query(
    EditCartQuantityStates.enter_quantity,
    QtyPickCB.filter((F.action == "page") & (F.mode == "edit")),
)
async def cart_edit_qty_page(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if not await is_stock_visible(session):
        await state.clear()
        await callback.answer(
            "Витрина сейчас обновляется. Изменение количества недоступно 😔",
            show_alert=True,
        )
        return
    data = await state.get_data()
    dessert = await get_dessert(session, data["edit_dessert_id"])
    max_qty = dessert.stock.quantity if dessert and dessert.stock else 0
    await state.update_data(edit_max_qty=max_qty)
    await safe_edit_reply_markup(
        callback.message,
        reply_markup=qty_picker_kb(
            max_qty,
            CartCB(action="view").pack(),
            mode="edit",
            page=callback_data.page,
        ),
    )
    await callback.answer()


@router.callback_query(
    EditCartQuantityStates.enter_quantity,
    QtyPickCB.filter((F.action == "pick") & (F.mode == "edit")),
)
async def cart_edit_qty_pick(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    notice = await _apply_cart_edit_qty(
        callback.from_user.id,
        callback.message,
        state,
        redis,
        session,
        callback_data.qty,
        edit=True,
    )
    if notice and callback_data.qty > 0 and not await is_stock_visible(session):
        await send_cart_message(
            callback.message, redis, callback.from_user.id,
            session=session, edit=True,
        )
        await callback.answer(notice, show_alert=True)
        return
    await callback.answer(notice or "")


@router.message(
    EditCartQuantityStates.enter_quantity,
    StateTextFilter(),
)
async def cart_edit_qty_value(
    message: Message, state: FSMContext, redis: Redis, session: AsyncSession,
) -> None:
    is_admin = await is_user_admin(session, message.from_user.id)

    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        await send_cart_message(
            message, redis, message.from_user.id, session=session,
        )
        return

    data = await state.get_data()
    max_qty = data.get("edit_max_qty", 0)
    try:
        qty = int((message.text or "").strip())
    except (ValueError, TypeError):
        await message.answer(
            f"⚠️ Введите число от 0 до {max_qty}.",
            reply_markup=qty_picker_kb(
                max_qty,
                CartCB(action="view").pack(),
                mode="edit",
            ),
        )
        return

    notice = await _apply_cart_edit_qty(
        message.from_user.id,
        message,
        state,
        redis,
        session,
        qty,
        edit=False,
    )
    if notice:
        await message.answer(
            notice, reply_markup=main_menu_kb(is_admin=is_admin),
        )


@router.callback_query(DessertCB.filter(F.action == "add_to_cart"))
async def add_to_cart_start(
    callback: CallbackQuery,
    callback_data: DessertCB,
    state: FSMContext,
    session: AsyncSession,
    redis: Redis,
) -> None:
    await release_user_reservations(session, callback.from_user.id)
    if not await is_stock_visible(session):
        await callback.answer(
            "Витрина сейчас обновляется. Загляните позже! 😔",
            show_alert=True,
        )
        return
    dessert = await get_dessert(session, callback_data.id)
    if not dessert or not dessert.stock or dessert.stock.quantity < 1:
        await callback.answer(
            "К сожалению, этот десерт закончился 😔", show_alert=True,
        )
        return

    cart_svc = CartService(redis)
    cart_items = await cart_svc.get_cart(callback.from_user.id)
    in_cart_qty = sum(
        item["quantity"]
        for item in cart_items
        if item["dessert_id"] == dessert.id
    )
    remaining_qty = dessert.stock.quantity - in_cart_qty
    if remaining_qty <= 0:
        await callback.answer(
            f"В корзине уже максимальное количество ({format_qty(in_cart_qty)}) из наличия.",
            show_alert=True,
        )
        return

    await state.set_state(BookingStates.enter_quantity)
    await state.update_data(
        dessert_id=dessert.id,
        dessert_name=dessert.name,
        dessert_category_name=(
            dessert.category.name if dessert.category else None
        ),
        dessert_price=str(dessert.effective_price),
        dessert_original_price=(
            str(dessert.price) if dessert.has_discount else None
        ),
        max_qty=remaining_qty,
        in_cart_qty=in_cart_qty,
        cat_id=callback_data.cat_id,
        page=callback_data.page,
    )

    back_cb = DessertCB(
        action="view",
        id=dessert.id,
        cat_id=callback_data.cat_id,
        page=callback_data.page,
    ).pack()
    await safe_delete_message(callback.message)
    price_html = format_price_html(dessert.price, dessert.discount_price)
    in_cart_line = (
        f"🛒 В корзине уже: <b>{format_qty(in_cart_qty)}</b> "
        f"(доступно ещё: {format_qty(remaining_qty)})\n"
        if in_cart_qty > 0
        else ""
    )
    await callback.message.answer(
        f"🛒 Добавление в корзину: <b>{h(dessert.name)}</b>\n"
        f"🏷️ Цена: {price_html} за{NBSP}шт.\n"
        f"🧁 В наличии: {format_qty(dessert.stock.quantity)}\n"
        f"{in_cart_line}\n"
        f"Выберите количество кнопкой или введите число вручную (от 1 до {remaining_qty}):",
        reply_markup=qty_picker_kb(remaining_qty, back_cb, mode="add"),
    )
    await callback.answer()


async def _apply_add_to_cart(
    user_id: int,
    target_msg: Message,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
    qty: int,
    *,
    edit: bool,
) -> Optional[str]:
    is_admin = await is_user_admin(session, user_id)
    data = await state.get_data()
    if not await is_stock_visible(session):
        await state.clear()
        msg = "😔 Витрина сейчас обновляется администратором. Загляните позже!"
        await safe_edit_or_send(
            target_msg,
            msg,
            reply_markup=None if edit else main_menu_kb(is_admin=is_admin),
            edit=edit,
        )
        return "Витрина обновляется 😔" if edit else None

    dessert = await get_dessert(session, data["dessert_id"])
    stock_qty = dessert.stock.quantity if dessert and dessert.stock else 0

    cart_svc = CartService(redis)
    cart_items = await cart_svc.get_cart(user_id)
    in_cart_qty = sum(
        item["quantity"]
        for item in cart_items
        if item["dessert_id"] == data["dessert_id"]
    )
    remaining_qty = stock_qty - in_cart_qty

    if remaining_qty <= 0:
        await state.clear()
        msg = f"😔 В корзине уже максимальное доступное количество ({format_qty(in_cart_qty)})."
        markup = (
            added_to_cart_kb(
                DessertCB(
                    action="list_page",
                    cat_id=data.get("cat_id", 0),
                    page=data.get("page", 0),
                ).pack(),
            )
            if edit
            else main_menu_kb(is_admin=is_admin)
        )
        await safe_edit_or_send(target_msg, msg, reply_markup=markup, edit=edit)
        return "Доступный остаток уже в корзине" if edit else None

    if qty < 1 or qty > remaining_qty:
        back_cb = DessertCB(
            action="view",
            id=data["dessert_id"],
            cat_id=data.get("cat_id", 0),
            page=data.get("page", 0),
        ).pack()
        if edit:
            await safe_edit_reply_markup(
                target_msg,
                reply_markup=qty_picker_kb(remaining_qty, back_cb, mode="add"),
            )
            return f"Доступно только {format_qty(remaining_qty)}"
        await target_msg.answer(
            f"⚠️ Введите число от 1 до {remaining_qty} или выберите кнопкой:",
            reply_markup=qty_picker_kb(remaining_qty, back_cb, mode="add"),
        )
        return None

    await cart_svc.add_item(
        user_id=user_id,
        dessert_id=data["dessert_id"],
        quantity=qty,
        name=data["dessert_name"],
        price=str(dessert.effective_price) if dessert else data["dessert_price"],
        original_price=(
            str(dessert.price)
            if dessert and dessert.has_discount
            else (None if dessert else data.get("dessert_original_price"))
        ),
        category_name=(
            dessert.category.name
            if dessert and dessert.category
            else data.get("dessert_category_name")
        ),
    )
    await state.clear()
    new_total_qty = in_cart_qty + qty
    if in_cart_qty > 0:
        text = (
            f"✅ <b>{h(data['dessert_name'])}</b>: добавлено {format_qty(qty)} "
            f"(всего в корзине: {format_qty(new_total_qty)})!"
        )
    else:
        text = f"✅ <b>{h(data['dessert_name'])}</b> ×{NBSP}{qty} добавлено в корзину!"
    back_cb = DessertCB(
        action="list_page",
        cat_id=data.get("cat_id", 0),
        page=data.get("page", 0),
    ).pack()
    await safe_edit_or_send(
        target_msg,
        text,
        reply_markup=added_to_cart_kb(back_cb),
        edit=edit,
    )
    return "Добавлено в корзину ✅" if edit else None


@router.callback_query(
    BookingStates.enter_quantity,
    QtyPickCB.filter((F.action == "page") & (F.mode == "add")),
)
async def add_to_cart_page(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    if not await is_stock_visible(session):
        await state.clear()
        await callback.answer(
            "Витрина сейчас обновляется. Загляните позже! 😔",
            show_alert=True,
        )
        return
    data = await state.get_data()
    dessert = await get_dessert(session, data["dessert_id"])
    stock_qty = dessert.stock.quantity if dessert and dessert.stock else 0
    cart_svc = CartService(redis)
    cart_items = await cart_svc.get_cart(callback.from_user.id)
    in_cart_qty = sum(
        item["quantity"]
        for item in cart_items
        if item["dessert_id"] == data["dessert_id"]
    )
    remaining_qty = max(0, stock_qty - in_cart_qty)
    await state.update_data(max_qty=remaining_qty)
    back_cb = DessertCB(
        action="view",
        id=data["dessert_id"],
        cat_id=data.get("cat_id", 0),
        page=data.get("page", 0),
    ).pack()
    await safe_edit_reply_markup(
        callback.message,
        reply_markup=qty_picker_kb(
            remaining_qty,
            back_cb,
            mode="add",
            page=callback_data.page,
        ),
    )
    await callback.answer()


@router.callback_query(
    BookingStates.enter_quantity,
    QtyPickCB.filter((F.action == "pick") & (F.mode == "add")),
)
async def add_to_cart_pick(
    callback: CallbackQuery,
    callback_data: QtyPickCB,
    state: FSMContext,
    redis: Redis,
    session: AsyncSession,
) -> None:
    notice = await _apply_add_to_cart(
        callback.from_user.id,
        callback.message,
        state,
        redis,
        session,
        callback_data.qty,
        edit=True,
    )
    await callback.answer(notice or "")


@router.message(
    BookingStates.enter_quantity,
    StateTextFilter(),
)
async def add_to_cart_quantity(
    message: Message, state: FSMContext, redis: Redis, session: AsyncSession,
) -> None:
    is_admin = await is_user_admin(session, message.from_user.id)
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        return

    data = await state.get_data()
    try:
        qty = int((message.text or "").strip())
    except (ValueError, TypeError):
        max_qty = data.get("max_qty", 1)
        back_cb = DessertCB(
            action="view",
            id=data["dessert_id"],
            cat_id=data.get("cat_id", 0),
            page=data.get("page", 0),
        ).pack()
        await message.answer(
            f"⚠️ Введите число от 1 до {max_qty} или выберите кнопкой:",
            reply_markup=qty_picker_kb(max_qty, back_cb, mode="add"),
        )
        return

    await _apply_add_to_cart(
        message.from_user.id,
        message,
        state,
        redis,
        session,
        qty,
        edit=False,
    )


@router.callback_query(F.data == "go_to_showcase")
async def go_to_showcase_cb(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, callback.from_user.id)
    categories = await get_categories_with_stock(session)
    if not categories:
        await callback.message.edit_text(
            "😔 Пока нет доступных категорий. Загляните позже!",
            reply_markup=customer_nav_kb("crt:view"),
        )
        await callback.answer()
        return
    await callback.message.edit_text(
        "🍰 <b>Витрина дня</b>\n\nВыберите категорию:",
        reply_markup=categories_kb(list(categories)),
    )
    await callback.answer()


@router.message(
    StateFilter(
        EditCartQuantityStates.enter_quantity,
        BookingStates.enter_quantity,
    ),
    ~F.text,
)
async def cart_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
