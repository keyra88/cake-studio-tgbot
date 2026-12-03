"""Reply keyboards shared across the bot (main menu, contact, cancel)."""

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

MAIN_MENU_BUTTONS: frozenset[str] = frozenset({
    "🍰 Витрина дня",
    "🛒 Корзина",
    "🧁 Мои заказы",
    "🔔 Уведомления",
    "👤 Профиль",
    "ℹ️ О нас",
    "❓ Помощь",
    "🔧 Админ-панель",
})


def main_menu_kb(is_admin: bool = False) -> ReplyKeyboardMarkup:
    buttons = [
        [KeyboardButton(text="🍰 Витрина дня")],
        [KeyboardButton(text="🛒 Корзина"), KeyboardButton(text="🧁 Мои заказы")],
        [KeyboardButton(text="🔔 Уведомления"), KeyboardButton(text="👤 Профиль")],
        [KeyboardButton(text="ℹ️ О нас"), KeyboardButton(text="❓ Помощь")],
    ]
    if is_admin:
        buttons.append([KeyboardButton(text="🔧 Админ-панель")])
    return ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True)


def contact_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Отправить контакт", request_contact=True)],
            [KeyboardButton(text="🔙 Назад"), KeyboardButton(text="🔘 В меню")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Отмена")]],
        resize_keyboard=True,
    )


def skip_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⏭ Пропустить")],
            [KeyboardButton(text="❌ Отмена")],
        ],
        resize_keyboard=True,
    )
