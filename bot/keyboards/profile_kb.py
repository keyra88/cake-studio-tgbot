"""Inline keyboards for user profile management."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


class ProfileCB(CallbackData, prefix="prf"):
    action: str


def profile_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✏️ Изменить имя",
        callback_data=ProfileCB(action="edit_name"),
    )
    builder.button(
        text="📱 Изменить телефон",
        callback_data=ProfileCB(action="edit_phone"),
    )
    builder.button(
        text="🔘 В меню",
        callback_data="go_main_menu",
    )
    builder.adjust(1)
    return builder.as_markup()


def profile_edit_nav_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔙 Назад",
            callback_data=ProfileCB(action="view").pack(),
        ),
        InlineKeyboardButton(
            text="🔘 В меню",
            callback_data="go_main_menu",
        ),
    )
    return builder.as_markup()
