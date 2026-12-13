"""Admin keyboards for order filtering, listing, and status actions."""

from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Order
from bot.keyboards.admin.callbacks import AdminMenuCB, AdminOrderCB
from bot.keyboards.pagination import (
    ADMIN_MAIN_CB,
    add_nav_row,
    add_pagination_row,
    paginate,
)


def admin_orders_filter_kb() -> InlineKeyboardMarkup:
    """Status filter buttons for admin order management."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🕐 Ожидают подтверждения",
        callback_data=AdminOrderCB(action="by_status", status="PENDING_APPROVAL"),
    )
    builder.button(
        text="✅ Подтверждённые",
        callback_data=AdminOrderCB(action="by_status", status="APPROVED"),
    )
    builder.button(
        text="🎉 Завершённые",
        callback_data=AdminOrderCB(action="by_status", status="COMPLETED"),
    )
    builder.button(
        text="🚫 Отменённые",
        callback_data=AdminOrderCB(action="by_status", status="CANCELLED"),
    )
    builder.button(
        text="❌ Отклонённые",
        callback_data=AdminOrderCB(action="by_status", status="DECLINED"),
    )
    builder.button(
        text="📋 Все заказы",
        callback_data=AdminOrderCB(action="by_status", status="ALL"),
    )
    builder.adjust(2, 2, 2)
    builder.row(InlineKeyboardButton(
        text="🔍 Найти заказ по ID",
        callback_data=AdminOrderCB(action="search").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_orders_kb(
    orders: Sequence[Order],
    page: int = 0,
    status_filter: str = "ALL",
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(orders, page)

    status_emoji = {
        "PENDING_APPROVAL": "🕐",
        "APPROVED": "✅",
        "DECLINED": "❌",
        "COMPLETED": "🎉",
        "CANCELLED": "🚫",
    }

    for order in page_items:
        emoji = status_emoji.get(order.status.value, "❓")
        builder.button(
            text=f"{emoji} #{order.id} | {order.customer_name} | {order.total_price}₽",
            callback_data=AdminOrderCB(
                action="view", id=order.id, status=status_filter,
            ),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        AdminOrderCB(action="list", page=page - 1, status=status_filter).pack() if has_prev else None,
        AdminOrderCB(action="list", page=page + 1, status=status_filter).pack() if has_next else None,
    )

    add_nav_row(
        builder,
        AdminMenuCB(action="orders").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_order_actions_kb(
    order_id: int,
    current_status: str,
    back_status: str = "ALL",
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    transitions: dict[str, list[tuple[str, str]]] = {
        "APPROVED": [
            ("🎉 Завершить", "COMPLETED"),
            ("🚫 Отменить", "CANCELLED"),
        ],
    }

    if current_status == "PENDING_APPROVAL":
        builder.button(
            text="✅ Подтвердить (указать дату)",
            callback_data=AdminOrderCB(action="approve_custom", id=order_id),
        )
        builder.button(
            text="❌ Отклонить",
            callback_data=AdminOrderCB(
                action="set_status", id=order_id, status="DECLINED",
            ),
        )
    else:
        for text, status in transitions.get(current_status, []):
            builder.button(
                text=text,
                callback_data=AdminOrderCB(
                    action="set_status", id=order_id, status=status,
                ),
            )

    builder.adjust(2)
    add_nav_row(
        builder,
        AdminOrderCB(action="list", page=0, status=back_status).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()
