"""Message filters for text-input FSM states."""

from aiogram.filters import BaseFilter
from aiogram.types import Message

from bot.keyboards.common_kb import MAIN_MENU_BUTTONS


class StateTextFilter(BaseFilter):
    """Match non-empty text that is neither a slash command nor a menu button."""

    async def __call__(self, message: Message) -> bool:
        if not message.text:
            return False
        if message.text in MAIN_MENU_BUTTONS:
            return False
        if message.text.startswith("/"):
            return False
        return True
