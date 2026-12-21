import logging
import time
from collections import deque

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery

from app.config import settings

logger = logging.getLogger(__name__)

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
