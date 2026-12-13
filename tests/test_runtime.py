import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage, SendPhoto
from aiogram.types import CallbackQuery, Chat, Message, User

import main
from bot.middlewares import throttling
from bot.middlewares.throttling import ThrottlingMiddleware, UserLockMiddleware
from bot.utils.telegram import safe_edit_or_send, safe_send_message, send_photo_card
from tests.conftest import CUSTOMER, OTHER_CUSTOMER


def telegram_message(user_id, bot):
    return Message(
        message_id=user_id, date=datetime(2030, 1, 1, tzinfo=timezone.utc),
        chat=Chat(id=user_id, type="private"), from_user=User(id=user_id, first_name="User", is_bot=False),
        text="test",
    ).as_(bot)


def callback(message, bot):
    return CallbackQuery(
        id="tap", from_user=message.from_user, chat_instance="chat", message=message, data="data",
    ).as_(bot)


async def test_throttling_is_per_user_and_update_type(monkeypatch, telegram_bot):
    now = 100.0
    monkeypatch.setattr(throttling, "time", SimpleNamespace(monotonic=lambda: now))
    middleware = ThrottlingMiddleware(callback_rate_limit=1, message_rate_limit=1)
    handler = AsyncMock(return_value="handled")
    msg = telegram_message(CUSTOMER, telegram_bot)
    tap = callback(msg, telegram_bot)
    other = telegram_message(OTHER_CUSTOMER, telegram_bot)

    assert await middleware(handler, msg, {}) == "handled"
    assert await middleware(handler, msg, {}) is None
    assert await middleware(handler, tap, {}) == "handled"
    assert await middleware(handler, tap, {}) is None
    assert await middleware(handler, other, {}) == "handled"
    now += 1
    assert await middleware(handler, tap, {}) == "handled"
    assert handler.await_count == 4
    [ack] = telegram_bot.session.calls
    assert isinstance(ack, AnswerCallbackQuery) and ack.callback_query_id == tap.id


async def test_user_lock_drops_inflight_taps_but_refreshes_state_for_waiting_messages(telegram_bot):
    current_message = telegram_message(CUSTOMER, telegram_bot)
    tap = callback(current_message, telegram_bot)
    started, release, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
    middleware = UserLockMiddleware()
    state = SimpleNamespace(get_state=AsyncMock(return_value="after_first_update"))

    async def hold_current_update(_event, _data):
        started.set()
        await release.wait()

    async def send_waiting_message():
        queued.set()
        return await middleware(
            next_handler, current_message, {"state": state, "raw_state": "before_first_update"},
        )

    next_handler = AsyncMock()
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        group.create_task(middleware(hold_current_update, current_message, {}))
        await started.wait()
        waiting = group.create_task(send_waiting_message())
        await queued.wait()
        try:
            assert not waiting.done()
            assert await middleware(next_handler, tap, {}) is None
            next_handler.assert_not_awaited()
        finally:
            release.set()
    next_handler.assert_awaited_once_with(
        current_message, {"state": state, "raw_state": "after_first_update"},
    )
    state.get_state.assert_awaited_once()
    [ack] = telegram_bot.session.calls
    assert "уже обрабатывается" in ack.text


@pytest.mark.parametrize("reason, expected_calls", [
    ("message is not modified", [EditMessageText]),
    ("message to edit not found", [EditMessageText, DeleteMessage, SendMessage]),
])
async def test_telegram_stale_message_handling(telegram_bot, reason, expected_calls):
    def fail_edit(method):
        if isinstance(method, EditMessageText):
            return TelegramBadRequest(method=method, message=reason)
        return None

    telegram_bot.session.failure = fail_edit
    msg = telegram_message(CUSTOMER, telegram_bot)
    rendered = await safe_edit_or_send(msg, "New content")
    assert [type(call) for call in telegram_bot.session.calls] == expected_calls
    if len(expected_calls) == 1:
        assert rendered is msg
    else:
        assert rendered.text == "New content" and rendered.chat.id == CUSTOMER


