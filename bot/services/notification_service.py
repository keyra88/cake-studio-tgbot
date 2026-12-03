"""Notification subscriptions, immediate/scheduled broadcasts, and scheduler."""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timezone
from typing import Optional, Sequence

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.database.models import (
    Notification,
    NotificationStatus,
    NotificationSubscription,
    NotificationType,
)
from bot.utils.time import to_studio_tz

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE_ORDER: tuple[NotificationType, ...] = (
    NotificationType.ARRIVALS,
    NotificationType.ANNOUNCEMENTS,
    NotificationType.STOCK,
)

NOTIFICATION_TYPE_META: dict[NotificationType, dict[str, str]] = {
    NotificationType.ARRIVALS: {
        "emoji": "🍰",
        "title": "Поступления",
        "description": (
            "Уведомления о новых поступлениях десертов в наличие\n "
            "<i>Чтобы вы не пропустили момент, когда в студии появились новые десерты</i>"
        ),
    },
    NotificationType.ANNOUNCEMENTS: {
        "emoji": "📢",
        "title": "Анонсы",
        "description": (
            "Уведомления о грядущих поступлениях и их наполнении\n"
            "<i>Чтобы вы раньше всех узнавали, когда ожидаются новые поступления и что там будет</i>"
        ),
    },
    NotificationType.STOCK: {
        "emoji": "🧁",
        "title": "Актуальные остатки",
        "description": (
            "Уведомления о текущих остатках десертов в наличии\n"
            "<i>Чтобы вы раньше времени не расстроились, что не получилось заказать то, что хотелось</i>"
        ),
    },
}


def format_notification_message(ntype: NotificationType, text: str) -> str:
    """Format notification text with type header for delivery to subscribers."""
    meta = NOTIFICATION_TYPE_META[ntype]
    return f"{meta['emoji']} <b>{meta['title']}</b>\n\n{html.escape(text)}"


def format_scheduled_dt(dt: datetime) -> str:
    """Format a timezone-aware datetime in studio time (DD.MM.YYYY HH:MM)."""
    return to_studio_tz(dt).strftime("%d.%m.%Y %H:%M")


async def get_user_subscriptions(
    session: AsyncSession, user_id: int,
) -> set[NotificationType]:
    """Return the set of notification types a user is subscribed to."""
    result = await session.execute(
        select(NotificationSubscription.notification_type).where(
            NotificationSubscription.user_id == user_id,
            NotificationSubscription.notification_type.in_(list(NotificationType)),
        )
    )
    return set(result.scalars().all())


