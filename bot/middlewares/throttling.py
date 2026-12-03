"""Outer middlewares for rate limiting and per-user concurrency protection."""

import asyncio
import logging
import time
import weakref
from typing import Any, Awaitable, Callable, Dict, Optional

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message, TelegramObject, Update

logger = logging.getLogger(__name__)


def _resolve_user_id(
    event: TelegramObject,
    data: Dict[str, Any],
) -> Optional[int]:
    """Extract Telegram user ID from middleware context data or update object."""
    user = data.get("event_from_user")
    if user is not None:
        return user.id
    if isinstance(event, Update):
        if event.callback_query and event.callback_query.from_user:
            return event.callback_query.from_user.id
        if event.message and event.message.from_user:
            return event.message.from_user.id
    elif hasattr(event, "from_user") and event.from_user is not None:
        return event.from_user.id
    return None


def _resolve_callback_query(event: TelegramObject) -> Optional[CallbackQuery]:
    """Extract the CallbackQuery from either an Update or a CallbackQuery event."""
    if isinstance(event, CallbackQuery):
        return event
    if isinstance(event, Update):
        return event.callback_query
    return None


def _resolve_event_kind(event: TelegramObject) -> Optional[str]:
    """Classify an incoming update as 'cb', 'msg', or None."""
    if _resolve_callback_query(event) is not None:
        return "cb"
    if isinstance(event, Message) or (
        isinstance(event, Update) and event.message is not None
    ):
        return "msg"
    return None


async def _safe_answer_callback(
    callback: CallbackQuery,
    text: Optional[str] = None,
) -> None:
    """Best-effort callback acknowledgement when dropping an update early."""
    try:
        if text is None:
            await callback.answer()
        else:
            await callback.answer(text)
    except TelegramAPIError as exc:
        logger.debug("Failed to answer dropped callback %s: %s", callback.id, exc)


class ThrottlingMiddleware(BaseMiddleware):
    """Per-user rate limiter separating callback taps and message bursts."""

    def __init__(
        self,
        callback_rate_limit: float = 0.25,
        message_rate_limit: float = 0.4,
        max_entries: int = 4096,
    ) -> None:
        super().__init__()
        self.callback_rate_limit = callback_rate_limit
        self.message_rate_limit = message_rate_limit
        self.max_entries = max_entries
        self._timestamps: dict[tuple[str, int], float] = {}

    def _prune_stale(self, now: float) -> None:
        ttl = max(self.callback_rate_limit, self.message_rate_limit) * 2
        stale = [k for k, ts in self._timestamps.items() if now - ts >= ttl]
        for k in stale:
            del self._timestamps[k]

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        kind = _resolve_event_kind(event)
        user_id = _resolve_user_id(event, data)
        if kind is None or user_id is None:
            return await handler(event, data)

        limit = (
            self.callback_rate_limit
            if kind == "cb"
            else self.message_rate_limit
        )
        now = time.monotonic()
        if len(self._timestamps) > self.max_entries:
            self._prune_stale(now)

        key = (kind, user_id)
        last_ts = self._timestamps.get(key)
        if last_ts is not None and now - last_ts < limit:
            callback = _resolve_callback_query(event)
            if callback is not None:
                await _safe_answer_callback(callback)
            return None

        self._timestamps[key] = now
        return await handler(event, data)


class UserLockMiddleware(BaseMiddleware):
    """Serialize updates per user_id and drop duplicate in-flight callbacks."""

    def __init__(
        self,
        busy_callback_text: str = "⏳ Запрос уже обрабатывается",
    ) -> None:
        super().__init__()
        self.busy_callback_text = busy_callback_text
        self._locks: weakref.WeakValueDictionary[int, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        lock = self._locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[user_id] = lock
        return lock

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user_id = _resolve_user_id(event, data)
        if user_id is None:
            return await handler(event, data)

        lock = self._get_lock(user_id)
        waited = lock.locked()
        if waited:
            callback = _resolve_callback_query(event)
            if callback is not None:
                await _safe_answer_callback(callback, self.busy_callback_text)
                return None

        async with lock:
            if waited:
                state = data.get("state")
                if state is not None:
                    data["raw_state"] = await state.get_state()
            return await handler(event, data)
