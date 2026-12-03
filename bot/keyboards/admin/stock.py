"""Admin keyboards for stock management."""

from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Category, Dessert
from bot.keyboards.admin.callbacks import AdminMenuCB, AdminStockCB
from bot.keyboards.pagination import (
    ADMIN_MAIN_CB,
    add_nav_row,
    add_pagination_row,
    paginate,
)
from bot.utils.formatting import format_qty


def admin_stock_categories_kb(
    categories_with_counts: Sequence[tuple[Category, int]],
    page: int = 0,
    *,
    stock_visible: bool = True,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(categories_with_counts, page)

    for cat, count in page_items:
        builder.button(
            text=f"📂 {cat.name} ({count} поз.)",
            callback_data=AdminStockCB(action="cat", id=cat.id, cat_id=cat.id),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminStockCB(action="cats_page", page=page - 1).pack() if has_prev else None,
        AdminStockCB(action="cats_page", page=page + 1).pack() if has_next else None,
    )

    toggle_text = (
        "👁 Видно покупателям: ВКЛ"
        if stock_visible
        else "🙈 Видно покупателям: ВЫКЛ"
    )
    builder.row(InlineKeyboardButton(
        text=toggle_text,
        callback_data=AdminStockCB(action="toggle_visibility", page=page).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🔄 Обнулить всё",
        callback_data=AdminStockCB(action="reset_all").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_stock_kb(
    desserts: Sequence[Dessert],
    cat_id: int,
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(desserts, page)

    for d in page_items:
        qty = d.stock.quantity if d.stock else 0
        builder.button(
            text=f"{d.name}: {format_qty(qty)}",
            callback_data=AdminStockCB(
                action="edit", id=d.id, cat_id=cat_id, page=page,
            ),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminStockCB(action="list", cat_id=cat_id, page=page - 1).pack() if has_prev else None,
        AdminStockCB(action="list", cat_id=cat_id, page=page + 1).pack() if has_next else None,
    )

    add_nav_row(
        builder,
        AdminMenuCB(action="stock").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()