async def toggle_subscription(
    session: AsyncSession, user_id: int, ntype: NotificationType,
) -> bool:
    """Toggle subscription for a notification type. Returns True if subscribed."""
    result = await session.execute(
        select(NotificationSubscription).where(
            NotificationSubscription.user_id == user_id,
            NotificationSubscription.notification_type == ntype,
        )
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        await session.execute(
            delete(NotificationSubscription).where(
                NotificationSubscription.id == existing.id,
            )
        )
        await session.flush()
        return False

    sub = NotificationSubscription(user_id=user_id, notification_type=ntype)
    session.add(sub)
    await session.flush()
    return True


async def get_subscriber_ids(
    session: AsyncSession, ntype: NotificationType,
) -> list[int]:
    """Return Telegram IDs of all users subscribed to the given type."""
    result = await session.execute(
        select(NotificationSubscription.user_id).where(
            NotificationSubscription.notification_type == ntype,
        )
    )
    return list(result.scalars().all())


async def count_subscribers(
    session: AsyncSession, ntype: NotificationType,
) -> int:
    """Count subscribers for a given notification type."""
    result = await session.execute(
        select(func.count(NotificationSubscription.id)).where(
            NotificationSubscription.notification_type == ntype,
        )
    )
    return int(result.scalar_one() or 0)


async def create_notification(
    session: AsyncSession,
    ntype: NotificationType,
    text: str,
    created_by: int,
    scheduled_at: Optional[datetime] = None,
    status: NotificationStatus = NotificationStatus.SCHEDULED,
) -> Notification:
    """Create a notification record."""
    notification = Notification(
        notification_type=ntype,
        text=text,
        status=status,
        scheduled_at=scheduled_at,
        created_by=created_by,
    )
    session.add(notification)
    await session.flush()
    return notification


async def get_scheduled_notifications(
    session: AsyncSession,
) -> Sequence[Notification]:
    """Return all pending scheduled notifications ordered by send time."""
    result = await session.execute(
        select(Notification)
        .where(
            Notification.status == NotificationStatus.SCHEDULED,
            Notification.notification_type.in_(list(NotificationType)),
        )
        .order_by(Notification.scheduled_at.asc())
    )
    return result.scalars().all()


async def get_notification(
    session: AsyncSession, notification_id: int,
) -> Optional[Notification]:
    return await session.get(Notification, notification_id)


async def cancel_notification(
    session: AsyncSession, notification_id: int,
) -> Optional[Notification]:
    """Cancel a scheduled notification if it has not been sent yet."""
    notification = await session.get(Notification, notification_id)
    if notification is None:
        return None
    if notification.status == NotificationStatus.SCHEDULED:
        notification.status = NotificationStatus.CANCELLED
        await session.flush()
    return notification


DISPATCH_SEND_DELAY = 0.04
SCHEDULER_ITERATION_TIMEOUT = 300.0


async def _send_to_subscribers(
    bot: Bot,
    notification_id: int,
    payload: str,
    subscriber_ids: Sequence[int],
    *,
    send_delay: float = DISPATCH_SEND_DELAY,
) -> tuple[int, list[int]]:
    """Deliver a notification over Telegram API without holding any DB transaction."""
    sent_count = 0
    blocked_user_ids: list[int] = []
    for idx, uid in enumerate(subscriber_ids):
        if idx > 0 and send_delay > 0:
            await asyncio.sleep(send_delay)
        try:
            await bot.send_message(uid, payload)
            sent_count += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await bot.send_message(uid, payload)
                sent_count += 1
            except TelegramForbiddenError:
                blocked_user_ids.append(uid)
                logger.info(
                    "User %d blocked the bot during retry; cleaning up subscriptions",
                    uid,
                )
            except TelegramAPIError as retry_exc:
                logger.warning(
                    "Failed to send notification #%d to user %d after retry: %s",
                    notification_id,
                    uid,
                    retry_exc,
                )
        except TelegramForbiddenError:
            blocked_user_ids.append(uid)
            logger.info(
                "User %d blocked the bot; removing stale subscriptions (notification #%d)",
                uid,
                notification_id,
            )
        except TelegramAPIError as exc:
            logger.warning(
                "Failed to send notification #%d to user %d: %s",
                notification_id,
                uid,
                exc,
            )
    return sent_count, blocked_user_ids


async def claim_notification_for_sending(
    session: AsyncSession,
    notification_id: int,
) -> Optional[tuple[int, str, list[int]]]:
    """Transition a SCHEDULED notification to SENDING and load its recipients."""
    result = await session.execute(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.status == NotificationStatus.SCHEDULED,
        )
        .with_for_update()
    )
    notification = result.scalar_one_or_none()
    if notification is None:
        return None

    notification.status = NotificationStatus.SENDING
    subscriber_ids = await get_subscriber_ids(
        session, notification.notification_type,
    )
    payload = format_notification_message(
        notification.notification_type, notification.text,
    )
    await session.flush()
    return notification.id, payload, subscriber_ids


async def finalize_notification_dispatch(
    session: AsyncSession,
    notification_id: int,
    sent_count: int,
    blocked_user_ids: Sequence[int],
) -> Optional[Notification]:
    """Persist SENT status, delivery count, and remove blocked subscriptions."""
    if blocked_user_ids:
        await session.execute(
            delete(NotificationSubscription).where(
                NotificationSubscription.user_id.in_(list(blocked_user_ids)),
            )
        )

    notification = await session.get(Notification, notification_id)
    if notification is None:
        return None

    notification.status = NotificationStatus.SENT
    notification.sent_at = datetime.now(timezone.utc)
    notification.sent_count = sent_count
    await session.flush()
    return notification


