"""Admin CallbackData definitions and common navigation keyboards."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.keyboards import CallbackString
from bot.keyboards.pagination import ADMIN_MAIN_CB, add_nav_row


class AdminMenuCB(CallbackData, prefix="adm"):
    action: str


class AdminCatCB(CallbackData, prefix="ac"):
    action: str
    id: int = 0


class AdminDessertCB(CallbackData, prefix="ade"):
    action: str
    id: int = 0
    cat_id: int = 0
    page: int = 0


class AdminStockCB(CallbackData, prefix="ast"):
    action: str
    id: int = 0
    cat_id: int = 0
    page: int = 0


class AdminOrderCB(CallbackData, prefix="aor"):
    action: str
    id: int = 0
    page: int = 0
    status: CallbackString = ""


class ManageAdminCB(CallbackData, prefix="ma"):
    action: str
    id: int = 0


class AdminSlotCB(CallbackData, prefix="asl"):
    action: str
    id: int = 0
    day_offset: int = 0


class AdminRevenueCB(CallbackData, prefix="arev"):
    action: str
    period: CallbackString = ""
    page: int = 0


def admin_main_kb(is_super_admin: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="📋 Каталог", callback_data=AdminMenuCB(action="catalog"))
    builder.button(text="🧁 Наличие", callback_data=AdminMenuCB(action="stock"))
    builder.button(text="🧾 Заказы", callback_data=AdminMenuCB(action="orders"))
    builder.button(
        text="📣 Уведомления",
        callback_data=AdminMenuCB(action="notifications"),
    )
    builder.button(
        text="➕ Добавить десерт",
        callback_data=AdminMenuCB(action="add_dessert"),
    )
    builder.button(
        text="📂 Добавить категорию",
        callback_data=AdminMenuCB(action="add_category"),
    )
    builder.button(
        text="🕐 Время доставки",
        callback_data=AdminMenuCB(action="pickup_slots"),
    )
    builder.button(
        text="💰 Выручка",
        callback_data=AdminMenuCB(action="revenue"),
    )
    if is_super_admin:
        builder.button(
            text="👥 Управление админами",
            callback_data=AdminMenuCB(action="manage_admins"),
        )
    builder.button(
        text="🔘 В меню",
        callback_data="go_main_menu",
    )
    if is_super_admin:
        builder.adjust(2, 2, 2, 2, 1, 1)
    else:
        builder.adjust(2, 2, 2, 2, 1)
    return builder.as_markup()


def admin_back_kb(
    back_cb: str,
    menu_cb: str = ADMIN_MAIN_CB,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    add_nav_row(builder, back_cb, menu_cb=menu_cb)
    return builder.as_markup()
