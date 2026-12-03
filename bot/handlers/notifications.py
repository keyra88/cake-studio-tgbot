"""Customer handlers for notification subscriptions and type info."""

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import NotificationType
from bot.keyboards.notification_kb import (
    NotifySubCB,
    customer_notifications_kb,
    notifications_info_kb,
)
from bot.services.notification_service import (
    NOTIFICATION_TYPE_META,
    NOTIFICATION_TYPE_ORDER,
    get_user_subscriptions,
    toggle_subscription,
)
from bot.services.reservation_service import release_user_reservations
from bot.services.user_service import ensure_user

router = Router()


def _notifications_menu_text(subscribed: set[NotificationType]) -> str:
    count = len(subscribed)
    return (
        "🔔 <b>Уведомления</b>\n\n"
        "Выберите типы уведомлений, на которые хотите подписаться.\n"
        f"Активных подписок: <b>{count} из {len(NOTIFICATION_TYPE_ORDER)}</b>"
    )


def _notifications_info_text() -> str:
    lines = ["ℹ️ <b>Информация о типах уведомлений</b>\n"]
    for ntype in NOTIFICATION_TYPE_ORDER:
        meta = NOTIFICATION_TYPE_META[ntype]
        lines.append(
            f"{meta['emoji']} <b>{meta['title']}</b>\n{meta['description']}"
        )
    return "\n\n".join(lines)


@router.message(Command("notifications"))
@router.message(F.text == "🔔 Уведомления")
async def show_notifications_menu(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await ensure_user(
        session,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
    )
    subscribed = await get_user_subscriptions(session, message.from_user.id)
    await message.answer(
        _notifications_menu_text(subscribed),
        reply_markup=customer_notifications_kb(subscribed),
    )


@router.callback_query(NotifySubCB.filter(F.action == "menu"))
async def notifications_menu_cb(
    callback: CallbackQuery, session: AsyncSession,
) -> None:
    await ensure_user(
        session,
        user_id=callback.from_user.id,
        full_name=callback.from_user.full_name,
        username=callback.from_user.username,
    )
    subscribed = await get_user_subscriptions(session, callback.from_user.id)
    await callback.message.edit_text(
        _notifications_menu_text(subscribed),
        reply_markup=customer_notifications_kb(subscribed),
    )
    await callback.answer()


@router.callback_query(NotifySubCB.filter(F.action == "toggle"))
async def toggle_notification_sub(
    callback: CallbackQuery,
    callback_data: NotifySubCB,
    session: AsyncSession,
) -> None:
    try:
        ntype = NotificationType(callback_data.ntype)
    except ValueError:
        await ensure_user(
            session,
            user_id=callback.from_user.id,
            full_name=callback.from_user.full_name,
            username=callback.from_user.username,
        )
        subscribed = await get_user_subscriptions(session, callback.from_user.id)
        await callback.message.edit_text(
            _notifications_menu_text(subscribed),
            reply_markup=customer_notifications_kb(subscribed),
        )
        await callback.answer(
            "Этот тип уведомлений больше недоступен", show_alert=True,
        )
        return

    await ensure_user(
        session,
        user_id=callback.from_user.id,
        full_name=callback.from_user.full_name,
        username=callback.from_user.username,
    )
    is_sub = await toggle_subscription(session, callback.from_user.id, ntype)
    subscribed = await get_user_subscriptions(session, callback.from_user.id)
    meta = NOTIFICATION_TYPE_META[ntype]

    await callback.message.edit_text(
        _notifications_menu_text(subscribed),
        reply_markup=customer_notifications_kb(subscribed),
    )
    status = "Подписка оформлена ✅" if is_sub else "Подписка отключена"
    await callback.answer(f"{meta['emoji']} {meta['title']}: {status}")


@router.callback_query(NotifySubCB.filter(F.action == "info"))
async def notifications_info_cb(callback: CallbackQuery) -> None:
    await callback.message.edit_text(
        _notifications_info_text(),
        reply_markup=notifications_info_kb(),
    )
    await callback.answer()