async def complete_notification_dispatch(
    bot: Bot,
    session_factory: async_sessionmaker,
    notification_id: int,
    payload: str,
    subscriber_ids: Sequence[int],
    *,
    send_delay: float = DISPATCH_SEND_DELAY,
) -> int:
    """Send messages outside DB transactions, then persist delivery result."""
    sent_count, blocked_user_ids = await _send_to_subscribers(
        bot,
        notification_id,
        payload,
        subscriber_ids,
        send_delay=send_delay,
    )
    async with session_factory() as session:
        await finalize_notification_dispatch(
            session, notification_id, sent_count, blocked_user_ids,
        )
        await session.commit()
    return sent_count


async def dispatch_notification(
    bot: Bot,
    session_factory: async_sessionmaker,
    notification_id: int,
    *,
    send_delay: float = DISPATCH_SEND_DELAY,
) -> Optional[int]:
    """Claim a notification as SENDING, deliver to subscribers, and mark SENT."""
    async with session_factory() as session:
        claimed = await claim_notification_for_sending(session, notification_id)
        await session.commit()
    if claimed is None:
        return None

    claimed_id, payload, subscriber_ids = claimed
    return await complete_notification_dispatch(
        bot,
        session_factory,
        claimed_id,
        payload,
        subscriber_ids,
        send_delay=send_delay,
    )


async def process_due_notifications(
    bot: Bot,
    session_factory: async_sessionmaker,
    *,
    send_delay: float = DISPATCH_SEND_DELAY,
) -> int:
    """Claim due notifications as SENDING, dispatch over API, and mark each SENT."""
    now = datetime.now(timezone.utc)
    claimed_items: list[tuple[int, str, list[int]]] = []
    subscribers_by_type: dict[NotificationType, list[int]] = {}

    async with session_factory() as session:
        result = await session.execute(
            select(Notification)
            .where(
                Notification.status == NotificationStatus.SCHEDULED,
                Notification.notification_type.in_(list(NotificationType)),
                Notification.scheduled_at.is_not(None),
                Notification.scheduled_at <= now,
            )
            .order_by(Notification.scheduled_at.asc())
            .with_for_update(skip_locked=True)
        )
        due = result.scalars().all()
        for notification in due:
            notification.status = NotificationStatus.SENDING
            ntype = notification.notification_type
            if ntype not in subscribers_by_type:
                subscribers_by_type[ntype] = await get_subscriber_ids(
                    session, ntype,
                )
            payload = format_notification_message(ntype, notification.text)
            claimed_items.append(
                (notification.id, payload, list(subscribers_by_type[ntype])),
            )
        await session.commit()

    dispatched = 0
    for notif_id, payload, subscriber_ids in claimed_items:
        await complete_notification_dispatch(
            bot,
            session_factory,
            notif_id,
            payload,
            subscriber_ids,
            send_delay=send_delay,
        )
        dispatched += 1
    return dispatched


async def notification_scheduler_loop(
    bot: Bot,
    session_factory: async_sessionmaker,
    interval: float = 15.0,
    iteration_timeout: float = SCHEDULER_ITERATION_TIMEOUT,
) -> None:
    """Background loop that periodically dispatches due scheduled notifications."""
    logger.info(
        "🔔 Notification scheduler started (interval=%ss, timeout=%ss)",
        interval,
        iteration_timeout,
    )
    while True:
        try:
            count = await asyncio.wait_for(
                process_due_notifications(bot, session_factory),
                timeout=iteration_timeout,
            )
            if count:
                logger.info("📣 Dispatched %d scheduled notification(s)", count)
        except asyncio.CancelledError:
            logger.info("🔔 Notification scheduler stopped")
            raise
        except asyncio.TimeoutError:
            logger.error(
                "Notification scheduler iteration timed out after %.1fs",
                iteration_timeout,
            )
        except Exception:
            logger.exception("Error in notification scheduler loop")
        await asyncio.sleep(interval)
