"""User profile management."""

from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import User


async def get_profile(
    session: AsyncSession, user_id: int,
) -> Optional[User]:
    """Return the User record for the given Telegram ID."""
    return await session.get(User, user_id)


async def update_profile_name(
    session: AsyncSession, user_id: int, name: str,
) -> Optional[User]:
    """Update the user's display name."""
    user = await session.get(User, user_id)
    if user:
        user.full_name = name
        await session.flush()
    return user


async def update_profile_phone(
    session: AsyncSession, user_id: int, phone: str,
) -> Optional[User]:
    """Update the user's phone number."""
    user = await session.get(User, user_id)
    if user:
        user.phone_number = phone
        await session.flush()
    return user
