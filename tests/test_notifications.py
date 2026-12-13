import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import AnswerCallbackQuery, SendMessage, SendPhoto
from sqlalchemy import select

from bot.database.models import Notification, NotificationStatus, NotificationType
from bot.keyboards.admin.callbacks import AdminMenuCB
from bot.keyboards.notification_kb import AdminNotifyCB, NotifySubCB
from bot.services.notification_service import (
    create_notification, dispatch_notification, get_user_subscriptions, process_due_notifications,
    toggle_subscription,
)
from bot.utils.time import now_studio
from tests.conftest import ADMIN, CUSTOMER, OTHER_CUSTOMER
from tests.data import add_customer
from tests.telegram import photo_payload, responses

pytestmark = pytest.mark.integration
CONFIRM = AdminNotifyCB(action="confirm_send")
STOCK = NotificationType.STOCK


async def open_draft(telegram, ntype):
    menu = await telegram.tap(ADMIN, AdminMenuCB(action="notifications"))
    types = await telegram.tap(ADMIN, AdminNotifyCB(action="create"), rendered=menu)
    await telegram.tap(
        ADMIN, AdminNotifyCB(action="select_type", ntype=ntype.value), rendered=types,
    )


async def test_admin_sends_formatted_photo_only_to_matching_subscribers(telegram, db):
    await telegram.message(ADMIN, "/start")
    await telegram.tap(CUSTOMER, NotifySubCB(action="toggle", ntype=STOCK.value))
    await telegram.tap(OTHER_CUSTOMER, NotifySubCB(action="toggle", ntype="ANNOUNCEMENTS"))
    await open_draft(telegram, STOCK)
    modes = await telegram.message(
        ADMIN, photo=photo_payload("broadcast"), caption="Fresh & ready",
        caption_entities=[{"type": "bold", "offset": 0, "length": 5}],
    )
    preview = await telegram.tap(ADMIN, AdminNotifyCB(action="send_mode", ntype="now"), rendered=modes)
    assert "<b>Fresh</b> &amp; ready" in responses(preview)
    sent = await telegram.tap(ADMIN, CONFIRM, rendered=preview)
    photo = [call for call in sent if isinstance(call, SendPhoto)]
    assert [(call.chat_id, call.photo) for call in photo] == [(CUSTOMER, "broadcast")]
    assert "<b>Fresh</b> &amp; ready" in photo[0].caption
    assert "Доставлено получателям: <b>1</b>" in responses(sent, ADMIN)
    assert not await telegram.tap(ADMIN, CONFIRM)
    async with db() as session:
        record = (await session.scalars(select(Notification))).one()
        assert record.notification_type == STOCK
        assert record.status == NotificationStatus.SENT
        assert record.sent_count == 1
        assert record.is_html is True
        assert record.sent_at is not None


@pytest.mark.parametrize("admin_action", ["send_now", "cancel_sched"])
async def test_scheduled_broadcast_can_be_inspected_and_sent_early_or_cancelled(telegram, db, admin_action):
    await telegram.message(ADMIN, "/start")
    await telegram.tap(CUSTOMER, NotifySubCB(action="toggle", ntype=STOCK.value))
    await open_draft(telegram, STOCK)
    invalid = await telegram.message(ADMIN, "a" * 3501)
    assert "слишком длинный" in responses(invalid)
    photo_step = await telegram.message(ADMIN, "Завтрашняя витрина <Лети>")
    mode_step = await telegram.tap(ADMIN, AdminNotifyCB(action="skip_photo"), rendered=photo_step)
    await telegram.tap(ADMIN, AdminNotifyCB(action="send_mode", ntype="later"), rendered=mode_step)
    assert "Неверный формат" in responses(await telegram.message(ADMIN, "tomorrow"))
    assert "в будущем" in responses(await telegram.message(ADMIN, "01.01.2000 12:00"))
    future = (now_studio() + timedelta(days=1)).replace(second=0, microsecond=0)
    preview = await telegram.message(ADMIN, future.strftime("%d.%m.%Y %H:%M"))
    planned = await telegram.tap(ADMIN, CONFIRM, rendered=preview)
    assert "запланировано" in responses(planned)
    assert responses(planned, CUSTOMER) == ""
    async with db() as session:
        record = (await session.scalars(select(Notification))).one()
        assert record.status == NotificationStatus.SCHEDULED
        assert record.scheduled_at == future.astimezone(timezone.utc)

    listing = await telegram.tap(ADMIN, AdminNotifyCB(action="scheduled"), rendered=planned)
    detail = await telegram.tap(ADMIN, AdminNotifyCB(action="view", id=record.id), rendered=listing)
    assert "Завтрашняя витрина &lt;Лети&gt;" in responses(detail)
    action = AdminNotifyCB(action=admin_action, id=record.id)
    result = await telegram.tap(ADMIN, action, rendered=detail)
    stale = await telegram.tap(ADMIN, AdminNotifyCB(action="send_now", id=record.id))
    assert any(call.show_alert for call in stale if isinstance(call, AnswerCallbackQuery))
    async with db() as session:
        updated = await session.get(Notification, record.id)
        if admin_action == "send_now":
            assert updated.status == NotificationStatus.SENT
            assert updated.sent_count == 1
            assert "Завтрашняя витрина &lt;Лети&gt;" in responses(result, CUSTOMER)
        else:
            assert updated.status == NotificationStatus.CANCELLED
            assert updated.sent_count == 0
            assert responses(result, CUSTOMER) == ""


