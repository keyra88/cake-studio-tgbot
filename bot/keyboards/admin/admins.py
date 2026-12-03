"""Super-admin keyboards for managing bot admins."""

from __future__ import annotations

from typing import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.keyboards.admin.callbacks import AdminMenuCB, ManageAdminCB
from bot.keyboards.pagination import add_nav_row


def manage_admins_kb(
    admins: Sequence,
    is_super_admin: bool = True,
) -> InlineKeyboardMarkup:
    """Keyboard for super-admin: list current admins + add/back buttons."""
    builder = InlineKeyboardBuilder()

    for admin in admins:
        name = admin.full_name or str(admin.id)
        username = f" (@{admin.username})" if admin.username else ""
        builder.button(
            text=f"🗑 {name}{username}",
            callback_data=ManageAdminCB(action="remove", id=admin.id),
        )
    builder.adjust(1)

    builder.row(InlineKeyboardButton(
        text="➕ Добавить админа",
        callback_data=ManageAdminCB(action="add").pack(),
    ))
    add_nav_row(builder, AdminMenuCB(action="main").pack())
    return builder.as_markup()
