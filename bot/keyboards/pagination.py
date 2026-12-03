"""Shared pagination and navigation helpers for inline keyboards."""

from __future__ import annotations

from typing import Optional, Sequence, TypeVar

from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

T = TypeVar("T")

ITEMS_PER_PAGE = 5
ADMIN_MAIN_CB = "adm:main"


def paginate(
    items: Sequence[T],
    page: int = 0,
    per_page: int = ITEMS_PER_PAGE,
) -> tuple[list[T], bool, bool]:
    """Slice items for the requested page and return (page_items, has_prev, has_next)."""
    all_items = list(items)
    start = page * per_page
    end = start + per_page
    return all_items[start:end], page > 0, end < len(all_items)


def add_pagination_row(
    builder: InlineKeyboardBuilder,
    has_prev: bool,
    has_next: bool,
    prev_cb: Optional[str],
    next_cb: Optional[str],
    *,
    prev_text: str = "◀️",
    next_text: str = "▶️",
) -> None:
    """Append a prev/next pagination row when either direction is available."""
    nav: list[InlineKeyboardButton] = []
    if has_prev and prev_cb:
        nav.append(InlineKeyboardButton(text=prev_text, callback_data=prev_cb))
    if has_next and next_cb:
        nav.append(InlineKeyboardButton(text=next_text, callback_data=next_cb))
    if nav:
        builder.row(*nav)


def add_nav_row(
    builder: InlineKeyboardBuilder,
    back_cb: str,
    *,
    menu_cb: str = "go_main_menu",
    back_text: str = "🔙 Назад",
    menu_text: str = "🔘 В меню",
) -> None:
    """Append a standard two-button Back / Menu row."""
    builder.row(
        InlineKeyboardButton(text=back_text, callback_data=back_cb),
        InlineKeyboardButton(text=menu_text, callback_data=menu_cb),
    )
