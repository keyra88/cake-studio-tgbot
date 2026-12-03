"""Admin keyboards for managing categories and desserts."""

from __future__ import annotations

from typing import Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Category, Dessert
from bot.keyboards.admin.callbacks import AdminCatCB, AdminDessertCB, AdminMenuCB
from bot.keyboards.pagination import (
    ADMIN_MAIN_CB,
    add_nav_row,
    add_pagination_row,
    paginate,
)


def admin_categories_kb(
    categories: Sequence[Category],
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(categories, page)

    for cat in page_items:
        builder.button(
            text=f"📂 {cat.name}",
            callback_data=AdminCatCB(action="view", id=cat.id),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminCatCB(action="list", id=page - 1).pack() if has_prev else None,
        AdminCatCB(action="list", id=page + 1).pack() if has_next else None,
    )

    builder.row(InlineKeyboardButton(
        text="➕ Добавить категорию",
        callback_data=AdminCatCB(action="add_from_catalog").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_category_actions_kb(cat_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="📋 Десерты категории",
        callback_data=AdminDessertCB(action="list", cat_id=cat_id).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="➕ Добавить десерт",
        callback_data=AdminCatCB(action="add_dessert_here", id=cat_id).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="✏️ Изменить название",
        callback_data=AdminCatCB(action="edit_name", id=cat_id).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🗑 Удалить категорию",
        callback_data=AdminCatCB(action="confirm_delete", id=cat_id).pack(),
    ))
    add_nav_row(
        builder,
        AdminMenuCB(action="catalog").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_category_delete_confirm_kb(cat_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✅ Да, удалить",
        callback_data=AdminCatCB(action="delete", id=cat_id).pack(),
    ))
    add_nav_row(
        builder,
        AdminCatCB(action="view", id=cat_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_desserts_kb(
    desserts: Sequence[Dessert],
    cat_id: int,
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(desserts, page)

    for d in page_items:
        fire = "🔥 " if d.has_discount else ""
        builder.button(
            text=f"{fire}{d.name}",
            callback_data=AdminDessertCB(action="view", id=d.id, cat_id=cat_id),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminDessertCB(action="list", cat_id=cat_id, page=page - 1).pack() if has_prev else None,
        AdminDessertCB(action="list", cat_id=cat_id, page=page + 1).pack() if has_next else None,
    )

    add_nav_row(
        builder,
        AdminCatCB(action="view", id=cat_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_dessert_actions_kb(
    dessert_id: int,
    cat_id: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✏️ Название",
        callback_data=AdminDessertCB(action="edit_name", id=dessert_id, cat_id=cat_id),
    )
    builder.button(
        text="📝 Описание",
        callback_data=AdminDessertCB(action="edit_desc", id=dessert_id, cat_id=cat_id),
    )
    builder.button(
        text="🏷️ Цена",
        callback_data=AdminDessertCB(action="edit_price", id=dessert_id, cat_id=cat_id),
    )
    builder.button(
        text="📷 Фото",
        callback_data=AdminDessertCB(action="edit_photo", id=dessert_id, cat_id=cat_id),
    )
    builder.button(
        text="⚡️ Скидка",
        callback_data=AdminDessertCB(action="edit_discount", id=dessert_id, cat_id=cat_id),
    )
    builder.button(
        text="🗑 Удалить",
        callback_data=AdminDessertCB(action="confirm_delete", id=dessert_id, cat_id=cat_id),
    )
    builder.adjust(2, 2, 2)
    add_nav_row(
        builder,
        AdminDessertCB(action="list", cat_id=cat_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_dessert_delete_confirm_kb(
    dessert_id: int,
    cat_id: int,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✅ Да, удалить",
        callback_data=AdminDessertCB(action="delete", id=dessert_id, cat_id=cat_id).pack(),
    ))
    add_nav_row(
        builder,
        AdminDessertCB(action="view", id=dessert_id, cat_id=cat_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_add_dessert_categories_kb(
    categories: Sequence[Category],
    back_cb: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for cat in categories:
        builder.row(InlineKeyboardButton(
            text=cat.name,
            callback_data=AdminCatCB(action="select_for_dessert", id=cat.id).pack(),
        ))
    add_nav_row(builder, back_cb, menu_cb=ADMIN_MAIN_CB)
    return builder.as_markup()


def admin_add_dessert_step_kb(
    back_cb: str,
    skip_cb: Optional[str] = None,
    menu_cb: str = ADMIN_MAIN_CB,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if skip_cb:
        builder.row(InlineKeyboardButton(
            text="⏭ Пропустить",
            callback_data=skip_cb,
        ))
    add_nav_row(builder, back_cb, menu_cb=menu_cb)
    return builder.as_markup()


def admin_add_dessert_done_kb(
    cat_id: int,
    back_cb: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="➕ Добавить ещё в эту категорию",
        callback_data=AdminCatCB(action="add_another_dessert", id=cat_id).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="📂 Выбрать другую категорию",
        callback_data=AdminMenuCB(action="add_dessert").pack(),
    ))
    add_nav_row(builder, back_cb, menu_cb=ADMIN_MAIN_CB)
    return builder.as_markup()


def admin_discount_actions_kb(
    dessert_id: int,
    cat_id: int,
    has_discount: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if has_discount:
        builder.row(InlineKeyboardButton(
            text="🗑 Убрать скидку",
            callback_data=AdminDessertCB(
                action="clear_discount", id=dessert_id, cat_id=cat_id,
            ).pack(),
        ))
    add_nav_row(
        builder,
        AdminDessertCB(action="view", id=dessert_id, cat_id=cat_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()