async def test_notification_workers_claim_once_and_leave_future_and_cancelled_rows_alone(db, telegram_bot):
    async with db.begin() as session:
        for uid in (CUSTOMER, ADMIN):
            await add_customer(session, uid)
        await toggle_subscription(session, CUSTOMER, STOCK)
        now = datetime.now(timezone.utc)
        due = await create_notification(
            session, STOCK, "<legacy>", ADMIN, now - timedelta(minutes=1), is_html=False,
        )
        future = await create_notification(session, STOCK, "Future", ADMIN, now + timedelta(hours=1))
        cancelled = await create_notification(
            session, STOCK, "Cancelled", ADMIN, now - timedelta(minutes=1),
            status=NotificationStatus.CANCELLED,
        )

    results = await asyncio.wait_for(asyncio.gather(
        process_due_notifications(telegram_bot, db, send_delay=0),
        process_due_notifications(telegram_bot, db, send_delay=0),
    ), 5)
    assert sorted(results) == [0, 1]
    outgoing = telegram_bot.session.calls
    assert len(outgoing) == 1
    assert outgoing[0].chat_id == CUSTOMER
    assert "&lt;legacy&gt;" in outgoing[0].text
    async with db() as session:
        assert (await session.get(Notification, due.id)).status == NotificationStatus.SENT
        assert (await session.get(Notification, future.id)).status == NotificationStatus.SCHEDULED
        assert (await session.get(Notification, cancelled.id)).status == NotificationStatus.CANCELLED


async def test_delivery_retries_flood_wait_removes_blocked_users_and_counts_successes(db, telegram_bot):
    flaky, blocked, failed, healthy = (301, 302, 303, 304)
    async with db.begin() as session:
        await add_customer(session, ADMIN)
        for uid in (flaky, blocked, failed, healthy):
            await add_customer(session, uid)
            await toggle_subscription(session, uid, STOCK)
            await toggle_subscription(session, uid, NotificationType.ARRIVALS)
        record = await create_notification(session, STOCK, "Новинки", ADMIN)

    def simulate_failure(method):
        if method.chat_id == flaky and sum(
            call.chat_id == flaky for call in telegram_bot.session.calls
        ) == 1:
            return TelegramRetryAfter(method=method, message="Flood wait", retry_after=0)
        if method.chat_id == blocked:
            return TelegramForbiddenError(method=method, message="Blocked")
        if method.chat_id == failed:
            return TelegramBadRequest(method=method, message="Bad request")
        return None

    telegram_bot.session.failure = simulate_failure
    assert await dispatch_notification(telegram_bot, db, record.id, send_delay=0) == 2
    assert await dispatch_notification(telegram_bot, db, record.id, send_delay=0) is None
    assert Counter(call.chat_id for call in telegram_bot.session.calls) == {
        flaky: 2, blocked: 1, failed: 1, healthy: 1,
    }
    async with db() as session:
        stored = await session.get(Notification, record.id)
        assert (stored.status, stored.sent_count) == (NotificationStatus.SENT, 2)
        assert await get_user_subscriptions(session, blocked) == set()
        for uid in (flaky, failed, healthy):
            assert await get_user_subscriptions(session, uid) == {STOCK, NotificationType.ARRIVALS}


async def test_long_photo_broadcast_sends_full_text_in_separate_message(db, telegram_bot):
    body = "Десерт " * 180
    async with db.begin() as session:
        for uid in (CUSTOMER, ADMIN):
            await add_customer(session, uid)
        await toggle_subscription(session, CUSTOMER, STOCK)
        record = await create_notification(session, STOCK, body, ADMIN, photo_file_id="large")
    assert await dispatch_notification(telegram_bot, db, record.id, send_delay=0) == 1
    photo, message = telegram_bot.session.calls
    assert isinstance(photo, SendPhoto) and photo.photo == "large" and photo.caption is None
    assert isinstance(message, SendMessage) and message.text.endswith(body)
    assert photo.chat_id == message.chat_id == CUSTOMER
