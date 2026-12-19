"""Database operations. Handlers stay thin and only call these functions."""

import re
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db import Session
from app.models import (
    OPEN_STATUSES,
    Order,
    Product,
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

        order.receipt_file_id = file_id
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