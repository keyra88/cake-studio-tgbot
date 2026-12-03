"""Admin handlers for creating, sending, and scheduling notifications."""

from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.database.models import NotificationStatus, NotificationType
from bot.database.session import async_session_factory
from bot.filters.admin import AdminFilter
from bot.filters.text import StateTextFilter
from bot.keyboards.admin import AdminMenuCB
from bot.keyboards.notification_kb import (
    AdminNotifyCB,
    admin_notifications_menu_kb,
    admin_notify_confirm_kb,
    admin_notify_nav_kb,
    admin_notify_send_mode_kb,
    admin_notify_type_kb,
    admin_scheduled_detail_kb,
    admin_scheduled_notifications_kb,
)
from bot.services.notification_service import (
    NOTIFICATION_TYPE_META,
    cancel_notification,
    claim_notification_for_sending,
    complete_notification_dispatch,
    count_subscribers,
    create_notification,
    format_notification_message,
    format_scheduled_dt,
    get_notification,
    get_scheduled_notifications,
)
from bot.states.admin_states import CreateNotificationStates
from bot.utils.time import STUDIO_TZ, now_studio
from bot.utils.validation import clean_text

router = Router()
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())


@router.callback_query(AdminMenuCB.filter(F.action == "notifications"))
@router.callback_query(AdminNotifyCB.filter(F.action == "menu"))
async def admin_notifications_menu(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "📣 <b>Панель уведомлений</b>\n\nВыберите действие:",
        reply_markup=admin_notifications_menu_kb(),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "create"))
async def admin_notify_create_start(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.select_type)
    await callback.message.edit_text(
        "📣 <b>Новое уведомление</b>\n\nВыберите тип уведомления:",
        reply_markup=admin_notify_type_kb(),
    )
    await callback.answer()


@router.callback_query(
    CreateNotificationStates.select_type,
    AdminNotifyCB.filter(F.action == "select_type"),
)
async def admin_notify_select_type(
    callback: CallbackQuery,
    callback_data: AdminNotifyCB,
    state: FSMContext,
) -> None:
    try:
        ntype = NotificationType(callback_data.ntype)
    except ValueError:
        await callback.answer("Неверный тип", show_alert=True)
        return

    meta = NOTIFICATION_TYPE_META[ntype]
    await state.update_data(notification_type=ntype.value)
    await state.set_state(CreateNotificationStates.enter_text)
    await callback.message.edit_text(
        f"{meta['emoji']} Тип: <b>{meta['title']}</b>\n\n"
        f"✏️ Введите текст уведомления:",
        reply_markup=admin_notify_nav_kb("create"),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "back_text"))
async def admin_notify_back_text(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    data = await state.get_data()
    ntype_val = data.get("notification_type")
    if not ntype_val:
        await state.set_state(CreateNotificationStates.select_type)
        await callback.message.edit_text(
            "📣 <b>Новое уведомление</b>\n\nВыберите тип уведомления:",
            reply_markup=admin_notify_type_kb(),
        )
        await callback.answer()
        return
    meta = NOTIFICATION_TYPE_META[NotificationType(ntype_val)]
    await state.set_state(CreateNotificationStates.enter_text)
    await callback.message.edit_text(
        f"{meta['emoji']} Тип: <b>{meta['title']}</b>\n\n"
        f"✏️ Введите текст уведомления:",
        reply_markup=admin_notify_nav_kb("create"),
    )
    await callback.answer()


@router.message(CreateNotificationStates.enter_text, StateTextFilter())
async def admin_notify_enter_text(
    message: Message, state: FSMContext,
) -> None:
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Создание уведомления отменено.",
            reply_markup=admin_notify_nav_kb("menu"),
        )
        return

    raw_text = (message.text or "").strip()
    if not raw_text:
        await message.answer(
            "✏️ Пожалуйста, отправьте текстовое сообщение.",
            reply_markup=admin_notify_nav_kb("create"),
        )
        return

    text = clean_text(raw_text, max_len=3500)
    if text is None:
        await message.answer(
            f"⚠️ Текст слишком длинный ({len(raw_text)}/3500 символов). "
            "Сократите сообщение и отправьте снова:",
            reply_markup=admin_notify_nav_kb("create"),
        )
        return

    await state.update_data(text=text)
    await state.set_state(CreateNotificationStates.select_send_mode)
    await message.answer(
        f"📝 Длина текста: {len(text)}/3500 символов.\n\n"
        "⏰ Когда отправить уведомление?",
        reply_markup=admin_notify_send_mode_kb(),
    )


