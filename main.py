"""Bot entrypoint — waits for Postgres, applies migrations, starts polling."""

import asyncio
import logging
from urllib.parse import urlparse

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from bot.config import settings
from bot.database.session import async_session_factory
from bot.handlers import get_all_routers
from bot.middlewares.db import DbSessionMiddleware
from bot.middlewares.throttling import (
    ThrottlingMiddleware,
    UserLockMiddleware,
)
from bot.services.catalog_service import stock_visibility_scheduler_loop
from bot.services.notification_service import notification_scheduler_loop
from bot.services.reservation_service import reservation_cleanup_loop

logger = logging.getLogger(__name__)

MAX_DB_RETRIES = 30
DB_RETRY_DELAY = 2.0


async def wait_for_database() -> None:
    """Block until PostgreSQL accepts connections (up to 60 s)."""
    engine = create_async_engine(settings.database_url)
    for attempt in range(1, MAX_DB_RETRIES + 1):
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            logger.info("✅ Database is reachable")
            return
        except Exception as exc:
            logger.warning(
                "⏳ Database not ready (attempt %d/%d): %s",
                attempt, MAX_DB_RETRIES, exc,
            )
            if attempt == MAX_DB_RETRIES:
                raise RuntimeError(
                    "Could not connect to the database after "
                    f"{MAX_DB_RETRIES} attempts"
                ) from exc
            await asyncio.sleep(DB_RETRY_DELAY)
        finally:
            await engine.dispose()


def apply_migrations() -> None:
    """Run ``alembic upgrade head`` so that all tables exist.

    This is idempotent: already-applied revisions are skipped.
    The function is synchronous because Alembic's ``env.py`` calls
    ``asyncio.run()`` internally — it must be invoked from a thread
    that does **not** already have a running event loop.
    """
    from alembic import command
    from alembic.config import Config

    logger.info("🔄 Applying database migrations …")
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    logger.info("✅ Migrations applied (schema is up-to-date)")


def _attach_background_monitor(task: asyncio.Task, name: str) -> None:
    """Log loudly if a background loop terminates unexpectedly."""

    def _on_done(finished: asyncio.Task) -> None:
        if finished.cancelled():
            return
        exc = finished.exception()
        if exc is not None:
            logger.critical(
                "Background task '%s' crashed unexpectedly",
                name,
                exc_info=exc,
            )
        else:
            logger.critical("Background task '%s' exited unexpectedly", name)

    task.add_done_callback(_on_done)


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    await wait_for_database()

    await asyncio.to_thread(apply_migrations)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )

    redis = Redis.from_url(settings.REDIS_URL.get_secret_value(), decode_responses=True)
    await redis.ping()
    parsed_redis = urlparse(settings.REDIS_URL.get_secret_value())
    redis_host = parsed_redis.hostname or "localhost"
    redis_port = parsed_redis.port or 6379
    redis_db = parsed_redis.path or "/0"
    logger.info("✅ Redis connected at %s:%s%s", redis_host, redis_port, redis_db)

    bot = Bot(
        token=settings.BOT_TOKEN.get_secret_value(),
        default=DefaultBotProperties(parse_mode="HTML"),
    )
    storage = RedisStorage(
        redis=redis,
        state_ttl=3600,
        data_ttl=3600,
    )
    dp = Dispatcher(storage=storage)

    dp.update.outer_middleware(ThrottlingMiddleware())
    dp.update.outer_middleware(UserLockMiddleware())
    dp.update.outer_middleware(
        DbSessionMiddleware(session_factory=async_session_factory),
    )
    dp["redis"] = redis
    dp["session_factory"] = async_session_factory
    dp.include_router(get_all_routers())

    scheduler_task = asyncio.create_task(
        notification_scheduler_loop(bot, async_session_factory),
        name="notification_scheduler_loop",
    )
    _attach_background_monitor(scheduler_task, "notification_scheduler_loop")
    reservation_task = asyncio.create_task(
        reservation_cleanup_loop(async_session_factory, bot=bot),
        name="reservation_cleanup_loop",
    )
    _attach_background_monitor(reservation_task, "reservation_cleanup_loop")
    visibility_task = asyncio.create_task(
        stock_visibility_scheduler_loop(async_session_factory),
        name="stock_visibility_scheduler_loop",
    )
    _attach_background_monitor(visibility_task, "stock_visibility_scheduler_loop")
    logger.info("🤖 Bot starting …")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        reservation_task.cancel()
        visibility_task.cancel()
        for task in (scheduler_task, reservation_task, visibility_task):
            try:
                await task
            except asyncio.CancelledError:
                pass
        await dp.storage.close()
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
