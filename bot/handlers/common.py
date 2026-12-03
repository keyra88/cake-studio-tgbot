"""Common handlers: /start, /help, studio info."""

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message
from sqlalchemy.ext.asyncio import AsyncSession
from aiogram.enums import ParseMode

from bot.keyboards.common_kb import main_menu_kb
from bot.services.reservation_service import release_user_reservations
from bot.services.user_service import ensure_user, is_user_admin
from bot.texts import about_text, help_text
from bot.utils.formatting import h
from bot.utils.telegram import safe_delete_message

router = Router()


@router.callback_query(F.data == "go_main_menu")
async def go_main_menu_cb(
    callback: CallbackQuery, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, callback.from_user.id)
    is_admin = await is_user_admin(session, callback.from_user.id)
    await safe_delete_message(callback.message)
    await callback.message.answer(
        "🔘 <b>Главное меню</b>\n\nВыберите действие 👇",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )
    await callback.answer()


@router.message(CommandStart())
async def cmd_start(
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
    is_admin = await is_user_admin(session, message.from_user.id)
    await message.answer(
        f"🎂 Добро пожаловать в кондитерскую <b>«Лети»</b>!\n\n"
        f"Мы рады видеть вас, {h(message.from_user.first_name)}! 🌸\n\n"
        f"Выберите действие в меню ниже 👇",
        reply_markup=main_menu_kb(is_admin=is_admin),
    )


@router.message(Command("help"))
@router.message(F.text == "❓ Помощь")
async def cmd_help(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await message.answer(help_text())


@router.message(F.text == "ℹ️ О нас")
async def cmd_about(
    message: Message, state: FSMContext, session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await message.answer(
        about_text(),
        parse_mode=ParseMode.HTML,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )