"""Database operations. Handlers stay thin and only call these functions."""

import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db import Session
from app.models import (
    OPEN_STATUSES,
    Order,
    PricingSettings,
    Product,
    Setting,
    Status,
    User,
    utcnow,
)
from app.security import decrypt_config, encrypt_config

_PERSIAN = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_ARABIC = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def parse_int(raw: str) -> int:
    """'450,000' / '۴۵۰٬۰۰۰' -> 450000. Raises ValueError."""
    cleaned = (raw or "").translate(_PERSIAN).translate(_ARABIC)
    cleaned = cleaned.replace(" ", "").replace("٬", "").replace(",", "")
    return int(cleaned)


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")

    if digits.startswith("00"):
        digits = digits[2:]

    return f"+{digits}" if digits else ""


def phone_allowed(phone: str) -> bool:
    """Iranian numbers look like +98 followed by 10 digits."""
    if not phone:
        return False

    if settings.require_iran_phone:
        return bool(re.fullmatch(r"\+98\d{10}", phone))

    return bool(re.fullmatch(r"\+\d{8,15}", phone))


# --------------------------------------------------
# Stars pricing (all numbers come from the panel)
# --------------------------------------------------

STARS_MIN_DEFAULT = 50
STARS_MAX_DEFAULT = 1000

# If the USD rate was not refreshed for this long, selling stars is
# paused so nobody buys at an old, wrong price.
RATE_MAX_AGE = timedelta(hours=6)


def parse_quantity(raw: str) -> int:
    """'۱۰۰' / '100' -> 100. Digits only, at most 7 digits."""
    cleaned = (raw or "").strip().translate(_PERSIAN).translate(_ARABIC)
    cleaned = cleaned.replace(",", "").replace("٬", "")

    if not cleaned.isdigit() or len(cleaned) > 7:
        raise ValueError("not a number")

    return int(cleaned)


def stars_unit_exact(
    star_usd: float,
    usd_toman: float,
    margin_percent: float,
) -> Decimal:
    """Price of ONE star in toman, with profit, not rounded."""
    return (
        Decimal(str(star_usd))
        * Decimal(str(usd_toman))
        * (Decimal(1) + Decimal(str(margin_percent)) / Decimal(100))
    )


def calc_stars_total(
    star_usd: float,
    usd_toman: float,
    margin_percent: float,
    quantity: int,
) -> int:
    """(USD per star x USD rate) x (1 + margin/100) x quantity, rounded up."""
    total = stars_unit_exact(star_usd, usd_toman, margin_percent) * quantity
    return int(total.to_integral_value(rounding=ROUND_CEILING))


def mask_handle(value: str | None) -> str:
    """'@Iliya4950' -> '@Ili***50' so receipts never expose full ids."""
    raw = (value or "").strip().lstrip("@")

    if not raw:
        return "—"

    if raw.isdigit():
        return f"{raw[:2]}***{raw[-2:]}" if len(raw) > 4 else "***"

    if len(raw) <= 4:
        return f"@{raw[:1]}***"

    return f"@{raw[:3]}***{raw[-2:]}"


def parse_chat_id(raw: str | None):
    """'-1001234567890' -> int, '@channel' -> '@channel', else None."""
    value = (raw or "").strip()

    if re.fullmatch(r"-?\d{5,20}", value):
        return int(value)

    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{4,31}", value):
        return value

    return None


def link_url(raw: str | None) -> str | None:
    """'@name', 't.me/name' or 'https://t.me/name' -> https URL."""
    value = (raw or "").strip()

    if not value:
        return None

    if value.startswith("@"):
        name = value[1:]
    else:
        match = re.fullmatch(
            r"(?:https?://)?(?:t|telegram)\.me/([A-Za-z0-9_+/]{3,64})",
            value,
        )
        name = match.group(1) if match else ""

    if not name:
        return None

    return f"https://t.me/{name}"


@dataclass
class Result:
    code: str
    order: Order | None = None
    config: str | None = None

    @property
    def ok(self) -> bool:
        return self.code == "ok"


# --------------------------------------------------
# Users
# --------------------------------------------------

async def touch_user(tg_user) -> User:
    """Create the user on first contact and keep name/username fresh."""
    for _ in range(2):
        async with Session() as session:
            result = await session.execute(
                select(User).where(User.telegram_id == tg_user.id)
            )
            user = result.scalar_one_or_none()

            if user is None:
                user = User(
                    telegram_id=tg_user.id,
                    username=tg_user.username,
                    first_name=tg_user.first_name,
                )
                session.add(user)
            else:
                user.username = tg_user.username
                user.first_name = tg_user.first_name

            try:
                await session.commit()
            except IntegrityError:  # two first messages at the same moment
                await session.rollback()
                continue

            return user

    raise RuntimeError("Could not create user")


async def get_user(telegram_id: int) -> User | None:
    async with Session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        return result.scalar_one_or_none()


async def save_phone(telegram_id: int, phone: str) -> User | None:
    async with Session() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        user = result.scalar_one_or_none()

        if user is None:
            return None

        user.phone = phone
        user.phone_verified_at = utcnow()

        await session.commit()
        return user


async def count_other_phone_accounts(phone: str, telegram_id: int) -> int:
    """How many OTHER telegram accounts registered the same phone."""
    if not phone:
        return 0

    async with Session() as session:
        result = await session.execute(
            select(func.count())
            .select_from(User)
            .where(User.phone == phone, User.telegram_id != telegram_id)
        )
        return int(result.scalar_one())


# --------------------------------------------------
# Products
# --------------------------------------------------

async def list_products(
    product_type: str | None = None,
    active_only: bool = True,
) -> list[Product]:
    async with Session() as session:
        query = select(Product).order_by(Product.id)

        if product_type:
            query = query.where(Product.product_type == product_type)

        if active_only:
            query = query.where(Product.is_active.is_(True))

        result = await session.execute(query)
        return list(result.scalars().all())


async def get_product(product_id: int | None) -> Product | None:
    if not product_id:
        return None

    async with Session() as session:
        return await session.get(Product, product_id)


async def add_product(
    product_type: str,
    name: str,
    price_toman: int,
    description: str,
) -> Product:
    async with Session() as session:
        product = Product(
            name=name,
            product_type=product_type,
            price_toman=price_toman,
            description=description,
            is_active=True,
        )
        session.add(product)
        await session.commit()
        await session.refresh(product)
        return product


async def toggle_product(product_id: int) -> Product | None:
    async with Session() as session:
        product = await session.get(Product, product_id)

        if product is None:
            return None

        product.is_active = not product.is_active
        await session.commit()
        return product


# --------------------------------------------------
# Orders
# --------------------------------------------------

async def get_order(order_id: int) -> Order | None:
    async with Session() as session:
        return await session.get(Order, order_id)


