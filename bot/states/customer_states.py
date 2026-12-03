"""FSM states for the customer booking / checkout flow."""

from aiogram.fsm.state import State, StatesGroup


class BookingStates(StatesGroup):
    enter_quantity = State()
    select_pickup_time = State()
    enter_name = State()
    enter_phone = State()
    enter_comment = State()
    confirm = State()


class EditCartQuantityStates(StatesGroup):
    enter_quantity = State()
