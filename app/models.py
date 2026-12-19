from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Float,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow():
    return datetime.now(timezone.utc)


class Status:
    AWAITING = "awaiting_receipt"
    PENDING = "pending"
    LEGACY_PENDING = "pending_delivery"  # old orders paid with Gem
    COMPLETED = "completed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


OPEN_STATUSES = (Status.PENDING, Status.LEGACY_PENDING)
PRODUCT_TYPES = ("vpn", "stars", "premium")


class User(Base):
    __tablename__ = "novix_users"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        index=True,
        nullable=False,
    )

    username: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    first_name: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    # Verified through Telegram's "share contact" button only.
    phone: Mapped[str | None] = mapped_column(
        String(32),
        index=True,
        nullable=True,
    )

    phone_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Product(Base):
    __tablename__ = "novix_products"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    # vpn | stars | premium
    product_type: Mapped[str] = mapped_column(
        String(30),
        index=True,
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        Text,
        default="",
        nullable=False,
    )

    price_toman: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False,
    )

    # Optional USD source prices for automatic Stars/Premium pricing.
    supplier_price_usd: Mapped[float] = mapped_column(
        Float, default=0, nullable=False
    )
    telegram_price_usd: Mapped[float] = mapped_column(
        Float, default=0, nullable=False
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Order(Base):
    __tablename__ = "novix_orders"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        index=True,
        nullable=False,
    )

    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("novix_products.id"),
        nullable=True,
    )

    product_type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
    )

    product_name: Mapped[str] = mapped_column(
        String(200),
        default="",
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        Text,
        default="",
        nullable=False,
    )

    amount_toman: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        nullable=False,
    )

    # Account that receives Stars / Premium.
    recipient: Mapped[str | None] = mapped_column(
        String(150),
        nullable=True,
    )

    receipt_file_id: Mapped[str | None] = mapped_column(
        String(300),
        nullable=True,
    )

    # Delivery code / VPN config, stored encrypted.
    config_encrypted: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(30),
        default=Status.PENDING,
        index=True,
        nullable=False,
    )

    # Message id of the receipt in the admin chat. The admin can reply
    # to that message with the code, and we find the order from it.
    admin_message_id: Mapped[int | None] = mapped_column(
        BigInteger,
        index=True,
        nullable=True,
    )

    reject_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

class PricingSettings(Base):
    __tablename__ = "novix_pricing_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    margin_percent: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    usd_toman: Mapped[float] = mapped_column(Float, default=0, nullable=False)
    rate_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rate_source: Mapped[str] = mapped_column(
        String(100), default="NerkhAra", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
