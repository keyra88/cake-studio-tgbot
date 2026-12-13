import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.base import DefaultKeyBuilder
from aiogram.fsm.storage.redis import RedisStorage
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

TOKEN = "123456:test-token"
CUSTOMER = 101
OTHER_CUSTOMER = 102
ADMIN = 201
SUPER_ADMIN = 202
ROOT = Path(__file__).resolve().parents[1]

# Resolve the application settings once, independently of local bot credentials.
with patch.dict(os.environ, {
    "ENV": "development",
    "BOT_TOKEN": TOKEN,
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_USER": "unused",
    "DB_PASS": "unused",
    "DB_NAME": "unused",
    "REDIS_URL": "redis://localhost:6379/0",
    "ADMIN_IDS": f"[{ADMIN}]",
    "SUPER_ADMIN_IDS": f"[{SUPER_ADMIN}]",
    "TIMEZONE": "Europe/Moscow",
    "CANCEL_WINDOW_HOURS": "2",
    "RESERVATION_TTL_MINUTES": "5",
}):
    from bot.config import Settings

from bot.database.models import Base
from bot.handlers import get_all_routers
from bot.middlewares.db import DbSessionMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware, UserLockMiddleware
from bot.services import cart_service
from bot.utils.cache import app_cache
from tests.telegram import TelegramClient, TelegramSession


def pytest_addoption(parser):
    parser.addoption(
        "--require-integration",
        action="store_true",
        help="Fail if a required integration service URL is missing.",
    )


def service_url(request, name):
    url = os.environ.get(name)
    if url:
        return url
    message = f"Set {name} to run this integration test"
    if request.config.getoption("--require-integration"):
        pytest.fail(message)
    pytest.skip(message)


def alembic_config():
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.set_main_option("prepend_sys_path", str(ROOT))
    config.set_main_option("path_separator", "os")
    return config


@pytest_asyncio.fixture(scope="session")
async def database_factory(request):
    """Provision independently named databases on the explicitly supplied test server."""
    url = make_url(service_url(request, "TEST_POSTGRES_URL"))
    if url.drivername != "postgresql+asyncpg":
        pytest.fail("TEST_POSTGRES_URL must use postgresql+asyncpg")
    admin_engine = create_async_engine(url, isolation_level="AUTOCOMMIT")

    @asynccontextmanager
    async def create_database(revision="head"):
        name = f"cake_test_{uuid4().hex}"
        database_url = url.set(database=name)
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
        engine = create_async_engine(database_url)

        async def upgrade(target):
            with patch.object(Settings, "database_url", property(
                lambda _: database_url.render_as_string(hide_password=False)
            )):
                await asyncio.to_thread(command.upgrade, alembic_config(), target)

        try:
            await upgrade(revision)
            yield engine, upgrade
        finally:
            await engine.dispose()
            async with admin_engine.connect() as conn:
                await conn.execute(text(f'DROP DATABASE "{name}"'))

    try:
        yield create_database
    finally:
        await admin_engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def test_database(database_factory):
    async with database_factory() as (engine, _):
        yield engine


@pytest_asyncio.fixture
async def db(test_database):
    # Every test starts with empty application tables, including the seeded slots.
    tables = ", ".join(f'"{name}"' for name in Base.metadata.tables)
    async with test_database.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    # The cache is shared across sessions of the same PostgreSQL engine.
    app_cache.invalidate("db_admin_ids")
    app_cache.invalidate("store_settings")
    return async_sessionmaker(test_database, expire_on_commit=False)


@pytest_asyncio.fixture(scope="session")
async def redis_backend(request):
    url = service_url(request, "TEST_REDIS_URL")
    client = Redis.from_url(url, decode_responses=True)
    prefix = f"cake_test_{uuid4().hex}"
    try:
        await client.ping()
        yield client, prefix
    finally:
        await client.aclose()


@pytest_asyncio.fixture
async def redis_client(redis_backend, monkeypatch):
    client, prefix = redis_backend
    monkeypatch.setattr(cart_service, "CART_KEY_PREFIX", f"{prefix}:cart:")
    yield client
    keys = [key async for key in client.scan_iter(match=f"{prefix}:*")]
    if keys:
        await client.delete(*keys)


@pytest_asyncio.fixture(scope="session")
async def dispatcher(test_database, redis_backend):
    client, prefix = redis_backend
    storage = RedisStorage(
        client, key_builder=DefaultKeyBuilder(prefix=f"{prefix}:fsm"),
        state_ttl=3600, data_ttl=3600,
    )
    factory = async_sessionmaker(test_database, expire_on_commit=False)
    dp = Dispatcher(storage=storage, session_factory=factory, redis=client)
    # Exercise middleware ordering while allowing scripted taps without wall-clock sleeps.
    dp.update.outer_middleware(ThrottlingMiddleware(0, 0))
    dp.update.outer_middleware(UserLockMiddleware())
    dp.update.outer_middleware(DbSessionMiddleware(factory))
    dp.include_router(get_all_routers())
    return dp


@pytest_asyncio.fixture
async def telegram_bot():
    session = TelegramSession()
    async with Bot(TOKEN, session=session, default=DefaultBotProperties(parse_mode="HTML")) as bot:
        yield bot


@pytest.fixture
def telegram(db, redis_client, dispatcher, telegram_bot):
    return TelegramClient(dispatcher, telegram_bot)
