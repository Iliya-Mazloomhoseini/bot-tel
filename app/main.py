import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat

from app.config import settings, validate_settings
from app.db import close_db, init_db
from app.handlers import router
from app.middlewares import PhoneGateMiddleware, ThrottleMiddleware

logger = logging.getLogger(__name__)


USER_COMMANDS = [
    BotCommand(command="start", description="شروع و منوی اصلی"),
    BotCommand(command="subscription", description="دریافت دوباره‌ی کانفیگ VPN"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand(command="pending", description="سفارش‌های در انتظار"),
    BotCommand(command="products", description="فهرست محصولات"),
    BotCommand(command="addproduct", description="افزودن محصول"),
]


async def setup_commands(bot: Bot):
    try:
        await bot.set_my_commands(USER_COMMANDS)
        await bot.set_my_commands(
            ADMIN_COMMANDS,
            scope=BotCommandScopeChat(chat_id=settings.admin_id),
        )
    except Exception:
        logger.exception("Could not set bot commands")


async def check_admin_reachable(bot: Bot):
    """The admin must have pressed /start once, or receipts cannot arrive."""
    try:
        await bot.send_message(
            settings.admin_id,
            f"✅ ربات {settings.brand} روشن شد.",
        )
    except Exception:
        logger.warning(
            "Bot cannot message the admin (%s). "
            "Open the bot with the admin account and press /start.",
            settings.admin_id,
        )


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    validate_settings()

    bot = Bot(token=settings.bot_token)
    dispatcher = Dispatcher(storage=MemoryStorage())

    # Flood protection runs first, then the phone gate.
    throttle = ThrottleMiddleware()
    dispatcher.message.outer_middleware(throttle)
    dispatcher.callback_query.outer_middleware(throttle)

    # Users must share their phone before using anything else.
    gate = PhoneGateMiddleware()
    dispatcher.message.outer_middleware(gate)
    dispatcher.callback_query.outer_middleware(gate)

    dispatcher.include_router(router)

    try:
        await init_db()
        await setup_commands(bot)
        await check_admin_reachable(bot)

        logger.info("%s bot started successfully.", settings.brand)

        await dispatcher.start_polling(
            bot,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )

    except Exception:
        logger.exception("An error occurred while running the bot.")
        raise

    finally:
        await bot.session.close()
        await close_db()
        logger.info("%s bot stopped.", settings.brand)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")