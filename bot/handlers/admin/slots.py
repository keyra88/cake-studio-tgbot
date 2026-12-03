"""Admin handlers for managing fixed pickup time slots."""

from datetime import timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.admin import (
    AdminMenuCB,
    AdminSlotCB,
    admin_back_kb,
    admin_pickup_slots_kb,
    admin_slot_actions_kb,
    admin_slot_added_kb,
    admin_slot_day_kb,
    admin_slot_delete_confirm_kb,
)
from bot.services.slot_service import (
    compute_slot_pickup_at,
    create_pickup_slot,
    delete_pickup_slot,
    get_all_pickup_slots,
    get_pickup_slot,
    parse_time_slot_input,
    toggle_pickup_slot,
    update_pickup_slot_day,
    update_pickup_slot_time,
)
from bot.states.admin_states import AddSlotStates, EditSlotStates
from bot.utils.time import to_studio_tz

router = Router()


def _format_slot_card_text(slot) -> str:
    status = "✅ Активен" if slot.is_active else "❌ Скрыт"
    pickup_msk = to_studio_tz(compute_slot_pickup_at(slot))
    deadline_msk = pickup_msk - timedelta(hours=2)
    time_range = (
        f"{slot.start_time} – {slot.end_time}"
        if slot.end_time
        else slot.start_time
    )
    return (
        f"🕐 <b>{slot.display_label}</b>\n\n"
        f"📅 День: {slot.day_label}\n"
        f"⏰ Время: {time_range}\n"
        f"Статус: {status}\n"
        f"🚫 Отмена недоступна после: "
        f"<code>{deadline_msk.strftime('%d.%m.%Y %H:%M')}</code> (МСК)"
    )


async def _parse_slot_time_or_reply(
    message: Message,
    back_cb: str,
    interval_example: str,
    exact_example: str,
) -> tuple[str, str | None] | None:
    try:
        return parse_time_slot_input(message.text or "")
    except ValueError:
        await message.answer(
            "⚠️ Неверный формат времени.\n"
            f"Введите интервал (например: <code>{interval_example}</code>) "
            f"или точное время (например: <code>{exact_example}</code>).",
            reply_markup=admin_back_kb(back_cb),
        )
        return None


