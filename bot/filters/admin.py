"""Filters that restrict access to admin-only and super-admin handlers."""

from typing import Optional, Union

from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.services.user_service import is_user_admin


class AdminFilter(BaseFilter):
    """Pass if the user is an admin *or* a super-admin."""

    async def __call__(
        self,
        event: Union[Message, CallbackQuery],
        session: Optional[AsyncSession] = None,
    ) -> bool:
        uid = event.from_user.id
        if uid in settings.ADMIN_IDS or uid in settings.SUPER_ADMIN_IDS:
            return True
        if session is not None:
            return await is_user_admin(session, uid)
        return False


class SuperAdminFilter(BaseFilter):
    """Pass only if the user is a super-admin."""

    async def __call__(self, event: Union[Message, CallbackQuery]) -> bool:
        return event.from_user.id in settings.SUPER_ADMIN_IDS
