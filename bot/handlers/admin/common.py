"""Shared admin entry handlers, role helper, and non-text input fallback."""

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.keyboards.admin import AdminMenuCB, admin_main_kb
from bot.services.reservation_service import release_user_reservations
from bot.states.admin_states import (
    AddCategoryStates,
    AddDessertStates,
    AddSlotStates,
    ApproveOrderStates,
    DiscountDessertStates,
    EditCategoryStates,
    EditSlotStates,
    ManageAdminStates,
    RevenuePeriodStates,
    ScheduleStockVisibilityStates,
    SearchOrderStates,
    StockUpdateStates,
)

router = Router()
fallback_router = Router()


def is_super_admin(user_id: int) -> bool:
    """Return True if user_id belongs to a configured super-admin."""
    return user_id in settings.SUPER_ADMIN_IDS


@router.message(F.text == "🔧 Админ-панель")
async def admin_panel(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    await state.clear()
    await release_user_reservations(session, message.from_user.id)
    await message.answer(
        "🔧 <b>Админ-панель</b>\n\nВыберите раздел:",
        reply_markup=admin_main_kb(
            is_super_admin=is_super_admin(message.from_user.id),
        ),
    )


@router.callback_query(AdminMenuCB.filter(F.action == "main"))
async def admin_panel_cb(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.message.edit_text(
        "🔧 <b>Админ-панель</b>\n\nВыберите раздел:",
        reply_markup=admin_main_kb(
            is_super_admin=is_super_admin(callback.from_user.id),
        ),
    )
    await callback.answer()


@fallback_router.message(
    StateFilter(
        EditCategoryStates.enter_name,
        DiscountDessertStates.enter_discount,
        AddCategoryStates.enter_name,
        AddDessertStates.enter_name,
        AddDessertStates.enter_description,
        AddDessertStates.enter_price,
        StockUpdateStates.enter_quantity,
        ScheduleStockVisibilityStates.enter_datetime,
        ApproveOrderStates.enter_pickup_date,
        SearchOrderStates.enter_order_id,
        ManageAdminStates.enter_user_id,
        AddSlotStates.enter_time,
        EditSlotStates.enter_time,
        RevenuePeriodStates.enter_period,
    ),
    ~F.text,
)
async def admin_non_text_fallback(message: Message) -> None:
    await message.answer("✏️ Пожалуйста, отправьте текстовое сообщение.")
