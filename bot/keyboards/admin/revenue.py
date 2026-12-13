"""Admin keyboards for revenue analytics."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.keyboards.admin.callbacks import AdminMenuCB, AdminRevenueCB
from bot.keyboards.pagination import (
    ADMIN_MAIN_CB,
    add_nav_row,
    add_pagination_row,
)


def admin_revenue_menu_kb() -> InlineKeyboardMarkup:
    """Period selection keyboard for completed-orders revenue calculation."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="📅 Сегодня",
        callback_data=AdminRevenueCB(action="preset", period="today"),
    )
    builder.button(
        text="📅 Вчера",
        callback_data=AdminRevenueCB(action="preset", period="yesterday"),
    )
    builder.button(
        text="📅 Последние 7 дней",
        callback_data=AdminRevenueCB(action="preset", period="week"),
    )
    builder.button(
        text="📅 Текущий месяц",
        callback_data=AdminRevenueCB(action="preset", period="month"),
    )
    builder.button(
        text="📊 За всё время",
        callback_data=AdminRevenueCB(action="preset", period="all"),
    )
    builder.button(
        text="🗓 Указать период",
        callback_data=AdminRevenueCB(action="custom"),
    )
    builder.adjust(2, 2, 1, 1)
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_revenue_result_kb(
    period_key: str,
    *,
    is_detailed: bool = False,
    page: int = 0,
    has_prev: bool = False,
    has_next: bool = False,
) -> InlineKeyboardMarkup:
    """Navigation keyboard shown with a summary or detailed revenue report."""
    builder = InlineKeyboardBuilder()
    if is_detailed:
        add_pagination_row(
            builder,
            has_prev,
            has_next,
            AdminRevenueCB(action="detail", period=period_key, page=page - 1).pack()
            if has_prev
            else None,
            AdminRevenueCB(action="detail", period=period_key, page=page + 1).pack()
            if has_next
            else None,
            prev_text="◀️ Назад",
            next_text="Вперёд ▶️",
        )
        second_btn = InlineKeyboardButton(
            text="💰 Краткий отчёт",
            callback_data=AdminRevenueCB(
                action="summary", period=period_key,
            ).pack(),
        )
    else:
        second_btn = InlineKeyboardButton(
            text="📊 Подробный отчёт",
            callback_data=AdminRevenueCB(
                action="detail", period=period_key, page=0,
            ).pack(),
        )

    builder.row(
        InlineKeyboardButton(
            text="🔄 Выбрать другой период",
            callback_data=AdminMenuCB(action="revenue").pack(),
        ),
        second_btn,
    )
    add_nav_row(
        builder,
        AdminMenuCB(action="revenue").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()
