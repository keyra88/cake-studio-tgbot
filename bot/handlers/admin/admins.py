"""Super-admin handlers for promoting and demoting bot admins."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import UserRole
from bot.filters.admin import SuperAdminFilter
from bot.filters.text import StateTextFilter
from bot.handlers.admin.common import is_super_admin
from bot.keyboards.admin import (
    AdminMenuCB,
    ManageAdminCB,
    admin_back_kb,
    manage_admins_kb,
)
from bot.services.user_service import get_admins, set_user_role
from bot.states.admin_states import ManageAdminStates
from bot.utils.formatting import h

router = Router()


@router.callback_query(
    AdminMenuCB.filter(F.action == "manage_admins"),
    SuperAdminFilter(),
)
async def admin_manage_list(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    admins = await get_admins(session)
    await callback.message.edit_text(
        "👥 <b>Управление админами</b>\n\n"
        "Нажмите на админа, чтобы удалить его роль.\n"
        "Нажмите «Добавить», чтобы назначить нового.",
        reply_markup=manage_admins_kb(list(admins)),
    )
    await callback.answer()


@router.callback_query(
    ManageAdminCB.filter(F.action == "add"),
    SuperAdminFilter(),
)
async def admin_manage_add_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    back_cb = AdminMenuCB(action="manage_admins").pack()
    await state.set_state(ManageAdminStates.enter_user_id)
    await callback.message.edit_text(
        "➕ Введите Telegram ID пользователя,\n"
        "которого хотите сделать администратором:\n\n"
        "💡 Пользователь должен сначала написать /start боту.",
        reply_markup=admin_back_kb(back_cb),
    )
    await callback.answer()


@router.message(ManageAdminStates.enter_user_id, StateTextFilter())
async def admin_manage_add_id(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    back_cb = AdminMenuCB(action="manage_admins").pack()
    if message.text == "❌ Отмена":
        await state.clear()
        await message.answer(
            "❌ Отменено.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    if not is_super_admin(message.from_user.id):
        await state.clear()
        await message.answer("⛔ Недостаточно прав.")
        return

    try:
        user_id = int(message.text.strip())
    except (ValueError, TypeError):
        await message.answer(
            "⚠️ Введите корректный числовой ID.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    user = await set_user_role(session, user_id, UserRole.ADMIN)
    if not user:
        await message.answer(
            "⚠️ Пользователь с таким ID не найден.\n"
            "Убедитесь, что он написал /start боту.",
            reply_markup=admin_back_kb(back_cb),
        )
        return

    await state.clear()
    name = user.full_name or str(user.id)
    await message.answer(
        f"✅ Пользователь {h(name)} (ID: {user.id}) "
        f"назначен администратором!",
        reply_markup=admin_back_kb(back_cb),
    )


@router.callback_query(
    ManageAdminCB.filter(F.action == "remove"),
    SuperAdminFilter(),
)
async def admin_manage_remove(
    callback: CallbackQuery,
    callback_data: ManageAdminCB,
    session: AsyncSession,
) -> None:
    user = await set_user_role(session, callback_data.id, UserRole.CUSTOMER)
    if not user:
        await callback.answer("Пользователь не найден", show_alert=True)
        return

    name = user.full_name or str(user.id)
    await callback.answer(f"{name} больше не админ ✅")

    admins = await get_admins(session)
    await callback.message.edit_text(
        "👥 <b>Управление админами</b>\n\n"
        "Нажмите на админа, чтобы удалить его роль.\n"
        "Нажмите «Добавить», чтобы назначить нового.",
        reply_markup=manage_admins_kb(list(admins)),
    )