@router.callback_query(AdminNotifyCB.filter(F.action == "back_mode"))
async def admin_notify_back_mode(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.select_send_mode)
    await callback.message.edit_text(
        "⏰ Когда отправить уведомление?",
        reply_markup=admin_notify_send_mode_kb(),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "back_dt"))
async def admin_notify_back_dt(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.enter_scheduled_at)
    await callback.message.edit_text(
        "🕒 Введите дату и время отправки (МСК) в формате:\n"
        "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
        "Например: <code>30.11.2026 12:00</code>",
        reply_markup=admin_notify_nav_kb("back_mode"),
    )
    await callback.answer()


@router.callback_query(
    CreateNotificationStates.select_send_mode,
    AdminNotifyCB.filter(F.action == "send_mode"),
)
async def admin_notify_send_mode(
    callback: CallbackQuery,
    callback_data: AdminNotifyCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if callback_data.ntype == "later":
        await state.set_state(CreateNotificationStates.enter_scheduled_at)
        await callback.message.edit_text(
            "🕒 Введите дату и время отправки (МСК) в формате:\n"
            "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
            "Например: <code>30.11.2026 12:00</code>",
            reply_markup=admin_notify_nav_kb("back_mode"),
        )
        await callback.answer()
        return

    data = await state.get_data()
    ntype = NotificationType(data["notification_type"])
    sub_count = await count_subscribers(session, ntype)
    preview = format_notification_message(ntype, data["text"])

    await state.update_data(scheduled_at=None)
    await state.set_state(CreateNotificationStates.confirm)
    await callback.message.edit_text(
        f"📋 <b>Подтверждение отправки</b>\n\n"
        f"👥 Подписчиков: <b>{sub_count}</b>\n"
        f"⏰ Отправка: <b>сейчас</b>\n\n"
        f"<b>Предпросмотр:</b>\n{preview}",
        reply_markup=admin_notify_confirm_kb(is_scheduled=False),
    )
    await callback.answer()


@router.message(CreateNotificationStates.enter_scheduled_at, StateTextFilter())
async def admin_notify_enter_scheduled_at(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Создание уведомления отменено.",
            reply_markup=admin_notify_nav_kb("menu"),
        )
        return

    try:
        dt = datetime.strptime((message.text or "").strip(), "%d.%m.%Y %H:%M")
    except ValueError:
        await message.answer(
            "⚠️ Неверный формат. Введите дату и время в формате:\n"
            "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
            "Например: <code>30.11.2026 12:00</code>",
            reply_markup=admin_notify_nav_kb("back_mode"),
        )
        return

    dt_msk = dt.replace(tzinfo=STUDIO_TZ)
    if dt_msk <= now_studio():
        await message.answer(
            "⚠️ Дата и время отправки должны быть в будущем. Попробуйте снова:",
            reply_markup=admin_notify_nav_kb("back_mode"),
        )
        return

    data = await state.get_data()
    ntype = NotificationType(data["notification_type"])
    sub_count = await count_subscribers(session, ntype)
    preview = format_notification_message(ntype, data["text"])

    await state.update_data(scheduled_at=dt_msk.isoformat())
    await state.set_state(CreateNotificationStates.confirm)
    await message.answer(
        f"📋 <b>Подтверждение отложенного уведомления</b>\n\n"
        f"👥 Подписчиков сейчас: <b>{sub_count}</b>\n"
        f"🕒 Запланировано на: <b>{format_scheduled_dt(dt_msk)} (МСК)</b>\n\n"
        f"<b>Предпросмотр:</b>\n{preview}",
        reply_markup=admin_notify_confirm_kb(is_scheduled=True),
    )


@router.callback_query(
    CreateNotificationStates.confirm,
    AdminNotifyCB.filter(F.action == "confirm_send"),
)
async def admin_notify_confirm_send(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    session_factory: async_sessionmaker = async_session_factory,
) -> None:
    data = await state.get_data()
    ntype = NotificationType(data["notification_type"])
    text = data["text"]
    sched_iso = data.get("scheduled_at")
    scheduled_dt = datetime.fromisoformat(sched_iso) if sched_iso else None

    notif = await create_notification(
        session=session,
        ntype=ntype,
        text=text,
        created_by=callback.from_user.id,
        scheduled_at=scheduled_dt,
        status=NotificationStatus.SCHEDULED,
    )
    await state.clear()

    if scheduled_dt is not None:
        await callback.message.edit_text(
            f"🕒 Уведомление <b>#{notif.id}</b> запланировано на "
            f"<b>{format_scheduled_dt(scheduled_dt)} (МСК)</b>.",
            reply_markup=admin_notifications_menu_kb(),
        )
    else:
        claimed = await claim_notification_for_sending(session, notif.id)
        await session.commit()
        if claimed is None:
            await callback.answer("Уведомление уже отправляется", show_alert=True)
            return
        notif_id, payload, subscriber_ids = claimed
        sent_count = await complete_notification_dispatch(
            bot, session_factory, notif_id, payload, subscriber_ids,
        )
        await callback.message.edit_text(
            f"✅ Уведомление <b>#{notif_id}</b> отправлено!\n"
            f"Доставлено получателям: <b>{sent_count}</b>.",
            reply_markup=admin_notifications_menu_kb(),
        )

    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "cancel_fsm"))