async def test_telegram_photo_card_preserves_full_text_past_caption_limit(telegram_bot):
    msg = telegram_message(CUSTOMER, telegram_bot)
    body = "x" * 1025
    rendered = await send_photo_card(msg, "cake", body)
    photo, text = telegram_bot.session.calls
    assert isinstance(photo, SendPhoto) and photo.caption is None
    assert isinstance(text, SendMessage) and text.text == body
    assert rendered.text == body


@pytest.mark.parametrize("eventual_success", [True, False])
async def test_safe_send_retries_once_after_flood_wait(telegram_bot, eventual_success):
    def simulate_failure(method):
        if len(telegram_bot.session.calls) == 1:
            return TelegramRetryAfter(method=method, message="Rate limited", retry_after=0)
        if not eventual_success:
            return TelegramForbiddenError(method=method, message="Blocked")
        return None

    telegram_bot.session.failure = simulate_failure
    assert await safe_send_message(telegram_bot, CUSTOMER, "test") is eventual_success
    assert [call.chat_id for call in telegram_bot.session.calls] == [CUSTOMER, CUSTOMER]


@pytest.mark.parametrize("succeeds", [True, False])
async def test_wait_for_database_retries_then_proceeds_or_raises(monkeypatch, succeeds):
    error = OSError("PostgreSQL unavailable")
    conn = SimpleNamespace(execute=AsyncMock(side_effect=[error, None if succeeds else error]))
    context = AsyncMock()
    context.__aenter__.return_value = conn
    engine = SimpleNamespace(dispose=AsyncMock(), connect=Mock(return_value=context))
    monkeypatch.setattr(main, "create_async_engine", lambda _: engine)
    monkeypatch.setattr(main, "MAX_DB_RETRIES", 2)
    monkeypatch.setattr(main, "DB_RETRY_DELAY", 0)

    if succeeds:
        await main.wait_for_database()
    else:
        with pytest.raises(RuntimeError, match="after 2 attempts") as raised:
            await main.wait_for_database()
        assert raised.value.__cause__ is error
    assert conn.execute.await_count == 2
    assert engine.dispose.await_count == 2


async def test_polling_shutdown_cancels_and_joins_background_workers(monkeypatch):
    labels = {"notifications", "reservations", "visibility"}
    started, cancelled = set(), set()
    all_started = asyncio.Event()
    started_polling = asyncio.Event()

    def worker(name):
        async def run(*_args, **_kwargs):
            started.add(name)
            if started == labels:
                all_started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.add(name)

        return run

    async def poll(_bot):
        started_polling.set()
        await asyncio.wait_for(all_started.wait(), 5)

    redis = SimpleNamespace(ping=AsyncMock(), aclose=AsyncMock())
    storage = SimpleNamespace(close=AsyncMock())
    dp = MagicMock()
    dp.storage = storage
    dp.start_polling = AsyncMock(side_effect=poll)
    log_config = Mock()
    migrations = Mock()
    monkeypatch.setattr(main, "wait_for_database", AsyncMock())
    monkeypatch.setattr(main, "apply_migrations", migrations)
    monkeypatch.setattr(main, "logging", SimpleNamespace(basicConfig=log_config, INFO=20))
    monkeypatch.setattr(main, "Redis", SimpleNamespace(from_url=Mock(return_value=redis)))
    monkeypatch.setattr(main, "RedisStorage", Mock(return_value=storage))
    monkeypatch.setattr(main, "Dispatcher", Mock(return_value=dp))
    monkeypatch.setattr(main, "get_all_routers", Mock())
    monkeypatch.setattr(main, "notification_scheduler_loop", worker("notifications"))
    monkeypatch.setattr(main, "reservation_cleanup_loop", worker("reservations"))
    monkeypatch.setattr(main, "stock_visibility_scheduler_loop", worker("visibility"))

    await main.main()
    assert started_polling.is_set() and cancelled == labels
    migrations.assert_called_once()
    redis.ping.assert_awaited_once()
    redis.aclose.assert_awaited_once()
    storage.close.assert_awaited_once()
