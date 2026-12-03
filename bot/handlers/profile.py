"""Profile handlers: view and edit user profile (name, phone)."""

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.text import StateTextFilter
from bot.keyboards.common_kb import contact_kb, main_menu_kb
from bot.keyboards.profile_kb import ProfileCB, profile_edit_nav_kb, profile_kb
from bot.services.profile_service import (
    get_profile,
    update_profile_name,
    update_profile_phone,
)
from bot.services.reservation_service import release_user_reservations
from bot.services.user_service import is_user_admin
from bot.states.profile_states import EditProfileStates
from bot.utils.formatting import h
from bot.utils.telegram import safe_delete_message
from bot.utils.validation import validate_name, validate_phone

router = Router()


def _format_profile_text(user) -> str:
    username_text = f"@{user.username}" if user.username else "—"
    phone_text = user.phone_number if user.phone_number else "не указан"
    return (
        f"👤 <b>Ваш профиль</b>\n\n"
        f"👤 Имя: <b>{h(user.full_name)}</b>\n"
        f"📱 Телефон: <b>{h(phone_text)}</b>\n"
        f"💬 Telegram: {h(username_text)}\n"
    )


@router.message(F.text == "👤 Профиль")
async def show_profile(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    user = await get_profile(session, message.from_user.id)
    if not user:
        await message.answer("Профиль не найден. Нажмите /start для начала.")
        return

    await message.answer(
        _format_profile_text(user),
        reply_markup=profile_kb(),
    )


@router.callback_query(ProfileCB.filter(F.action == "view"))
async def profile_view_cb(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    user = await get_profile(session, callback.from_user.id)
    if not user:
        await callback.answer("Профиль не найден", show_alert=True)
        return
    await callback.message.edit_text(
        _format_profile_text(user),
        reply_markup=profile_kb(),
    )
    await callback.answer()


@router.callback_query(ProfileCB.filter(F.action == "edit_name"))
async def edit_name_start(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(EditProfileStates.enter_name)
    await callback.message.edit_text(
        "✏️ Введите новое имя:",
        reply_markup=profile_edit_nav_kb(),
    )
    await callback.answer()


@router.message(EditProfileStates.enter_name, StateTextFilter())
async def edit_name_save(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=profile_edit_nav_kb(),
        )
        return

    name = validate_name(message.text)
    if not name:
        await message.answer(
            "⚠️ Введите корректное имя (от 2 до 100 символов):",
            reply_markup=profile_edit_nav_kb(),
        )
        return

    await update_profile_name(session, message.from_user.id, name)
    await state.clear()
    await message.answer(
        f"✅ Имя обновлено: <b>{h(name)}</b>",
        reply_markup=profile_edit_nav_kb(),
    )


@router.callback_query(ProfileCB.filter(F.action == "edit_phone"))
async def edit_phone_start(
    callback: CallbackQuery, state: FSMContext,
) -> None:
    await state.set_state(EditProfileStates.enter_phone)
    await safe_delete_message(callback.message)
    await callback.message.answer(
        "📱 Поделитесь номером телефона или введите его вручную:",
        reply_markup=contact_kb(),
    )
    await callback.answer()


@router.message(EditProfileStates.enter_phone, F.contact)
async def edit_phone_contact(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    phone = message.contact.phone_number
    await update_profile_phone(session, message.from_user.id, phone)
    await state.clear()
    is_admin = await is_user_admin(session, message.from_user.id)
    await message.answer(
        f"✅ Телефон обновлён: <b>{h(phone)}</b>",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )


@router.message(EditProfileStates.enter_phone, StateTextFilter())
async def edit_phone_text(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    is_admin = await is_user_admin(session, message.from_user.id)
    if message.text in ("❌ Отмена", "🔘 В меню"):
        await state.clear()
        await message.answer(
            "🔘 <b>Главное меню</b>\n\nВыберите действие 👇",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        return

    if message.text == "🔙 Назад":
        await state.clear()
        user = await get_profile(session, message.from_user.id)
        await message.answer(
            "Профиль:",
            reply_markup=main_menu_kb(is_admin=is_admin),
        )
        if user:
            await message.answer(
                _format_profile_text(user),
                reply_markup=profile_kb(),
            )
        return

    phone = validate_phone(message.text)
    if not phone:
        await message.answer(
            "⚠️ Введите корректный номер телефона "
            "(например: <code>+7 999 123-45-67</code>) "
            "или нажмите «Отправить контакт»:",
            reply_markup=contact_kb(),
        )
        return

    await update_profile_phone(session, message.from_user.id, phone)
    await state.clear()
    await message.answer(
        f"✅ Телефон обновлён: <b>{h(phone)}</b>",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )


@router.message(
    StateFilter(EditProfileStates.enter_name, EditProfileStates.enter_phone),
    ~F.text,
    ~F.contact,
)
async def profile_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