@router.callback_query(AdminMenuCB.filter(F.action == "pickup_slots"))
async def admin_pickup_slots(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    slots = await get_all_pickup_slots(session)
    await callback.message.edit_text(
        "🕐 <b>Фиксированное время доставки / самовывоза</b>\n\n"
        "Выберите слот для редактирования или добавьте новый:",
        reply_markup=admin_pickup_slots_kb(slots),
    )
    await callback.answer()


@router.callback_query(AdminSlotCB.filter(F.action == "view"))
async def admin_slot_view(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    slot = await get_pickup_slot(session, callback_data.id)
    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    await callback.message.edit_text(
        _format_slot_card_text(slot),
        reply_markup=admin_slot_actions_kb(slot.id, slot.is_active),
    )
    await callback.answer()


@router.callback_query(AdminSlotCB.filter(F.action == "toggle"))
async def admin_slot_toggle(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    session: AsyncSession,
) -> None:
    slot = await toggle_pickup_slot(session, callback_data.id)
    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    await callback.message.edit_text(
        _format_slot_card_text(slot),
        reply_markup=admin_slot_actions_kb(slot.id, slot.is_active),
    )
    await callback.answer("Слот активирован ✅" if slot.is_active else "Слот скрыт 🔴")


@router.callback_query(AdminSlotCB.filter(F.action == "add"))
async def admin_slot_add_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "➕ <b>Новый слот времени</b>\n\nВыберите день:",
        reply_markup=admin_slot_day_kb(
            slot_id=0, back_cb=AdminMenuCB(action="pickup_slots").pack(),
        ),
    )
    await callback.answer()


@router.callback_query(AdminSlotCB.filter(F.action == "edit_day"))
async def admin_slot_edit_day(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "📅 Выберите новый день для слота:",
        reply_markup=admin_slot_day_kb(
            slot_id=callback_data.id,
            back_cb=AdminSlotCB(action="view", id=callback_data.id).pack(),
        ),
    )
    await callback.answer()


@router.callback_query(AdminSlotCB.filter(F.action == "set_day"))
async def admin_slot_set_day(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if callback_data.id == 0:
        await state.set_state(AddSlotStates.enter_time)
        await state.update_data(day_offset=callback_data.day_offset)
        day_names = {0: "Сегодня", 1: "Завтра", 2: "Послезавтра"}
        day_label = day_names.get(
            callback_data.day_offset, f"+{callback_data.day_offset} дн.",
        )
        await callback.message.edit_text(
            f"📅 День: <b>{day_label}</b>\n\n"
            f"🕐 Введите интервал или точное время (по МСК):\n"
            f"Например: <code>09:00 - 13:00</code> или <code>15:30</code>",
            reply_markup=admin_back_kb(AdminSlotCB(action="add").pack()),
        )
        await callback.answer()
        return

    slot = await update_pickup_slot_day(
        session, callback_data.id, callback_data.day_offset,
    )
    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    await callback.message.edit_text(
        _format_slot_card_text(slot),
        reply_markup=admin_slot_actions_kb(slot.id, slot.is_active),
    )
    await callback.answer("День обновлён ✅")


@router.message(AddSlotStates.enter_time, StateTextFilter())
async def admin_slot_add_time(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    back_cb = AdminSlotCB(action="add").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=admin_back_kb(AdminMenuCB(action="pickup_slots").pack()),
        )
        return

    parsed = await _parse_slot_time_or_reply(
        message, back_cb, "09:00 - 13:00", "15:30",
    )
    if parsed is None:
        return
    start_time, end_time = parsed

    data = await state.get_data()
    slot = await create_pickup_slot(
        session, data["day_offset"], start_time, end_time,
    )
    await state.clear()
    await message.answer(
        f"✅ Слот добавлен: <b>{slot.display_label}</b>",
        reply_markup=admin_slot_added_kb(),
    )


@router.callback_query(AdminSlotCB.filter(F.action == "edit_time"))
async def admin_slot_edit_time(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    slot = await get_pickup_slot(session, callback_data.id)
    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    back_cb = AdminSlotCB(action="view", id=slot.id).pack()
    await state.set_state(EditSlotStates.enter_time)
    await state.update_data(slot_id=slot.id, back_cb=back_cb)
    await callback.message.edit_text(
        f"🕐 <b>{slot.display_label}</b>\n\n"
        f"Введите новый интервал или точное время (по МСК):\n"
        f"Например: <code>10:00 - 14:00</code> или <code>16:00</code>",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(EditSlotStates.enter_time, StateTextFilter())
async def admin_slot_save_time(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    data = await state.get_data()
    slot_id = data["slot_id"]
    back_cb = data.get("back_cb") or AdminSlotCB(action="view", id=slot_id).pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer("❌ Отменено.", reply_markup=admin_back_kb(back_cb))
        return

    parsed = await _parse_slot_time_or_reply(
        message, back_cb, "10:00 - 14:00", "16:00",
    )
    if parsed is None:
        return
    start_time, end_time = parsed

    slot = await update_pickup_slot_time(session, slot_id, start_time, end_time)
    await state.clear()
    if not slot:
        await message.answer(
            "Слот не найден.",
            reply_markup=admin_back_kb(AdminMenuCB(action="pickup_slots").pack()),
        )
        return

    await message.answer(
        f"✅ Время обновлено: <b>{slot.display_label}</b>",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(AdminSlotCB.filter(F.action == "confirm_delete"))
async def admin_slot_confirm_delete(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    session: AsyncSession,
) -> None:
    slot = await get_pickup_slot(session, callback_data.id)
    if not slot:
        await callback.answer("Слот не найден", show_alert=True)
        return

    await callback.message.edit_text(
        f"🗑 Удалить слот <b>«{slot.display_label}»</b>?",
        reply_markup=admin_slot_delete_confirm_kb(slot.id),
    )
    await callback.answer()


@router.callback_query(AdminSlotCB.filter(F.action == "delete"))
async def admin_slot_delete(
    callback: CallbackQuery,
    callback_data: AdminSlotCB,
    session: AsyncSession,
) -> None:
    deleted = await delete_pickup_slot(session, callback_data.id)
    if not deleted:
        await callback.answer("Слот уже удалён", show_alert=True)
        return

    slots = await get_all_pickup_slots(session)
    await callback.message.edit_text(
        "🕐 <b>Фиксированное время доставки / самовывоза</b>\n\n"
        "Выберите слот для редактирования или добавьте новый:",
        reply_markup=admin_pickup_slots_kb(slots),
    )
    await callback.answer("Слот удалён ✅")
