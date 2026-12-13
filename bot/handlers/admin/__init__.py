"""Admin router aggregation protected at the top level by AdminFilter."""

from aiogram import Router

from bot.filters.admin import AdminFilter
from bot.handlers.admin.admins import router as admins_router
from bot.handlers.admin.catalog import router as catalog_router
from bot.handlers.admin.common import fallback_router, router as common_router
from bot.handlers.admin.orders import router as orders_router
from bot.handlers.admin.revenue import router as revenue_router
from bot.handlers.admin.slots import router as slots_router
from bot.handlers.admin.stock import router as stock_router

router = Router()
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())

router.include_router(common_router)
router.include_router(catalog_router)
router.include_router(stock_router)
router.include_router(orders_router)
router.include_router(revenue_router)
router.include_router(admins_router)
router.include_router(slots_router)
router.include_router(fallback_router)
