"""Admin keyboards for stock management, showcase visibility, and category order."""

from __future__ import annotations

from typing import Optional, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Category, Dessert
from bot.keyboards.admin.callbacks import AdminMenuCB, AdminStockCB
from bot.keyboards.pagination import (
    ADMIN_MAIN_CB,
    ITEMS_PER_PAGE,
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
    scheduled_label: Optional[str] = None,
    showcase_list_mode: bool = False,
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

    if not stock_visible:
        if scheduled_label:
            builder.row(
                InlineKeyboardButton(
                    text=f"⏰ Откроется: {scheduled_label}",
                    callback_data=AdminStockCB(
                        action="schedule_visible", page=page,
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="🚫 Отменить",
                    callback_data=AdminStockCB(
                        action="cancel_schedule_visible", page=page,
                    ).pack(),
                ),
            )
        else:
            builder.row(InlineKeyboardButton(
                text="⏰ Открыть по расписанию",
                callback_data=AdminStockCB(
                    action="schedule_visible", page=page,
                ).pack(),
            ))

    showcase_text = (
        "🖼 Витрина: Списком"
        if showcase_list_mode
        else "🖼 Витрина: По категориям"
    )
    builder.row(InlineKeyboardButton(
        text=showcase_text,
        callback_data=AdminStockCB(action="toggle_showcase_mode", page=page).pack(),
    ))

    if len(categories_with_counts) > 1:
        builder.row(InlineKeyboardButton(
            text="↕️ Порядок категорий",
            callback_data=AdminStockCB(action="reorder_cats", page=0).pack(),
        ))

    builder.row(InlineKeyboardButton(
        text="🔄 Обнулить всё",
        callback_data=AdminStockCB(action="reset_all").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_stock_reorder_kb(
    categories_with_counts: Sequence[tuple[Category, int]],
    page: int = 0,
) -> InlineKeyboardMarkup:
    """Build keyboard with up/down controls to reorder stock categories."""
    builder = InlineKeyboardBuilder()
    items = list(categories_with_counts)
    total = len(items)
    page_items, has_prev, has_next = paginate(items, page)
    start_idx = page * ITEMS_PER_PAGE

    for offset, (cat, count) in enumerate(page_items):
        global_idx = start_idx + offset
        row_btns = [
            InlineKeyboardButton(
                text=f"📂 {cat.name} ({count})",
                callback_data=AdminStockCB(action="noop").pack(),
            ),
        ]
        if global_idx > 0:
            row_btns.append(InlineKeyboardButton(
                text="⬆️",
                callback_data=AdminStockCB(
                    action="move_up", id=cat.id, page=page,
                ).pack(),
            ))
        if global_idx < total - 1:
            row_btns.append(InlineKeyboardButton(
                text="⬇️",
                callback_data=AdminStockCB(
                    action="move_down", id=cat.id, page=page,
                ).pack(),
            ))
        builder.row(*row_btns)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminStockCB(action="reorder_cats", page=page - 1).pack() if has_prev else None,
        AdminStockCB(action="reorder_cats", page=page + 1).pack() if has_next else None,
    )

    add_nav_row(
        builder,
        AdminMenuCB(action="stock").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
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
