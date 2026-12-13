"""User lookup, registration, and role management."""

from typing import Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import User, UserRole
from bot.utils.cache import app_cache

_DB_ADMIN_IDS_CACHE_KEY = "db_admin_ids"


async def ensure_user(
    session: AsyncSession,
    user_id: int,
    full_name: str,
    username: Optional[str] = None,
) -> User:
    """Register a Telegram user and refresh their username and missing profile name."""
    user = await session.get(User, user_id)
    if user is None:
        user = User(
            id=user_id,
            full_name=full_name,
            username=username,
            role=UserRole.CUSTOMER,
        )
        session.add(user)
        await session.flush()
    else:
        changed = False
        if not user.full_name and full_name:
            user.full_name = full_name
            changed = True
        if username and user.username != username:
            user.username = username
            changed = True
        if changed:
            await session.flush()
    return user


async def get_user(session: AsyncSession, user_id: int) -> Optional[User]:
    """Return a User by Telegram ID."""
    return await session.get(User, user_id)


async def set_user_role(
    session: AsyncSession,
    user_id: int,
    role: UserRole,
) -> Optional[User]:
    """Set the role for a user and invalidate cached admin IDs."""
    user = await session.get(User, user_id)
    if user:
        user.role = role
        await session.flush()
        app_cache.invalidate(_DB_ADMIN_IDS_CACHE_KEY, session)
    return user


async def get_admins(session: AsyncSession) -> Sequence[User]:
    """Return all users with ADMIN role."""
    result = await session.execute(
        select(User).where(User.role == UserRole.ADMIN).order_by(User.id)
    )
    return result.scalars().all()


async def _get_db_admin_ids(session: AsyncSession) -> set[int]:
    hit, cached = app_cache.get(_DB_ADMIN_IDS_CACHE_KEY, session)
    if hit and isinstance(cached, set):
        return cached

    result = await session.execute(
        select(User.id).where(
            User.role.in_([UserRole.ADMIN, UserRole.SUPER_ADMIN]),
        )
    )
    ids = set(result.scalars().all())
    app_cache.set(_DB_ADMIN_IDS_CACHE_KEY, session, ids)
    return ids


async def is_user_admin(session: AsyncSession, user_id: int) -> bool:
    """Return True if the user is configured or stored in DB as admin/super-admin."""
    from bot.config import settings

    if user_id in settings.ADMIN_IDS or user_id in settings.SUPER_ADMIN_IDS:
        return True
    db_ids = await _get_db_admin_ids(session)
    return user_id in db_ids


async def get_all_admin_ids(session: AsyncSession) -> list[int]:
    """Return unique Telegram IDs of all admins and super-admins."""
    from bot.config import settings

    db_ids = await _get_db_admin_ids(session)
    ids = set(settings.ADMIN_IDS) | set(settings.SUPER_ADMIN_IDS) | db_ids
    return list(ids)
