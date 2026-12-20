from aiogram.fsm.state import State, StatesGroup


class UserFlow(StatesGroup):
    waiting_phone = State()
    waiting_premium_recipient = State()
    waiting_stars_quantity = State()
    waiting_stars_recipient = State()
    waiting_product_receipt = State()


class AdminFlow(StatesGroup):
    waiting_config = State()
    waiting_product_data = State()
    waiting_rejection_reason = State()