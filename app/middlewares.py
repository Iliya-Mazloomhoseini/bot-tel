import logging
import time
from collections import deque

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


class ThrottleMiddleware(BaseMiddleware):
    """Anti-flood: too many taps or messages in a few seconds and the
    user is ignored for a short time. The admin is never limited."""

    def __init__(self, limit: int = 8, window: float = 5.0, mute: float = 20.0):
        self._limit = limit
        self._window = window
        self._mute = mute
        self._hits: dict[int, deque] = {}
        self._muted: dict[int, float] = {}

    def _cleanup(self, now: float):
        if len(self._hits) < 5000:
            return

        for user_id in list(self._hits):
            hits = self._hits[user_id]

            if not hits or now - hits[-1] > self._window:
                self._hits.pop(user_id, None)

        for user_id in list(self._muted):
            if self._muted[user_id] < now:
                self._muted.pop(user_id, None)

    async def __call__(self, handler, event, data):
        user = event.from_user

        if user is None or user.id == settings.admin_id:
            return await handler(event, data)

        now = time.monotonic()
        self._cleanup(now)

        if self._muted.get(user.id, 0) > now:
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer()
                except Exception:
                    pass
            return None

        hits = self._hits.setdefault(user.id, deque())

        while hits and now - hits[0] > self._window:
            hits.popleft()

        hits.append(now)

        if len(hits) > self._limit:
            hits.clear()
            self._muted[user.id] = now + self._mute
            logger.warning("Flood from user %s, muted for %ss", user.id, self._mute)

            try:
                if isinstance(event, CallbackQuery):
                    await event.answer("⏳ کمی آهسته‌تر.", show_alert=True)
                else:
                    await event.answer("⏳ درخواست‌هایت زیاد بود؛ چند ثانیه صبر کن.")
            except Exception:
                pass

            return None

        return await handler(event, data)
