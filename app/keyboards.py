from aiogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from app.config import settings
from app.models import Product

# Button colors: "primary" (blue), "success" (green), "danger" (red).
# They are only sent when the installed aiogram knows the field.
_INLINE_STYLE_OK = "style" in InlineKeyboardButton.model_fields
_REPLY_STYLE_OK = "style" in KeyboardButton.model_fields

PRODUCT_ICONS = {
    "vpn": "🚀",
    "stars": "⭐",
    "premium": "👑",
}


def _inline(text: str, callback_data: str, style: str | None = None):
    data = {"text": text, "callback_data": callback_data}

    if style and settings.button_colors and _INLINE_STYLE_OK:
        data["style"] = style

    return InlineKeyboardButton(**data)


def _reply(
    text: str,
    style: str | None = None,
    request_contact: bool = False,
):
    data = {"text": text}

    if request_contact:
        data["request_contact"] = True

    if style and settings.button_colors and _REPLY_STYLE_OK:
        data["style"] = style

    return KeyboardButton(**data)


def main_menu_kb(is_admin: bool = False):
    rows = [
        [
            _reply("🚀 خرید VPN", "primary"),
            _reply("👑 تلگرام پرمیوم", "primary"),
        ],
        [
            _reply("⭐ خرید استارز", "primary"),
            _reply("📦 سفارش‌های من"),
        ],
        [
            _reply("📖 راهنما"),
            _reply("💬 پشتیبانی"),
        ],
    ]

    if is_admin:
        rows.append([_reply("🛠 پنل مدیریت", "danger")])

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
    )


def back_kb():
    return ReplyKeyboardMarkup(
        keyboard=[[_reply("🏠 صفحه اصلی")]],
        resize_keyboard=True,
    )


def cancel_kb():
    return ReplyKeyboardMarkup(
        keyboard=[[_reply("❌ انصراف", "danger")]],
        resize_keyboard=True,
    )


def phone_request_kb():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                _reply(
                    "📱 ارسال شماره‌ی من",
                    "success",
                    request_contact=True,
                )
            ],
            [_reply("🏠 صفحه اصلی")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def products_kb(products: list[Product], prefix: str):
    rows = []
    icon = PRODUCT_ICONS.get(prefix, "🛒")

    for product in products:
        label = f"{icon} {product.name}"

        if product.price_toman:
            label += f" | {product.price_toman:,} تومان"

        rows.append([_inline(label, f"{prefix}:{product.id}", "primary")])

    rows.extend([
        [_inline("📦 سفارش‌های من", "my_orders")],
        [_inline("💬 پشتیبانی", "support")],
        [_inline("🏠 صفحه اصلی", "go_main")],
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_kb(product_id: int, product_type: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _inline(
                    "💳 پرداخت کارت‌به‌کارت",
                    f"pay:{product_id}",
                    "success",
                )
            ],
            [_inline("🔙 بازگشت", f"back_{product_type}")],
        ]
    )


def admin_order_kb(order_id: int, product_type: str = ""):
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            _inline(
                "✅ تأیید و ارسال کد",
                f"approve:{order_id}",
                "success",
            ),
            _inline(
                "❌ رد درخواست",
                f"reject:{order_id}",
                "danger",
            ),
        ]]
    )


def factor_kb(order_id: int):
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            _inline("✅ تأیید", f"confirm:{order_id}", "success"),
            _inline("❌ لغو خرید", f"cancelorder:{order_id}", "danger"),
        ]]
    )


def stars_recipient_kb(username: str | None):
    rows = []

    if username:
        rows.append([
            _inline(
                f"🙋 برای خودم (@{username})",
                "stars_self",
                "success",
            )
        ])

    rows.append([_inline("❌ لغو خرید", "stars_cancel", "danger")])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def links_kb(links: dict):
    rows = []

    if links.get("news"):
        rows.append([InlineKeyboardButton(
            text="📢 کانال اخبار و قیمت‌ها", url=links["news"]
        )])

    if links.get("receipts"):
        rows.append([InlineKeyboardButton(
            text="🧾 کانال رسیدها", url=links["receipts"]
        )])

    if links.get("support"):
        rows.append([InlineKeyboardButton(
            text="💬 پشتیبانی", url=f"https://t.me/{links['support']}"
        )])

    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
