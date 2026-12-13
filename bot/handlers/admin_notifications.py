"""Admin handlers for creating, sending, and scheduling rich/photo notifications."""

from datetime import datetime
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter, or_f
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
    admin_notify_photo_kb,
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
from bot.utils.telegram import (
    CAPTION_LIMIT,
    safe_delete_message,
    safe_edit_or_send,
    send_photo_card,
)
from bot.utils.time import STUDIO_TZ, now_studio

router = Router()
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())

MAX_PLAIN_NOTIFY_LEN = 3500
MAX_HTML_NOTIFY_LEN = 7500


def _enter_text_prompt(ntype: NotificationType) -> str:
    meta = NOTIFICATION_TYPE_META[ntype]
    return (
        f"{meta['emoji']} Тип: <b>{meta['title']}</b>\n\n"
        "✏️ Введите текст уведомления "
        "(поддерживается форматирование: <b>жирный</b>, <i>курсив</i>, "
        "<s>зачёркнутый</s> и т.д.).\n\n"
        "💡 Вы также можете сразу отправить фото с подписью:"
    )


async def _show_send_mode_prompt(
    target_msg: Message,
    state: FSMContext,
    data: dict,
    *,
    edit: bool,
) -> None:
    await state.set_state(CreateNotificationStates.select_send_mode)
    plain_len = data.get("plain_len", len(data.get("text", "")))
    has_photo = bool(data.get("photo_file_id"))
    photo_line = "📷 Фото: <b>прикреплено</b>\n" if has_photo else ""
    extra_note = (
        "\n⚠️ Так как текст с заголовком длиннее 1024 символов, "
        "фото и текст отправятся двумя сообщениями.\n"
        if has_photo and len(data.get("text", "")) > CAPTION_LIMIT - 80
        else ""
    )
    await safe_edit_or_send(
        target_msg,
        f"📝 Длина текста: {plain_len}/{MAX_PLAIN_NOTIFY_LEN} символов.\n"
        f"{photo_line}{extra_note}\n"
        "⏰ Когда отправить уведомление?",
        reply_markup=admin_notify_send_mode_kb(),
        edit=edit,
    )


async def _show_confirm_preview(
    target_msg: Message,
    state: FSMContext,
    session: AsyncSession,
    scheduled_dt: Optional[datetime],
    *,
    edit: bool,
) -> None:
    data = await state.get_data()
    ntype = NotificationType(data["notification_type"])
    sub_count = await count_subscribers(session, ntype)
    photo_file_id = data.get("photo_file_id")
    preview = format_notification_message(ntype, data["text"], is_html=True)

    is_scheduled = scheduled_dt is not None
    if is_scheduled:
        assert scheduled_dt is not None
        header = (
            f"📋 <b>Подтверждение отложенного уведомления</b>\n\n"
            f"👥 Подписчиков сейчас: <b>{sub_count}</b>\n"
            f"🕒 Запланировано на: <b>{format_scheduled_dt(scheduled_dt)} (МСК)</b>"
        )
    else:
        header = (
            f"📋 <b>Подтверждение отправки</b>\n\n"
            f"👥 Подписчиков: <b>{sub_count}</b>\n"
            f"⏰ Отправка: <b>сейчас</b>"
        )

    await state.update_data(
        scheduled_at=scheduled_dt.isoformat() if scheduled_dt else None,
    )
    await state.set_state(CreateNotificationStates.confirm)

    body_text = f"{header}\n\n<b>Предпросмотр:</b>\n{preview}"
    markup = admin_notify_confirm_kb(is_scheduled=is_scheduled)

    if photo_file_id:
        if edit:
            await safe_delete_message(target_msg)
        if len(preview) <= CAPTION_LIMIT:
            await send_photo_card(
                target_msg,
                photo_file_id,
                body_text if len(body_text) <= CAPTION_LIMIT else preview,
                reply_markup=markup if len(body_text) <= CAPTION_LIMIT else None,
            )
            if len(body_text) > CAPTION_LIMIT:
                await target_msg.answer(header, reply_markup=markup)
        else:
            await target_msg.answer_photo(photo=photo_file_id)
            await target_msg.answer(body_text, reply_markup=markup)
        return

    await safe_edit_or_send(
        target_msg,
        body_text,
        reply_markup=markup,
        edit=edit,
    )


