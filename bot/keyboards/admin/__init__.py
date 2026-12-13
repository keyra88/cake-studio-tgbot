"""Re-export admin keyboards and CallbackData classes."""

from bot.keyboards.admin.admins import manage_admins_kb
from bot.keyboards.admin.callbacks import (
    AdminCatCB,
    AdminDessertCB,
    AdminMenuCB,
    AdminOrderCB,
    AdminRevenueCB,
    AdminSlotCB,
    AdminStockCB,
    ManageAdminCB,
    admin_back_kb,
    admin_main_kb,
)
from bot.keyboards.admin.catalog import (
    admin_add_dessert_categories_kb,
    admin_add_dessert_done_kb,
    admin_add_dessert_step_kb,
    admin_categories_kb,
    admin_category_actions_kb,
    admin_category_delete_confirm_kb,
    admin_dessert_actions_kb,
    admin_dessert_delete_confirm_kb,
    admin_desserts_kb,
    admin_discount_actions_kb,
)
from bot.keyboards.admin.orders import (
    admin_order_actions_kb,
    admin_orders_filter_kb,
    admin_orders_kb,
)
from bot.keyboards.admin.revenue import (
    admin_revenue_menu_kb,
    admin_revenue_result_kb,
)
from bot.keyboards.admin.slots import (
    admin_pickup_slots_kb,
    admin_slot_actions_kb,
    admin_slot_added_kb,
    admin_slot_day_kb,
    admin_slot_delete_confirm_kb,
)
from bot.keyboards.admin.stock import (
    admin_stock_categories_kb,
    admin_stock_kb,
    admin_stock_reorder_kb,
)
from bot.keyboards.pagination import ITEMS_PER_PAGE

__all__ = [
    "ITEMS_PER_PAGE",
    "AdminCatCB",
    "AdminDessertCB",
    "AdminMenuCB",
    "AdminOrderCB",
    "AdminRevenueCB",
    "AdminSlotCB",
    "AdminStockCB",
    "ManageAdminCB",
    "admin_add_dessert_categories_kb",
    "admin_add_dessert_done_kb",
    "admin_add_dessert_step_kb",
    "admin_back_kb",
    "admin_categories_kb",
    "admin_category_actions_kb",
    "admin_category_delete_confirm_kb",
    "admin_dessert_actions_kb",
    "admin_dessert_delete_confirm_kb",
    "admin_desserts_kb",
    "admin_discount_actions_kb",
    "admin_main_kb",
    "admin_order_actions_kb",
    "admin_orders_filter_kb",
    "admin_orders_kb",
    "admin_pickup_slots_kb",
    "admin_revenue_menu_kb",
    "admin_revenue_result_kb",
    "admin_slot_actions_kb",
    "admin_slot_added_kb",
    "admin_slot_day_kb",
    "admin_slot_delete_confirm_kb",
    "admin_stock_categories_kb",
    "admin_stock_kb",
    "admin_stock_reorder_kb",
    "manage_admins_kb",
]
