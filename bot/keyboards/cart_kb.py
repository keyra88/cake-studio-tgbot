"""Inline keyboards for the shopping cart."""

from __future__ import annotations

from typing import Optional, Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.utils.formatting import format_qty


class CartCB(CallbackData, prefix="crt"):
    action: str
    dessert_id: int = 0


class QtyPickCB(CallbackData, prefix="qp"):
    action: str = "pick"
    mode: str = "add"
    qty: int = 0
    page: int = 0


def qty_picker_kb(
    max_qty: Optional[int],
    back_cb: str,
    mode: str,
    page: int = 0,
    *,
    menu_text: str = "🔘 В меню",
    menu_cb: str = "go_main_menu",
    include_zero: bool = False,
) -> InlineKeyboardMarkup:
    """Hybrid paginated ten-per-page keypad (3 per row, multiple of 10 alone)."""
    builder = InlineKeyboardBuilder()
    if max_qty is None or max_qty >= 1:
        total_pages = None if max_qty is None else (max_qty + 9) // 10
        page = max(0, page)
        if total_pages is not None:
            page = min(page, total_pages - 1)
        start = page * 10 + 1
        end = (page + 1) * 10 if max_qty is None else min(max_qty, (page + 1) * 10)

        tens_btn: int | None = None
        for num in range(start, end + 1):
            if num % 10 == 0:
                tens_btn = num
            else:
                builder.button(
                    text=str(num),
                    callback_data=QtyPickCB(
                        action="pick", mode=mode, qty=num, page=page,
                    ),
                )
        builder.adjust(3)

        if tens_btn is not None:
            builder.row(InlineKeyboardButton(
                text=str(tens_btn),
                callback_data=QtyPickCB(
                    action="pick", mode=mode, qty=tens_btn, page=page,
                ).pack(),
            ))

        if include_zero and page == 0:
            builder.row(InlineKeyboardButton(
                text="0",
                callback_data=QtyPickCB(
                    action="pick", mode=mode, qty=0, page=0,
                ).pack(),
            ))

        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(
                text="◀️ Назад",
                callback_data=QtyPickCB(
                    action="page", mode=mode, page=page - 1,
                ).pack(),
            ))
        if total_pages is None or page < total_pages - 1:
            nav.append(InlineKeyboardButton(
                text="Вперёд ▶️",
                callback_data=QtyPickCB(
                    action="page", mode=mode, page=page + 1,
                ).pack(),
            ))
        if nav:
            builder.row(*nav)
    elif include_zero:
        builder.row(InlineKeyboardButton(
            text="0",
            callback_data=QtyPickCB(
                action="pick", mode=mode, qty=0, page=0,
            ).pack(),
        ))

    builder.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data=back_cb),
        InlineKeyboardButton(text=menu_text, callback_data=menu_cb),
    )
    return builder.as_markup()


def cart_view_kb(items: Sequence[dict]) -> InlineKeyboardMarkup:
    """Build keyboard showing cart items with edit/remove buttons + checkout."""
    builder = InlineKeyboardBuilder()
    for item in items:
        builder.row(
            InlineKeyboardButton(
                text=f"✏️ {item['name']} ({format_qty(item['quantity'])})",
                callback_data=CartCB(
                    action="edit_qty", dessert_id=item["dessert_id"],
                ).pack(),
            ),
            InlineKeyboardButton(
                text="❌",
                callback_data=CartCB(
                    action="remove", dessert_id=item["dessert_id"],
                ).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="🗑 Очистить корзину",
            callback_data=CartCB(action="clear").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="✅ Оформить заказ",
            callback_data=CartCB(action="checkout").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data="go_main_menu",
        ),
    )
    return builder.as_markup()


def cart_empty_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🍰 Перейти в витрину",
        callback_data="go_to_showcase",
    )
    builder.button(
        text="🔘 В меню",
        callback_data="go_main_menu",
    )
    builder.adjust(1)
    return builder.as_markup()


def added_to_cart_kb(back_cb: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="🛒 Перейти в корзину",
        callback_data=CartCB(action="view").pack(),
    ))
    builder.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data=back_cb),
        InlineKeyboardButton(text="🔘 В меню", callback_data="go_main_menu"),
    )
    return builder.as_markup()
