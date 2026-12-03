"""FSM states for user profile editing."""

from aiogram.fsm.state import State, StatesGroup


class EditProfileStates(StatesGroup):
    enter_name = State()
    enter_phone = State()
