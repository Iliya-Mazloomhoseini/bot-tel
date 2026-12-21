from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    false,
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
ALL_STATUSES = (
    Status.AWAITING,
    Status.PENDING,
    Status.LEGACY_PENDING,
    Status.COMPLETED,
    Status.REJECTED,
    Status.CANCELLED,
)
PRODUCT_TYPES = ("vpn", "national", "stars", "premium")

# Products that are delivered as a config (stored encrypted, can be re-sent).
CONFIG_TYPES = ("vpn", "national")


# IMPORTANT: this file must be identical in the bot and in the panel.
# Both projects share one database.


class User(Base):
    __tablename__ = "novix_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    telegram_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=False
    )

    username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(150), nullable=True)

    # Verified through Telegram's "share contact" button only.
    phone: Mapped[str | None] = mapped_column(
        String(32), index=True, nullable=True
    )
    phone_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Blocked users get no service from the bot. Managed from the panel.
    is_banned: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    ban_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Product(Base):
    __tablename__ = "novix_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # vpn | stars | premium
    product_type: Mapped[str] = mapped_column(
        String(30), index=True, nullable=False
    )

    description: Mapped[str] = mapped_column(Text, default="", nullable=False)

    price_toman: Mapped[int] = mapped_column(
        BigInteger, default=0, nullable=False
    )

    # Optional USD source prices for automatic Premium pricing.
    supplier_price_usd: Mapped[float] = mapped_column(
        Float, default=0, nullable=False
    )
    telegram_price_usd: Mapped[float] = mapped_column(
        Float, default=0, nullable=False
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Order(Base):
    __tablename__ = "novix_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    telegram_id: Mapped[int] = mapped_column(
        BigInteger, index=True, nullable=False
    )

    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("novix_products.id"), nullable=True
    )

    product_type: Mapped[str] = mapped_column(String(30), nullable=False)
    product_name: Mapped[str] = mapped_column(
        String(200), default="", nullable=False
    )
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)

    amount_toman: Mapped[int] = mapped_column(
        BigInteger, default=0, nullable=False
    )

    # Stars orders: how many stars, and the exact numbers used for the
    # price, locked at order time so a later price change never alters
    # an invoice that was already sent.
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit_price_toman: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    star_usd_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    usd_rate_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    margin_used: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Account that receives Stars / Premium.
    recipient: Mapped[str | None] = mapped_column(String(150), nullable=True)

    receipt_file_id: Mapped[str | None] = mapped_column(
        String(300), nullable=True
    )
    # Telegram's stable id of the photo. The same photo always has the
    # same value, so it detects a receipt used for a second order.
    receipt_unique_id: Mapped[str | None] = mapped_column(
        String(100), index=True, nullable=True
    )

    # Delivery code / VPN config, stored encrypted.
    config_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(30), default=Status.PENDING, index=True, nullable=False
    )

    # Message id of the receipt in the admin chat.
    admin_message_id: Mapped[int | None] = mapped_column(
        BigInteger, index=True, nullable=True
    )

    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Set when the text receipt was posted to the receipts channel, so
    # it is never posted twice.
    channel_posted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # VPN service dates (set from the panel).
    service_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    service_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class PricingSettings(Base):
    """One row (id=1): profit margin and the automatic USD rate."""

    __tablename__ = "novix_pricing_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    margin_percent: Mapped[float] = mapped_column(
        Float, default=0, nullable=False
    )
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


class Setting(Base):
    """Key/value settings edited from the panel and read by the bot.

    Examples: star price in USD, min and max stars, channel ids, links.
    """

    __tablename__ = "novix_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class AuditLog(Base):
    """Who did what in the panel and in the admin chat."""

    __tablename__ = "novix_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    action: Mapped[str] = mapped_column(
        String(60), index=True, default="", nullable=False
    )
    target: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        index=True,
        nullable=False,
    )