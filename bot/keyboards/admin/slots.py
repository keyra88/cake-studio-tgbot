"""Admin keyboards for pickup time slot management."""

from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import PickupSlot
from bot.keyboards.admin.callbacks import AdminMenuCB, AdminSlotCB
from bot.keyboards.pagination import ADMIN_MAIN_CB, add_nav_row


def admin_pickup_slots_kb(
    slots: Sequence[PickupSlot],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for slot in slots:
        status = "✅" if slot.is_active else "❌"
        builder.row(InlineKeyboardButton(
            text=f"{status} {slot.display_label}",
            callback_data=AdminSlotCB(action="view", id=slot.id).pack(),
        ))
    builder.row(InlineKeyboardButton(
        text="➕ Добавить слот",
        callback_data=AdminSlotCB(action="add").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()


def admin_slot_actions_kb(
    slot_id: int,
    is_active: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    toggle_text = "🔴 Скрыть" if is_active else "🟢 Активировать"
    builder.button(
        text="📅 Изменить день",
        callback_data=AdminSlotCB(action="edit_day", id=slot_id),
    )
    builder.button(
        text="🕐 Изменить время",
        callback_data=AdminSlotCB(action="edit_time", id=slot_id),
    )
    builder.button(
        text=toggle_text,
        callback_data=AdminSlotCB(action="toggle", id=slot_id),
    )
    builder.button(
        text="🗑 Удалить",
        callback_data=AdminSlotCB(action="confirm_delete", id=slot_id),
    )
    builder.adjust(2, 2)
    add_nav_row(
        builder,
        AdminMenuCB(action="pickup_slots").pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_slot_day_kb(
    slot_id: int,
    back_cb: str,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for offset, title in ((0, "📅 Сегодня"), (1, "📅 Завтра"), (2, "📅 Послезавтра")):
        builder.row(InlineKeyboardButton(
            text=title,
            callback_data=AdminSlotCB(
                action="set_day", id=slot_id, day_offset=offset,
            ).pack(),
        ))
    add_nav_row(builder, back_cb, menu_cb=ADMIN_MAIN_CB)
    return builder.as_markup()


def admin_slot_delete_confirm_kb(slot_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✅ Да, удалить",
        callback_data=AdminSlotCB(action="delete", id=slot_id).pack(),
    ))
    add_nav_row(
        builder,
        AdminSlotCB(action="view", id=slot_id).pack(),
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()


def admin_slot_added_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="➕ Добавить ещё слот",
        callback_data=AdminSlotCB(action="add").pack(),
    ))
    add_nav_row(
        builder,
        AdminMenuCB(action="pickup_slots").pack(),
        back_text="🔙 К слотам",
        menu_cb=ADMIN_MAIN_CB,
    )
    return builder.as_markup()