async def admin_notify_cancel_fsm(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "📣 <b>Панель уведомлений</b>\n\nВыберите действие:",
        reply_markup=admin_notifications_menu_kb(),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "scheduled"))
async def admin_scheduled_list(
    callback: CallbackQuery, session: AsyncSession,
) -> None:
    notifications = await get_scheduled_notifications(session)
    if not notifications:
        await callback.message.edit_text(
            "🕒 Отложенных уведомлений пока нет.",
            reply_markup=admin_notifications_menu_kb(),
        )
        await callback.answer()
        return

    await callback.message.edit_text(
        "🕒 <b>Отложенные уведомления</b>\n\nВыберите уведомление:",
        reply_markup=admin_scheduled_notifications_kb(list(notifications)),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "view"))
async def admin_scheduled_view(
    callback: CallbackQuery,
    callback_data: AdminNotifyCB,
    session: AsyncSession,
) -> None:
    notif = await get_notification(session, callback_data.id)
    if not notif or notif.status != NotificationStatus.SCHEDULED:
        await callback.answer("Уведомление не найдено", show_alert=True)
        return

    sub_count = await count_subscribers(session, notif.notification_type)
    dt_str = (
        format_scheduled_dt(notif.scheduled_at) if notif.scheduled_at else "—"
    )
    preview = format_notification_message(notif.notification_type, notif.text)
    await callback.message.edit_text(
        f"🕒 <b>Отложенное уведомление #{notif.id}</b>\n\n"
        f"📅 Отправка: <b>{dt_str} (МСК)</b>\n"
        f"👥 Подписчиков: <b>{sub_count}</b>\n\n"
        f"{preview}",
        reply_markup=admin_scheduled_detail_kb(notif.id),
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "send_now"))
async def admin_scheduled_send_now(
    callback: CallbackQuery,
    callback_data: AdminNotifyCB,
    session: AsyncSession,
    bot: Bot,
    session_factory: async_sessionmaker = async_session_factory,
) -> None:
    claimed = await claim_notification_for_sending(session, callback_data.id)
    await session.commit()
    if claimed is None:
        await callback.answer(
            "Уведомление уже отправляется, отправлено или отменено",
            show_alert=True,
        )
        return

    notif_id, payload, subscriber_ids = claimed
    sent_count = await complete_notification_dispatch(
        bot, session_factory, notif_id, payload, subscriber_ids,
    )
    await callback.message.edit_text(
        f"✅ Уведомление <b>#{notif_id}</b> отправлено!\n"
        f"Доставлено получателям: <b>{sent_count}</b>.",
        reply_markup=admin_notifications_menu_kb(),
    )
    await callback.answer("Отправлено ✅")


@router.callback_query(AdminNotifyCB.filter(F.action == "cancel_sched"))
async def admin_scheduled_cancel(
    callback: CallbackQuery,
    callback_data: AdminNotifyCB,
    session: AsyncSession,
) -> None:
    notif = await cancel_notification(session, callback_data.id)
    if not notif:
        await callback.answer("Уведомление не найдено", show_alert=True)
        return

    await callback.answer("Отправка отменена ✅")
    notifications = await get_scheduled_notifications(session)
    if not notifications:
        await callback.message.edit_text(
            "🕒 Отложенных уведомлений больше нет.",
            reply_markup=admin_notifications_menu_kb(),
        )
        return
    await callback.message.edit_text(
        "🕒 <b>Отложенные уведомления</b>\n\nВыберите уведомление:",
        reply_markup=admin_scheduled_notifications_kb(list(notifications)),
    )


@router.message(
    StateFilter(
        CreateNotificationStates.enter_text,
        CreateNotificationStates.enter_scheduled_at,
    ),
    ~F.text,
)
async def admin_notify_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
