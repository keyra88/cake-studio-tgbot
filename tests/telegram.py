from collections.abc import AsyncGenerator, Callable
from datetime import datetime, timezone
from itertools import count

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.filters.callback_data import CallbackData
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageReplyMarkup,
    EditMessageText,
    SendMessage,
    SendPhoto,
    TelegramMethod,
)
from aiogram.types import Chat, InlineKeyboardMarkup, Message, Update, User


class TelegramSession(BaseSession):
    """Collect outbound API calls and simulate Telegram responses in process."""

    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.failure: Callable[[TelegramMethod], Exception | None] = lambda _: None
        self.message_ids = count(1000)

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if error := self.failure(method):
            raise error
        if isinstance(method, (AnswerCallbackQuery, DeleteMessage)):
            return True
        if isinstance(method, (SendMessage, SendPhoto, EditMessageText, EditMessageReplyMarkup)):
            return Message(
                message_id=getattr(method, "message_id", None) or next(self.message_ids),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                from_user=User(id=bot.id, first_name="Cake Studio", is_bot=True),
                text=getattr(method, "text", None),
                caption=getattr(method, "caption", None),
                reply_markup=(
                    method.reply_markup
                    if isinstance(method.reply_markup, InlineKeyboardMarkup)
                    else None
                ),
            ).as_(bot)
        raise AssertionError(f"Unhandled test Telegram method: {type(method).__name__}")

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs) -> AsyncGenerator[bytes, None]:
        raise AssertionError("Tests must not download Telegram files")
        yield b""


class TelegramClient:
    def __init__(self, dispatcher: Dispatcher, bot: Bot):
        self.dispatcher = dispatcher
        self.bot = bot
        self.updates = count(1)
        self.calls = bot.session.calls

    async def _feed(self, user_id, *, callback=None, message=None):
        update_id = next(self.updates)
        user = {"id": user_id, "first_name": "Telegram User", "is_bot": False,
                "username": f"test_{user_id}"}
        envelope = {"date": 1700000000, "chat": {"id": user_id, "type": "private"}}
        if callback is None:
            payload = {"message": {**envelope, "message_id": update_id, "from": user,
                                   **message}}
        else:
            payload = {"callback_query": {
                "id": str(update_id), "from": user, "chat_instance": str(user_id),
                "data": callback, "message": {**envelope, "message_id": 999, "text": "Menu"},
            }}
        first_call = len(self.calls)
        await self.dispatcher.feed_update(
            self.bot, Update.model_validate({"update_id": update_id, **payload}),
        )
        return self.calls[first_call:]

    async def message(self, user_id, text=None, **contents):
        if text is not None:
            contents["text"] = text
        return await self._feed(user_id, message=contents)

    async def tap(self, user_id, data, *, rendered=None):
        packed = data.pack() if isinstance(data, CallbackData) else data
        if rendered is not None:
            assert packed in buttons(rendered), f"Keyboard did not offer {packed!r}"
        return await self._feed(user_id, callback=packed)

    def state(self, user_id):
        return self.dispatcher.fsm.get_context(self.bot, user_id, user_id)


def buttons(calls):
    return {
        button.callback_data
        for call in calls
        if isinstance(getattr(call, "reply_markup", None), InlineKeyboardMarkup)
        for row in call.reply_markup.inline_keyboard
        for button in row
        if button.callback_data is not None
    }


def responses(calls, user_id=None):
    if user_id is not None:
        calls = [call for call in calls if getattr(call, "chat_id", None) == user_id]
    return "\n".join(
        getattr(call, "text", None) or getattr(call, "caption", None) or ""
        for call in calls if isinstance(call, (SendMessage, SendPhoto, EditMessageText))
    )


def photo_payload(file_id):
    return [{"file_id": file_id, "file_unique_id": f"{file_id}-unique", "width": 100, "height": 100}]
