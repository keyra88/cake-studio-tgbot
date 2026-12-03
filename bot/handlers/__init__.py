"""Router aggregation — collects all sub-routers into one parent."""

from aiogram import Router

from bot.handlers.admin import router as admin_router
from bot.handlers.admin_notifications import router as admin_notifications_router
from bot.handlers.cart import router as cart_router
from bot.handlers.checkout import router as checkout_router
from bot.handlers.common import router as common_router
from bot.handlers.customer import router as customer_router
from bot.handlers.notifications import router as notifications_router
from bot.handlers.profile import router as profile_router


def get_all_routers() -> Router:
    """Return a single parent router that includes every sub-router.

    Admin routers are included first so that their filter has priority
    over the generic customer/common handlers.
    """
    router = Router()
    router.include_router(admin_router)
    router.include_router(admin_notifications_router)
    router.include_router(common_router)
    router.include_router(notifications_router)
    router.include_router(profile_router)
    router.include_router(cart_router)
    router.include_router(checkout_router)
    router.include_router(customer_router)
    return router