@router.callback_query(AdminMenuCB.filter(F.action == "notifications"))
@router.callback_query(AdminNotifyCB.filter(F.action == "menu"))
async def admin_notifications_menu(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.clear()
    await safe_edit_or_send(
        callback.message,
        "📣 <b>Панель уведомлений</b>\n\nВыберите действие:",
        reply_markup=admin_notifications_menu_kb(),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "create"))
async def admin_notify_create_start(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.select_type)
    await safe_edit_or_send(
        callback.message,
        "📣 <b>Новое уведомление</b>\n\nВыберите тип уведомления:",
        reply_markup=admin_notify_type_kb(),
        edit=True,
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

    await state.update_data(notification_type=ntype.value, photo_file_id=None)
    await state.set_state(CreateNotificationStates.enter_text)
    await safe_edit_or_send(
        callback.message,
        _enter_text_prompt(ntype),
        reply_markup=admin_notify_nav_kb("create"),
        edit=True,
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
        await safe_edit_or_send(
            callback.message,
            "📣 <b>Новое уведомление</b>\n\nВыберите тип уведомления:",
            reply_markup=admin_notify_type_kb(),
            edit=True,
        )
        await callback.answer()
        return
    ntype = NotificationType(ntype_val)
    await state.update_data(photo_file_id=None)
    await state.set_state(CreateNotificationStates.enter_text)
    await safe_edit_or_send(
        callback.message,
        _enter_text_prompt(ntype),
        reply_markup=admin_notify_nav_kb("create"),
        edit=True,
    )
    await callback.answer()


@router.message(
    CreateNotificationStates.enter_text,
    or_f(F.photo, StateTextFilter()),
)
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

    if message.photo:
        photo_id = message.photo[-1].file_id
        plain_caption = (message.caption or "").strip()
        if not plain_caption:
            await state.update_data(photo_file_id=photo_id)
            await message.answer(
                "📷 Фото прикреплено! Теперь введите текст уведомления "
                "(поддерживается форматирование):",
                reply_markup=admin_notify_nav_kb("create"),
            )
            return

        if len(plain_caption) > MAX_PLAIN_NOTIFY_LEN:
            await message.answer(
                f"⚠️ Подпись слишком длинная ({len(plain_caption)}/{MAX_PLAIN_NOTIFY_LEN} символов). "
                "Сократите текст и отправьте снова:",
                reply_markup=admin_notify_nav_kb("create"),
            )
            return

        html_body = (message.html_text or "").strip()
        if len(html_body) > MAX_HTML_NOTIFY_LEN:
            await message.answer(
                "⚠️ Слишком много элементов форматирования. Сократите сообщение:",
                reply_markup=admin_notify_nav_kb("create"),
            )
            return

        await state.update_data(
            text=html_body,
            plain_len=len(plain_caption),
            photo_file_id=photo_id,
        )
        data = await state.get_data()
        await _show_send_mode_prompt(message, state, data, edit=False)
        return

    plain_text = (message.text or "").strip()
    if not plain_text:
        await message.answer(
            "✏️ Пожалуйста, отправьте текстовое сообщение или фото с подписью.",
            reply_markup=admin_notify_nav_kb("create"),
        )
        return

    if len(plain_text) > MAX_PLAIN_NOTIFY_LEN:
        await message.answer(
            f"⚠️ Текст слишком длинный ({len(plain_text)}/{MAX_PLAIN_NOTIFY_LEN} символов). "
            "Сократите сообщение и отправьте снова:",
            reply_markup=admin_notify_nav_kb("create"),
        )
        return

    html_body = (message.html_text or "").strip()
    if len(html_body) > MAX_HTML_NOTIFY_LEN:
        await message.answer(
            "⚠️ Слишком много элементов форматирования. Сократите сообщение:",
            reply_markup=admin_notify_nav_kb("create"),
        )
        return

    await state.update_data(text=html_body, plain_len=len(plain_text))
    data = await state.get_data()
    if data.get("photo_file_id"):
        await _show_send_mode_prompt(message, state, data, edit=False)
        return

    await state.set_state(CreateNotificationStates.upload_photo)
    await message.answer(
        "📷 Отправьте фотографию для уведомления (или нажмите «Пропустить»):",
        reply_markup=admin_notify_photo_kb(),
    )


@router.callback_query(AdminNotifyCB.filter(F.action == "back_photo"))
async def admin_notify_back_photo(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.upload_photo)
    await safe_edit_or_send(
        callback.message,
        "📷 Отправьте фотографию для уведомления (или нажмите «Пропустить»):",
        reply_markup=admin_notify_photo_kb(),
        edit=True,
    )
    await callback.answer()


@router.callback_query(
    CreateNotificationStates.upload_photo,
    AdminNotifyCB.filter(F.action == "skip_photo"),
)
async def admin_notify_skip_photo(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.update_data(photo_file_id=None)
    data = await state.get_data()
    await _show_send_mode_prompt(callback.message, state, data, edit=True)
    await callback.answer()


@router.message(
    CreateNotificationStates.upload_photo,
    or_f(F.photo, StateTextFilter()),
)
async def admin_notify_upload_photo(
    message: Message, state: FSMContext,
) -> None:
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Создание уведомления отменено.",
            reply_markup=admin_notify_nav_kb("menu"),
        )
        return

    if message.text == "⏭ Пропустить":
        await state.update_data(photo_file_id=None)
        data = await state.get_data()
        await _show_send_mode_prompt(message, state, data, edit=False)
        return

    if message.photo:
        await state.update_data(photo_file_id=message.photo[-1].file_id)
        data = await state.get_data()
        await _show_send_mode_prompt(message, state, data, edit=False)
        return

    await message.answer(
        "📷 Пожалуйста, отправьте фотографию или нажмите «Пропустить».",
        reply_markup=admin_notify_photo_kb(),
    )


@router.callback_query(AdminNotifyCB.filter(F.action == "back_mode"))
async def admin_notify_back_mode(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    data = await state.get_data()
    await _show_send_mode_prompt(callback.message, state, data, edit=True)
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "back_dt"))
async def admin_notify_back_dt(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(CreateNotificationStates.enter_scheduled_at)
    await safe_edit_or_send(
        callback.message,
        "🕒 Введите дату и время отправки (МСК) в формате:\n"
        "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
        "Например: <code>30.12.2026 12:00</code>",
        reply_markup=admin_notify_nav_kb("back_mode"),
        edit=True,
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
        await safe_edit_or_send(
            callback.message,
            "🕒 Введите дату и время отправки (МСК) в формате:\n"
            "<b>ДД.ММ.ГГГГ ЧЧ:ММ</b>\n\n"
            "Например: <code>30.12.2026 12:00</code>",
            reply_markup=admin_notify_nav_kb("back_mode"),
            edit=True,
        )
        await callback.answer()
        return

    await _show_confirm_preview(callback.message, state, session, None, edit=True)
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
            "Например: <code>30.12.2026 12:00</code>",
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

    await _show_confirm_preview(message, state, session, dt_msk, edit=False)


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
    photo_file_id = data.get("photo_file_id")
    sched_iso = data.get("scheduled_at")
    scheduled_dt = datetime.fromisoformat(sched_iso) if sched_iso else None

    notif = await create_notification(
        session=session,
        ntype=ntype,
        text=text,
        created_by=callback.from_user.id,
        scheduled_at=scheduled_dt,
        status=NotificationStatus.SCHEDULED,
        photo_file_id=photo_file_id,
        is_html=True,
    )
    await state.clear()

    if scheduled_dt is not None:
        await safe_edit_or_send(
            callback.message,
            f"🕒 Уведомление <b>#{notif.id}</b> запланировано на "
            f"<b>{format_scheduled_dt(scheduled_dt)} (МСК)</b>.",
            reply_markup=admin_notifications_menu_kb(),
            edit=True,
        )
    else:
        claimed = await claim_notification_for_sending(session, notif.id)
        await session.commit()
        if claimed is None:
            await callback.answer("Уведомление уже отправляется", show_alert=True)
            return
        notif_id, payload, claimed_photo, subscriber_ids = claimed
        sent_count = await complete_notification_dispatch(
            bot,
            session_factory,
            notif_id,
            payload,
            subscriber_ids,
            photo_file_id=claimed_photo,
        )
        await safe_edit_or_send(
            callback.message,
            f"✅ Уведомление <b>#{notif_id}</b> отправлено!\n"
            f"Доставлено получателям: <b>{sent_count}</b>.",
            reply_markup=admin_notifications_menu_kb(),
            edit=True,
        )

    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "cancel_fsm"))
async def admin_notify_cancel_fsm(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.clear()
    await safe_edit_or_send(
        callback.message,
        "📣 <b>Панель уведомлений</b>\n\nВыберите действие:",
        reply_markup=admin_notifications_menu_kb(),
        edit=True,
    )
    await callback.answer()


@router.callback_query(AdminNotifyCB.filter(F.action == "scheduled"))
async def admin_scheduled_list(
    callback: CallbackQuery, session: AsyncSession,
) -> None:
    notifications = await get_scheduled_notifications(session)
    if not notifications:
        await safe_edit_or_send(
            callback.message,
            "🕒 Отложенных уведомлений пока нет.",
            reply_markup=admin_notifications_menu_kb(),
            edit=True,
        )
        await callback.answer()
        return

    await safe_edit_or_send(
        callback.message,
        "🕒 <b>Отложенные уведомления</b>\n\nВыберите уведомление:",
        reply_markup=admin_scheduled_notifications_kb(list(notifications)),
        edit=True,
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
    preview = format_notification_message(
        notif.notification_type,
        notif.text,
        is_html=notif.is_html,
    )
    header = (
        f"🕒 <b>Отложенное уведомление #{notif.id}</b>\n\n"
        f"📅 Отправка: <b>{dt_str} (МСК)</b>\n"
        f"👥 Подписчиков: <b>{sub_count}</b>"
    )
    full_text = f"{header}\n\n{preview}"
    markup = admin_scheduled_detail_kb(notif.id)

    if notif.photo_file_id:
        await safe_delete_message(callback.message)
        if len(full_text) <= CAPTION_LIMIT:
            await send_photo_card(
                callback.message,
                notif.photo_file_id,
                full_text,
                reply_markup=markup,
            )
        else:
            await callback.message.answer_photo(photo=notif.photo_file_id)
            await callback.message.answer(full_text, reply_markup=markup)
    else:
        await safe_edit_or_send(
            callback.message,
            full_text,
            reply_markup=markup,
            edit=True,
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

    notif_id, payload, photo_file_id, subscriber_ids = claimed
    sent_count = await complete_notification_dispatch(
        bot,
        session_factory,
        notif_id,
        payload,
        subscriber_ids,
        photo_file_id=photo_file_id,
    )
    await safe_edit_or_send(
        callback.message,
        f"✅ Уведомление <b>#{notif_id}</b> отправлено!\n"
        f"Доставлено получателям: <b>{sent_count}</b>.",
        reply_markup=admin_notifications_menu_kb(),
        edit=True,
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
        await safe_edit_or_send(
            callback.message,
            "🕒 Отложенных уведомлений больше нет.",
            reply_markup=admin_notifications_menu_kb(),
            edit=True,
        )
        return
    await safe_edit_or_send(
        callback.message,
        "🕒 <b>Отложенные уведомления</b>\n\nВыберите уведомление:",
        reply_markup=admin_scheduled_notifications_kb(list(notifications)),
        edit=True,
    )


@router.message(
    StateFilter(
        CreateNotificationStates.enter_text,
        CreateNotificationStates.upload_photo,
    ),
    ~F.text,
    ~F.photo,
)
async def admin_notify_media_fallback(message: Message) -> None:
    await message.answer("✏️ Отправьте текстовое сообщение или фотографию.")


@router.message(
    CreateNotificationStates.enter_scheduled_at,
    ~F.text,
)
async def admin_notify_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
