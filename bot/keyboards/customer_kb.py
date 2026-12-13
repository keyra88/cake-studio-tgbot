"""Inline keyboards and CallbackData classes for the customer side."""

from __future__ import annotations

from typing import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Category, Dessert, Order, PickupSlot
from bot.keyboards import CallbackString
from bot.keyboards.pagination import (
    add_nav_row,
    add_pagination_row,
    paginate,
)


class CategoryCB(CallbackData, prefix="cat"):
    action: str
    id: int = 0
    page: int = 0


class DessertCB(CallbackData, prefix="ds"):
    action: str
    id: int = 0
    cat_id: int = 0
    page: int = 0


class BookingCB(CallbackData, prefix="bk"):
    action: str
    value: CallbackString = ""


class MyOrderCB(CallbackData, prefix="mo"):
    action: str
    id: int = 0
    page: int = 0


def categories_kb(
    categories: Sequence[Category],
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(categories, page)

    for cat in page_items:
        builder.button(
            text=cat.name,
            callback_data=CategoryCB(action="view", id=cat.id, page=0),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        CategoryCB(action="list", page=page - 1).pack() if has_prev else None,
        CategoryCB(action="list", page=page + 1).pack() if has_next else None,
        prev_text="◀️ Назад",
        next_text="Вперёд ▶️",
    )

    builder.row(InlineKeyboardButton(
        text="🔘 В меню",
        callback_data="go_main_menu",
    ))
    return builder.as_markup()


def desserts_kb(
    desserts: Sequence[Dessert],
    cat_id: int,
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(desserts, page)

    for d in page_items:
        prefix = "🔥 " if d.has_discount else ""
        builder.button(
            text=f"{prefix}{d.name}",
            callback_data=DessertCB(
                action="view", id=d.id, cat_id=cat_id, page=page,
            ),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        DessertCB(action="list_page", cat_id=cat_id, page=page - 1).pack() if has_prev else None,
        DessertCB(action="list_page", cat_id=cat_id, page=page + 1).pack() if has_next else None,
        prev_text="◀️ Назад",
        next_text="Вперёд ▶️",
    )

    add_nav_row(builder, CategoryCB(action="list", page=0).pack())
    return builder.as_markup()


def all_desserts_list_kb(
    desserts: Sequence[Dessert],
    page: int = 0,
) -> InlineKeyboardMarkup:
    """Flat list showcase keyboard (cat_id=0 marks list mode)."""
    builder = InlineKeyboardBuilder()
    page_items, has_prev, has_next = paginate(desserts, page)

    for d in page_items:
        prefix = "🔥 " if d.has_discount else ""
        builder.button(
            text=f"{prefix}{d.name}",
            callback_data=DessertCB(
                action="view", id=d.id, cat_id=0, page=page,
            ),
        )
    builder.adjust(1)

    add_pagination_row(
        builder,
        has_prev,
        has_next,
        DessertCB(action="list_page", cat_id=0, page=page - 1).pack() if has_prev else None,
        DessertCB(action="list_page", cat_id=0, page=page + 1).pack() if has_next else None,
        prev_text="◀️ Назад",
        next_text="Вперёд ▶️",
    )

    builder.row(InlineKeyboardButton(
        text="🔘 В меню",
        callback_data="go_main_menu",
    ))
    return builder.as_markup()


def dessert_card_kb(
    dessert_id: int,
    cat_id: int,
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="🛒 В корзину",
        callback_data=DessertCB(
            action="add_to_cart", id=dessert_id, cat_id=cat_id, page=page,
        ).pack(),
    ))
    add_nav_row(
        builder,
        DessertCB(action="list_page", cat_id=cat_id, page=page).pack(),
    )
    return builder.as_markup()


def pickup_time_kb(
    slots: Sequence[PickupSlot] = (),
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for slot in slots:
        builder.button(
            text=f"📅 {slot.display_label}",
            callback_data=BookingCB(action="time_slot", value=str(slot.id)),
        )
    builder.button(
        text="✏️ Указать другое время",
        callback_data=BookingCB(action="time_slot", value="custom"),
    )
    builder.adjust(1)
    add_nav_row(builder, BookingCB(action="back_to_cart").pack())
    return builder.as_markup()


def booking_confirm_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✅ Подтвердить заказ",
        callback_data=BookingCB(action="confirm").pack(),
    ))
    add_nav_row(builder, BookingCB(action="back_to_comment").pack())
    return builder.as_markup()


def customer_nav_kb(back_cb: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    add_nav_row(builder, back_cb)
    return builder.as_markup()


def booking_comment_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="⏭ Пропустить",
        callback_data=BookingCB(action="skip_comment").pack(),
    ))
    add_nav_row(builder, BookingCB(action="back_to_time").pack())
    return builder.as_markup()


def orders_filter_kb() -> InlineKeyboardMarkup:
    """Two buttons: current orders and archive."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="📋 Текущие заказы",
        callback_data=MyOrderCB(action="current", page=0),
    )
    builder.button(
        text="📁 Архив заказов",
        callback_data=MyOrderCB(action="archive", page=0),
    )
    builder.button(
        text="🔘 В меню",
        callback_data="go_main_menu",
    )
    builder.adjust(1)
    return builder.as_markup()


def my_orders_kb(
    orders: Sequence[Order],
    page: int = 0,
    filter_type: str = "current",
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
            text=f"{emoji} Заказ #{order.id} — {order.total_price}₽",
            callback_data=MyOrderCB(action="view", id=order.id),
        )
    builder.adjust(1)

    back_action = "current" if filter_type == "current" else "archive"
    add_pagination_row(
        builder,
        has_prev,
        has_next,
        MyOrderCB(action=back_action, page=page - 1).pack() if has_prev else None,
        MyOrderCB(action=back_action, page=page + 1).pack() if has_next else None,
        prev_text="◀️ Назад",
        next_text="Вперёд ▶️",
    )

    add_nav_row(builder, MyOrderCB(action="list", page=0).pack())
    return builder.as_markup()


def order_detail_kb(
    order_id: int,
    can_cancel: bool = False,
    back_filter: str = "current",
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if can_cancel:
        builder.row(InlineKeyboardButton(
            text="🚫 Отменить заказ",
            callback_data=MyOrderCB(action="cancel", id=order_id).pack(),
        ))
    add_nav_row(builder, MyOrderCB(action=back_filter, page=0).pack())
    return builder.as_markup()
