"""FSM states for admin catalog, stock management, order, and revenue flows."""

from aiogram.fsm.state import State, StatesGroup


class AddDessertStates(StatesGroup):
    select_category = State()
    enter_name = State()
    enter_description = State()
    enter_price = State()
    upload_photo = State()
    confirm = State()


class EditDessertStates(StatesGroup):
    enter_value = State()


class AddCategoryStates(StatesGroup):
    enter_name = State()


class EditCategoryStates(StatesGroup):
    enter_name = State()


class StockUpdateStates(StatesGroup):
    enter_quantity = State()


class ScheduleStockVisibilityStates(StatesGroup):
    enter_datetime = State()


class ApproveOrderStates(StatesGroup):
    enter_pickup_date = State()


class SearchOrderStates(StatesGroup):
    enter_order_id = State()


class ManageAdminStates(StatesGroup):
    enter_user_id = State()


class DiscountDessertStates(StatesGroup):
    enter_discount = State()


class CreateNotificationStates(StatesGroup):
    select_type = State()
    enter_text = State()
    upload_photo = State()
    select_send_mode = State()
    enter_scheduled_at = State()
    confirm = State()


class AddSlotStates(StatesGroup):
    enter_time = State()


class EditSlotStates(StatesGroup):
    enter_time = State()


class RevenuePeriodStates(StatesGroup):
    enter_period = State()
