import os

from dotenv import load_dotenv

load_dotenv()


def get_env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def get_int_env(name: str, default: int) -> int:
    value = get_env(name, str(default))
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc


def get_bool_env(name: str, default: bool) -> bool:
    value = get_env(name, "1" if default else "0").lower()
    return value in ("1", "true", "yes", "on")


class Settings:
    bot_token = get_env("BOT_TOKEN")
    admin_id = get_int_env("ADMIN_ID", 0)

    database_url = get_env("DATABASE_URL")
    encryption_key = get_env("ENCRYPTION_KEY")

    # Payment details live in .env only, never in source code.
    card_number = get_env("CARD_NUMBER")
    card_holder = get_env("CARD_HOLDER")

    support_username = get_env("SUPPORT_USERNAME")
    timezone = get_env("TIMEZONE", "Asia/Tehran")

    # Style
    brand = get_env("BRAND_NAME", "No-Vix")
    welcome_image = get_env("WELCOME_IMAGE")  # Telegram file_id or https URL
    button_colors = get_bool_env("BUTTON_COLORS", True)

    # Phone verification (anti-phishing)
    # When enabled, only Iranian numbers (+98) are accepted.
    require_iran_phone = get_bool_env("REQUIRE_IRAN_PHONE", True)

    # Limits
    max_pending_orders = get_int_env("MAX_PENDING_ORDERS", 5)


settings = Settings()


def validate_settings():
    required = {
        "BOT_TOKEN": settings.bot_token,
        "ADMIN_ID": settings.admin_id,
        "DATABASE_URL": settings.database_url,
        "ENCRYPTION_KEY": settings.encryption_key,
        "CARD_NUMBER": settings.card_number,
        "CARD_HOLDER": settings.card_holder,
    }

    missing = [name for name, value in required.items() if not value]

    if missing:
        raise RuntimeError(
            "Missing environment settings: " + ", ".join(missing)
        )

    if settings.max_pending_orders < 1:
        raise RuntimeError("MAX_PENDING_ORDERS must be at least 1")