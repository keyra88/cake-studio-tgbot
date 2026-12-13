"""Inline keyboards and CallbackData classes for notifications."""

from __future__ import annotations

from typing import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database.models import Notification, NotificationType
from bot.keyboards import CallbackString
from bot.keyboards.admin import AdminMenuCB
from bot.services.notification_service import (
    NOTIFICATION_TYPE_META,
    NOTIFICATION_TYPE_ORDER,
    format_scheduled_dt,
    notification_plain_snippet,
)


class NotifySubCB(CallbackData, prefix="nsub"):
    action: str
    ntype: CallbackString = ""


class AdminNotifyCB(CallbackData, prefix="anot"):
    action: str
    id: int = 0
    ntype: CallbackString = ""


def customer_notifications_kb(
    subscribed: set[NotificationType],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for ntype in NOTIFICATION_TYPE_ORDER:
        meta = NOTIFICATION_TYPE_META[ntype]
        mark = "✅" if ntype in subscribed else "⬜️"
        builder.button(
            text=f"{mark} {meta['emoji']} {meta['title']}",
            callback_data=NotifySubCB(action="toggle", ntype=ntype.value),
        )
    builder.button(
        text="ℹ️ Информация о типах уведомлений",
        callback_data=NotifySubCB(action="info"),
    )
    builder.button(
        text="🔘 В меню",
        callback_data="go_main_menu",
    )
    builder.adjust(1)
    return builder.as_markup()


def notifications_info_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=NotifySubCB(action="menu").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data="go_main_menu",
        ),
    )
    return builder.as_markup()


def admin_notifications_menu_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="✉️ Создать уведомление",
        callback_data=AdminNotifyCB(action="create").pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🕒 Отложенные уведомления",
        callback_data=AdminNotifyCB(action="scheduled").pack(),
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data="go_main_menu",
        ),
    )
    return builder.as_markup()


def admin_notify_type_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for ntype in NOTIFICATION_TYPE_ORDER:
        meta = NOTIFICATION_TYPE_META[ntype]
        builder.button(
            text=f"{meta['emoji']} {meta['title']}",
            callback_data=AdminNotifyCB(
                action="select_type", ntype=ntype.value,
            ),
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action="menu").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_notify_nav_kb(back_action: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action=back_action).pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_notify_photo_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="⏭ Пропустить",
        callback_data=AdminNotifyCB(action="skip_photo").pack(),
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action="back_text").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_notify_send_mode_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="🚀 Отправить сейчас",
        callback_data=AdminNotifyCB(action="send_mode", ntype="now").pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🕒 Отложить отправку",
        callback_data=AdminNotifyCB(action="send_mode", ntype="later").pack(),
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action="back_photo").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_notify_confirm_kb(is_scheduled: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    btn_text = "✅ Запланировать" if is_scheduled else "✅ Отправить"
    back_action = "back_dt" if is_scheduled else "back_mode"
    builder.row(InlineKeyboardButton(
        text=btn_text,
        callback_data=AdminNotifyCB(action="confirm_send").pack(),
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action=back_action).pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_scheduled_notifications_kb(
    notifications: Sequence[Notification],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for notif in notifications:
        meta = NOTIFICATION_TYPE_META[notif.notification_type]
        dt_str = (
            format_scheduled_dt(notif.scheduled_at)
            if notif.scheduled_at
            else "—"
        )
        snippet = notification_plain_snippet(notif.text)
        photo_mark = "📷 " if notif.photo_file_id else ""
        builder.button(
            text=f"{meta['emoji']} {photo_mark}{dt_str} | {snippet}",
            callback_data=AdminNotifyCB(action="view", id=notif.id),
        )
    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action="menu").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()


def admin_scheduled_detail_kb(notification_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="🚀 Отправить сейчас",
        callback_data=AdminNotifyCB(action="send_now", id=notification_id).pack(),
    ))
    builder.row(InlineKeyboardButton(
        text="🗑 Отменить отправку",
        callback_data=AdminNotifyCB(action="cancel_sched", id=notification_id).pack(),
    ))
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=AdminNotifyCB(action="scheduled").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data=AdminMenuCB(action="main").pack(),
        ),
    )
    return builder.as_markup()
