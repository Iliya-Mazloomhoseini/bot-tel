import logging

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from app import services
from app.config import settings
from app.keyboards import phone_request_kb

logger = logging.getLogger(__name__)

GATE_TEXT = (
    "📱 <b>اول شماره‌ات را تأیید کن</b>\n"
    "〰️〰️〰️〰️〰️〰️\n\n"
    "برای ادامه، باید شماره‌ی موبایلت را ثبت کنی.\n"
    "فقط روی دکمه‌ی «ارسال شماره‌ی من» بزن 👇"
)


class PhoneGateMiddleware(BaseMiddleware):
    """Blocks everything except /start and sharing the contact,
    until the user has a verified phone number saved."""

    def __init__(self):
        self._verified: set[int] = set()

    async def __call__(self, handler, event, data):
        user = event.from_user

        if user is None or user.id == settings.admin_id:
            return await handler(event, data)

        if isinstance(event, Message):
            # Only private chats are gated.
            if event.chat.type != "private":
                return await handler(event, data)

            # The contact itself and /start must always pass.
            if event.contact:
                return await handler(event, data)

            if event.text:
                command = event.text.split()[0].split("@")[0].lower()
                if command == "/start":
                    return await handler(event, data)

        if user.id in self._verified:
            return await handler(event, data)

        db_user = await services.get_user(user.id)

        if db_user is not None and db_user.phone:
            self._verified.add(user.id)
            return await handler(event, data)

        # Not verified: block and ask for the phone.
        try:
            if isinstance(event, CallbackQuery):
                await event.answer(
                    "اول شماره‌ات را تأیید کن.",
                    show_alert=True,
                )
                target = event.message
            else:
                target = event

            await target.answer(
                GATE_TEXT,
                parse_mode="HTML",
                reply_markup=phone_request_kb(),
            )
        except Exception:
            logger.exception("Phone gate could not reply to %s", user.id)

        return None