async def find_order_by_admin_message(message_id: int) -> Order | None:
    async with Session() as session:
        result = await session.execute(
            select(Order)
            .where(Order.admin_message_id == message_id)
            .order_by(Order.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


async def create_order(
    telegram_id: int,
    product_id: int,
    recipient: str | None,
) -> Result:
    async with Session() as session:
        product = await session.get(Product, product_id)

        if product is None or not product.is_active:
            return Result("unavailable")

        if product.price_toman <= 0:
            return Result("no_price")

        # Old unfinished orders of this user are cancelled, so the
        # user never piles up orders that have no receipt.
        await session.execute(
            update(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.status == Status.AWAITING,
            )
            .values(status=Status.CANCELLED)
        )

        order = Order(
            telegram_id=telegram_id,
            product_id=product.id,
            product_type=product.product_type,
            product_name=product.name,
            description=product.description or product.name,
            amount_toman=product.price_toman,
            recipient=recipient,
            status=Status.AWAITING,
        )
        session.add(order)
        await session.commit()
        await session.refresh(order)

        return Result("ok", order=order)


async def cancel_awaiting_orders(telegram_id: int) -> None:
    async with Session() as session:
        await session.execute(
            update(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.status == Status.AWAITING,
            )
            .values(status=Status.CANCELLED)
        )
        await session.commit()


async def attach_receipt(
    order_id: int,
    telegram_id: int,
    file_id: str,
    unique_id: str | None = None,
) -> Result:
    async with Session() as session:
        order = await session.get(Order, order_id, with_for_update=True)

        if (
            order is None
            or order.telegram_id != telegram_id
            or order.status != Status.AWAITING
        ):
            return Result("invalid")

        open_count = await session.execute(
            select(func.count())
            .select_from(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.status.in_(OPEN_STATUSES),
            )
        )

        if int(open_count.scalar_one()) >= settings.max_pending_orders:
            return Result("limit")

        # The same photo can never be used for a second order.
        if unique_id:
            reused = await session.execute(
                select(func.count())
                .select_from(Order)
                .where(
                    Order.receipt_unique_id == unique_id,
                    Order.id != order_id,
                    Order.status.in_(
                        OPEN_STATUSES + (Status.COMPLETED, Status.REJECTED)
                    ),
                )
            )

            if int(reused.scalar_one()) > 0:
                return Result("duplicate")

        order.receipt_file_id = file_id
        order.receipt_unique_id = unique_id
        order.status = Status.PENDING
        order.paid_at = utcnow()

        await session.commit()
        return Result("ok", order=order)


async def set_admin_message(order_id: int, message_id: int) -> None:
    async with Session() as session:
        order = await session.get(Order, order_id)

        if order is not None:
            order.admin_message_id = message_id
            await session.commit()


async def approve_order(order_id: int, code: str | None) -> Result:
    async with Session() as session:
        order = await session.get(Order, order_id, with_for_update=True)

        if order is None:
            return Result("not_found")

        if order.status not in OPEN_STATUSES:
            return Result("bad_state", order=order)

        if code:
            order.config_encrypted = encrypt_config(code)

        order.status = Status.COMPLETED
        order.delivered_at = utcnow()

        await session.commit()
        return Result("ok", order=order, config=code)


async def reject_order(order_id: int, reason: str | None) -> Result:
    async with Session() as session:
        order = await session.get(Order, order_id, with_for_update=True)

        if order is None:
            return Result("not_found")

        if order.status not in OPEN_STATUSES:
            return Result("bad_state", order=order)

        order.status = Status.REJECTED
        order.reject_reason = reason

        await session.commit()
        return Result("ok", order=order)


async def list_pending_orders() -> list[Order]:
    async with Session() as session:
        result = await session.execute(
            select(Order)
            .where(Order.status.in_(OPEN_STATUSES))
            .order_by(Order.id)
        )
        return list(result.scalars().all())


async def user_orders(telegram_id: int, limit: int = 15) -> list[Order]:
    async with Session() as session:
        result = await session.execute(
            select(Order)
            .where(Order.telegram_id == telegram_id)
            .order_by(Order.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())


async def completed_vpn_orders(telegram_id: int) -> list[Order]:
    async with Session() as session:
        result = await session.execute(
            select(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.product_type == "vpn",
                Order.status == Status.COMPLETED,
                Order.config_encrypted.is_not(None),
            )
            .order_by(Order.id.desc())
        )
        return list(result.scalars().all())


async def get_user_config(order_id: int, telegram_id: int):
    """Returns (order, decrypted config) or None."""
    async with Session() as session:
        order = await session.get(Order, order_id)

        if (
            order is None
            or order.telegram_id != telegram_id
            or order.product_type != "vpn"
            or order.status != Status.COMPLETED
            or not order.config_encrypted
        ):
            return None

        return order, decrypt_config(order.config_encrypted)


# --------------------------------------------------
# Settings edited from the panel
# --------------------------------------------------

async def get_settings(*keys: str) -> dict[str, str]:
    async with Session() as session:
        result = await session.execute(
            select(Setting).where(Setting.key.in_(keys))
        )
        return {row.key: row.value for row in result.scalars().all()}


@dataclass
class StarsConfig:
    minimum: int
    maximum: int
    star_usd: float
    usd_toman: float
    margin: float
    rate_updated_at: object = None

    @property
    def ready(self) -> bool:
        """Prices are only valid with a positive, fresh USD rate."""
        if self.star_usd <= 0 or self.usd_toman <= 0:
            return False

        if self.rate_updated_at is None:
            return False

        return utcnow() - self.rate_updated_at <= RATE_MAX_AGE

    def total(self, quantity: int) -> int:
        return calc_stars_total(
            self.star_usd, self.usd_toman, self.margin, quantity
        )

    def unit(self) -> int:
        value = stars_unit_exact(self.star_usd, self.usd_toman, self.margin)
        return int(value.to_integral_value(rounding=ROUND_CEILING))


def _to_float(raw: str | None) -> float:
    try:
        return float((raw or "0").strip())
    except ValueError:
        return 0.0


def _to_int(raw: str | None, default: int) -> int:
    try:
        return int((raw or "").strip())
    except ValueError:
        return default


async def get_stars_config() -> StarsConfig:
    values = await get_settings("star_usd_price", "stars_min", "stars_max")

    async with Session() as session:
        pricing = await session.get(PricingSettings, 1)

    minimum = max(1, _to_int(values.get("stars_min"), STARS_MIN_DEFAULT))
    maximum = max(minimum, _to_int(values.get("stars_max"), STARS_MAX_DEFAULT))

    return StarsConfig(
        minimum=minimum,
        maximum=maximum,
        star_usd=_to_float(values.get("star_usd_price")),
        usd_toman=float(pricing.usd_toman or 0) if pricing else 0.0,
        margin=max(0.0, float(pricing.margin_percent or 0)) if pricing else 0.0,
        rate_updated_at=pricing.rate_updated_at if pricing else None,
    )


async def get_links() -> dict[str, str | None]:
    values = await get_settings(
        "support_username",
        "news_channel_link",
        "receipts_channel_link",
    )
    support = (
        values.get("support_username") or settings.support_username or ""
    ).strip()

    return {
        "support": support.lstrip("@") or None,
        "news": link_url(values.get("news_channel_link")),
        "receipts": link_url(values.get("receipts_channel_link")),
    }


# --------------------------------------------------
# Stars orders (custom quantity)
# --------------------------------------------------

async def create_stars_order(
    telegram_id: int,
    quantity: int,
    recipient: str,
) -> Result:
    config = await get_stars_config()

    if not config.ready:
        return Result("no_price")

    if quantity < config.minimum or quantity > config.maximum:
        return Result("range")

    total = config.total(quantity)

    if total <= 0:
        return Result("no_price")

    async with Session() as session:
        await session.execute(
            update(Order)
            .where(
                Order.telegram_id == telegram_id,
                Order.status == Status.AWAITING,
            )
            .values(status=Status.CANCELLED)
        )

        # Every number used for the price is saved, so a later change of
        # the rate or margin never changes an invoice already sent.
        order = Order(
            telegram_id=telegram_id,
            product_id=None,
            product_type="stars",
            product_name=f"{quantity:,} استارز",
            description=f"{quantity:,} استارز تلگرام",
            amount_toman=total,
            quantity=quantity,
            unit_price_toman=config.unit(),
            star_usd_used=config.star_usd,
            usd_rate_used=config.usd_toman,
            margin_used=config.margin,
            recipient=recipient,
            status=Status.AWAITING,
        )
        session.add(order)
        await session.commit()
        await session.refresh(order)

        return Result("ok", order=order)


async def cancel_user_order(order_id: int, telegram_id: int) -> bool:
    """Cancel an order that has no receipt yet. Only its owner can."""
    async with Session() as session:
        result = await session.execute(
            update(Order)
            .where(
                Order.id == order_id,
                Order.telegram_id == telegram_id,
                Order.status == Status.AWAITING,
            )
            .values(status=Status.CANCELLED)
        )
        await session.commit()
        return result.rowcount == 1


async def get_awaiting_order(order_id: int, telegram_id: int) -> Order | None:
    order = await get_order(order_id)

    if (
        order is None
        or order.telegram_id != telegram_id
        or order.status != Status.AWAITING
    ):
        return None

    return order


# --------------------------------------------------
# Receipts channel (text only, posted once per order)
# --------------------------------------------------

async def claim_channel_post(order_id: int) -> bool:
    """True for exactly one caller, even if the bot and the panel race."""
    async with Session() as session:
        result = await session.execute(
            update(Order)
            .where(
                Order.id == order_id,
                Order.status == Status.COMPLETED,
                Order.channel_posted_at.is_(None),
            )
            .values(channel_posted_at=utcnow())
        )
        await session.commit()
        return result.rowcount == 1


async def release_channel_post(order_id: int) -> None:
    async with Session() as session:
        await session.execute(
            update(Order)
            .where(Order.id == order_id)
            .values(channel_posted_at=None)
        )
        await session.commit()
