import logging
import re
from html import escape

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app import services
from app.config import settings
from app.keyboards import (
    admin_order_kb,
    back_kb,
    cancel_kb,
    factor_kb,
    links_kb,
    main_menu_kb,
    payment_kb,
    phone_request_kb,
    products_kb,
    stars_recipient_kb,
)
from app.models import OPEN_STATUSES, PRODUCT_TYPES, Status
from app.states import AdminFlow, UserFlow

router = Router()
logger = logging.getLogger(__name__)

# Every product needs a verified phone number before purchase.
PHONE_REQUIRED = PRODUCT_TYPES
RECIPIENT_TYPES = ("stars", "premium")

TYPE_TITLES = {
    "vpn": "VPN",
    "stars": "استارز",
    "premium": "پرمیوم",
}

TYPE_ICONS = {
    "vpn": "🚀",
    "stars": "⭐",
    "premium": "👑",
}

STATUS_NAMES = {
    Status.AWAITING: "⏳ در انتظار ارسال رسید",
    Status.PENDING: "🔎 در حال بررسی",
    Status.LEGACY_PENDING: "🔎 در انتظار تحویل",
    Status.COMPLETED: "✅ تکمیل‌شده",
    Status.REJECTED: "❌ ردشده",
    Status.CANCELLED: "🚫 لغوشده",
}

# Divider used in every message. Change it here to restyle the whole bot.
LINE = "〰️〰️〰️〰️〰️〰️"

RECIPIENT_PATTERN = re.compile(r"^(@?[A-Za-z][A-Za-z0-9_]{4,31}|\d{5,15})$")


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def is_admin(user_id: int) -> bool:
    return user_id == settings.admin_id


def menu(user_id: int):
    return main_menu_kb(is_admin(user_id))


def invoice_text(amount: int, title: str, order_id: int) -> str:
    return (
        f"🧾 <b>فاکتور پرداخت {escape(settings.brand)}</b>\n"
        f"{LINE}\n\n"
        f"🔖 شماره سفارش: <b>#{order_id}</b>\n"
        f"📦 محصول: {escape(title)}\n\n"
        f"💰 <b>مبلغ قابل پرداخت: {amount:,} تومان</b>\n\n"
        "<blockquote>"
        f"💳 شماره کارت:\n<code>{escape(settings.card_number)}</code>\n"
        f"👤 به نام: <b>{escape(settings.card_holder)}</b>"
        "</blockquote>\n\n"
        "📸 بعد از پرداخت، عکس رسید را همین‌جا بفرست."
    )


async def notify_user(bot, user_id: int, text: str) -> bool:
    try:
        await bot.send_message(user_id, text, parse_mode="HTML")
        return True
    except Exception:
        logger.exception("Could not notify user %s", user_id)
        return False


def factor_text(order) -> str:
    if order.product_type == "stars":
        title = "فاکتور خرید استارز"
        amount_label = f"{order.quantity:,} استارز"
    else:
        title = "فاکتور خرید پرمیوم"
        amount_label = order.product_name

    return (
        f"🧾 <b>{title}</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        f"📊 مقدار خرید: <b>{escape(amount_label)}</b>\n"
        f"🔖 کد پیگیری: <code>{order.id}</code>\n"
        f"💰 مبلغ فاکتور: <b>{order.amount_toman:,} تومان</b>\n"
        f"💳 مبلغ نهایی: <b>{order.amount_toman:,} تومان</b>"
        "</blockquote>\n"
        "<blockquote>"
        f"⭐ دریافت‌کننده: <code>{escape(order.recipient or '—')}</code>"
        "</blockquote>\n\n"
        "💡 اگر مورد تأیید است روی دکمه‌ی «تأیید» بزن."
    )


def receipt_channel_text(order, user) -> str:
    """Text only, no photo. Ids are masked to protect buyers."""
    if order.recipient:
        who = services.mask_handle(order.recipient)
    elif user and user.username:
        who = services.mask_handle(user.username)
    else:
        who = f"***{str(order.telegram_id)[-3:]}"

    icon = TYPE_ICONS.get(order.product_type, "🛒")

    return (
        f"✅ <b>سفارش #{order.id} تکمیل شد</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        f"{icon} محصول: <b>{escape(order.product_name)}</b>\n"
        f"🎯 گیرنده: <code>{escape(who)}</code>\n"
        f"💰 مبلغ: <b>{order.amount_toman:,} تومان</b>"
        "</blockquote>\n\n"
        f"🔒 {escape(settings.brand)}"
    )


async def post_receipt_to_channel(bot, order_id: int):
    """Post the finished order to the receipts channel, only once."""
    values = await services.get_settings("receipts_channel_id")
    chat_id = services.parse_chat_id(values.get("receipts_channel_id"))

    if chat_id is None:
        return

    if not await services.claim_channel_post(order_id):
        return

    order = await services.get_order(order_id)
    user = await services.get_user(order.telegram_id) if order else None

    if order is None:
        return

    try:
        await bot.send_message(
            chat_id,
            receipt_channel_text(order, user),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("Could not post order %s to the channel", order_id)
        await services.release_channel_post(order_id)


def admin_caption(order, user, duplicates: int) -> str:
    name = escape(user.first_name or "—") if user else "—"
    username = (
        f"@{escape(user.username)}" if user and user.username else "ندارد"
    )
    phone = (
        f"<code>{escape(user.phone)}</code>"
        if user and user.phone
        else "ثبت نشده"
    )

    lines = [
        f"🧾 <b>سفارش جدید #{order.id}</b>",
        LINE,
        "",
        f"📦 محصول: <b>{escape(order.product_name)}</b> "
        f"({TYPE_TITLES.get(order.product_type, order.product_type)})",
        f"💰 مبلغ: <b>{order.amount_toman:,} تومان</b>",
    ]

    if order.recipient:
        lines.append(f"🎯 گیرنده: <code>{escape(order.recipient)}</code>")

    lines += [
        "",
        "<blockquote>"
        "👤 <b>مشخصات خریدار</b>\n"
        f'نام: <a href="tg://user?id={order.telegram_id}">{name}</a>\n'
        f"یوزرنیم: {username}\n"
        f"آیدی: <code>{order.telegram_id}</code>\n"
        f"📱 شماره: {phone}"
        "</blockquote>",
    ]

    if duplicates:
        lines += [
            "",
            f"⚠️ این شماره در {duplicates} حساب دیگر هم ثبت شده!",
        ]

    lines += [
        "",
        "↩️ برای تحویل، روی همین پیام ریپلای بزن و کد را بنویس،",
        "یا دکمه‌ی تأیید را بزن.",
    ]

    return "\n".join(lines)


async def notify_admin_order(bot, order_id: int):
    order = await services.get_order(order_id)

    if order is None:
        return

    user = await services.get_user(order.telegram_id)
    duplicates = 0

    if user and user.phone:
        duplicates = await services.count_other_phone_accounts(
            user.phone,
            user.telegram_id,
        )

    caption = admin_caption(order, user, duplicates)
    keyboard = admin_order_kb(order.id, order.product_type)

    try:
        if order.receipt_file_id:
            sent = await bot.send_photo(
                settings.admin_id,
                order.receipt_file_id,
                caption=caption,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
        else:
            sent = await bot.send_message(
                settings.admin_id,
                caption,
                reply_markup=keyboard,
                parse_mode="HTML",
            )

        await services.set_admin_message(order.id, sent.message_id)

    except Exception:
        logger.exception("Could not notify admin about order %s", order_id)


async def close_admin_message(bot, order):
    """Remove the buttons from the receipt message after a decision."""
    if not order or not order.admin_message_id:
        return

    try:
        await bot.edit_message_reply_markup(
            chat_id=settings.admin_id,
            message_id=order.admin_message_id,
            reply_markup=None,
        )
    except Exception:
        pass


# --------------------------------------------------
# Start, home, cancel
# --------------------------------------------------

def welcome_text(need_phone: bool) -> str:
    text = (
        f"✨ <b>به {escape(settings.brand)} خوش اومدی</b> ✨\n"
        f"{LINE}\n\n"
        "مرجع خرید سریع و امن سرویس‌های تلگرام و اینترنت 🌐\n\n"
        "<blockquote>"
        "🚀 VPN پرسرعت با کانفیگ اختصاصی\n"
        "👑 تلگرام پرمیوم برای حساب خودت\n"
        "⭐ استارز تلگرام با تحویل سریع\n"
        "📦 پیگیری لحظه‌ای سفارش‌ها"
        "</blockquote>\n\n"
        "⚡ تحویل سریع  •  🔒 پرداخت امن  •  💬 پشتیبانی"
    )

    if need_phone:
        text += (
            "\n\n📱 <b>قدم اول: تأیید شماره</b>\n"
            "<blockquote>"
            "برای امنیت خریدها و جلوگیری از کلاهبرداری، شماره و آیدی "
            "تلگرامت یک‌بار ثبت می‌شود. فقط یک ضربه روی دکمه‌ی "
            "زیر کافی است 👇"
            "</blockquote>"
        )
    else:
        text += "\n\n👇 از منوی زیر انتخاب کن:"

    return text


@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    user = await services.touch_user(message.from_user)

    need_phone = not user.phone
    text = welcome_text(need_phone)

    if need_phone:
        keyboard = phone_request_kb()
    else:
        keyboard = menu(message.from_user.id)

    if settings.welcome_image:
        try:
            await message.answer_photo(
                settings.welcome_image,
                caption=text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return
        except Exception:
            logger.exception("Welcome image failed")

    await message.answer(text, parse_mode="HTML", reply_markup=keyboard)


@router.message(F.text == "🏠 صفحه اصلی")
async def home(message: Message, state: FSMContext):
    await state.clear()
    await services.cancel_awaiting_orders(message.from_user.id)

    await message.answer(
        f"🏠 صفحه اصلی {escape(settings.brand)}",
        reply_markup=menu(message.from_user.id),
    )


@router.message(F.text == "❌ انصراف")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await services.cancel_awaiting_orders(message.from_user.id)

    await message.answer(
        "❌ عملیات لغو شد.",
        reply_markup=menu(message.from_user.id),
    )


@router.callback_query(F.data == "go_main")
async def go_main(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        "🏠 صفحه اصلی",
        reply_markup=menu(callback.from_user.id),
    )
    await callback.answer()


# --------------------------------------------------
# Guide and support
# --------------------------------------------------

@router.message(F.text == "📖 راهنما")
async def guide(message: Message):
    await message.answer(
        f"📖 <b>راهنمای {escape(settings.brand)}</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        "❶ محصول موردنظرت را انتخاب کن.\n"
        "❷ شماره‌ات را با دکمه‌ی رسمی تلگرام تأیید کن.\n"
        "❸ مبلغ را کارت‌به‌کارت پرداخت کن و عکس رسید را بفرست.\n"
        "❹ بعد از بررسی، کد یا سرویس همین‌جا برایت ارسال می‌شود."
        "</blockquote>\n\n"
        "💰 همه‌ی قیمت‌ها به تومان است.\n"
        "📦 وضعیت سفارش‌ها در بخش «سفارش‌های من» است.",
        parse_mode="HTML",
        reply_markup=links_kb(await services.get_links())
        or menu(message.from_user.id),
    )


@router.message(F.text == "💬 پشتیبانی")
@router.callback_query(F.data == "support")
async def support(event: Message | CallbackQuery):
    text = "💬 برای پشتیبانی با ادمین فروشگاه در ارتباط باش."
    links = await services.get_links()

    if links["support"]:
        text += f"\n@{links['support']}"

    if isinstance(event, CallbackQuery):
        await event.message.answer(text)
        await event.answer()
    else:
        await event.answer(text)


# --------------------------------------------------
# Catalog
# --------------------------------------------------

CATALOG_TEXTS = {
    "vpn": (
        "🚀 <b>فروشگاه VPN</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        "🌐 انتخاب حجم و مدت سرویس\n"
        "🔐 کانفیگ اختصاصی\n"
        "⚡ تحویل سریع"
        "</blockquote>\n\n"
        "👇 پلن موردنظرت را انتخاب کن:"
    ),
    "stars": (
        "⭐ <b>فروشگاه استارز تلگرام</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        "✨ ارسال مستقیم به حساب تو\n"
        "🔒 با تأیید شماره‌ی موبایل"
        "</blockquote>\n\n"
        "👇 بسته‌ی موردنظرت را انتخاب کن:"
    ),
    "premium": (
        "👑 <b>فروشگاه تلگرام پرمیوم</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        "✨ انتخاب مدت اشتراک\n"
        "🎁 فعال‌سازی برای حساب موردنظر\n"
        "🔒 با تأیید شماره‌ی موبایل"
        "</blockquote>\n\n"
        "👇 پلن موردنظرت را انتخاب کن:"
    ),
}


async def catalog_content(product_type: str):
    products = await services.list_products(product_type)

    if not products:
        return None, None

    return (
        CATALOG_TEXTS[product_type],
        products_kb(products, product_type),
    )


async def show_catalog(message: Message, product_type: str):
    text, markup = await catalog_content(product_type)

    if text is None:
        await message.answer(
            "فعلاً محصول فعالی در این دسته وجود ندارد.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(F.text == "🚀 خرید VPN")
async def vpn_catalog(message: Message, state: FSMContext):
    await state.clear()
    await show_catalog(message, "vpn")


def stars_intro_text(config) -> str:
    return (
        "⭐ <b>خرید استارز تلگرام</b>\n"
        f"{LINE}\n\n"
        "<blockquote>"
        "✨ ارسال مستقیم به حساب خودت یا هر حسابی که بخواهی\n"
        "🔒 با تأیید شماره‌ی موبایل\n"
        "⚡ تحویل سریع بعد از تأیید رسید"
        "</blockquote>\n\n"
        f"💰 قیمت هر استارز: <b>{config.unit():,} تومان</b>\n"
        f"📉 حداقل خرید: <b>{config.minimum:,} استارز</b>\n"
        f"📈 حداکثر خرید: <b>{config.maximum:,} استارز</b>\n\n"
        "✍️ تعداد استارز موردنظرت را به‌صورت عدد بفرست:"
    )


@router.message(F.text == "⭐ خرید استارز")
async def stars_catalog(message: Message, state: FSMContext):
    await state.clear()
    config = await services.get_stars_config()

    if not config.ready:
        await message.answer(
            "⏳ قیمت استارز در حال به‌روزرسانی است.\n"
            "چند دقیقه‌ی دیگر دوباره امتحان کن.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await state.set_state(UserFlow.waiting_stars_quantity)
    await message.answer(
        stars_intro_text(config),
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(F.text == "👑 تلگرام پرمیوم")
async def premium_catalog(message: Message, state: FSMContext):
    await state.clear()
    await show_catalog(message, "premium")


@router.callback_query(F.data.regexp(r"^back_(vpn|premium)$"))
async def back_to_catalog(callback: CallbackQuery):
    product_type = callback.data.split("_", 1)[1]
    text, markup = await catalog_content(product_type)

    if text is None:
        await callback.answer("فعلاً محصولی وجود ندارد.", show_alert=True)
        return

    try:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=markup,
        )
    except Exception:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=markup,
        )

    await callback.answer()


@router.callback_query(F.data.regexp(r"^(vpn|stars|premium):\d+$"))
async def product_selected(callback: CallbackQuery):
    product_type, raw_id = callback.data.split(":")

    if product_type == "stars":
        await callback.answer(
            "برای خرید استارز از منوی «⭐ خرید استارز» استفاده کن.",
            show_alert=True,
        )
        return

    product = await services.get_product(int(raw_id))

    if (
        product is None
        or not product.is_active
        or product.product_type != product_type
    ):
        await callback.answer("محصول در دسترس نیست.", show_alert=True)
        return

    if product.price_toman <= 0:
        await callback.answer(
            "قیمت این محصول هنوز تنظیم نشده است.",
            show_alert=True,
        )
        return

    icon = TYPE_ICONS.get(product_type, "🛒")

    text = (
        f"{icon} <b>{escape(product.name)}</b>\n"
        f"{LINE}\n\n"
        f"💰 قیمت: <b>{product.price_toman:,} تومان</b>\n\n"
        f"📝 {escape(product.description or 'بدون توضیحات')}\n\n"
        "برای خرید، دکمه‌ی پرداخت را بزن 👇"
    )

    try:
        await callback.message.edit_text(
            text,
            parse_mode="HTML",
            reply_markup=payment_kb(product.id, product_type),
        )
    except Exception:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=payment_kb(product.id, product_type),
        )

    await callback.answer()


# --------------------------------------------------
# Purchase flow: phone -> recipient -> invoice -> receipt
# --------------------------------------------------

async def create_and_invoice(target, tg_user, state, product, recipient):
    result = await services.create_order(
        tg_user.id,
        product.id,
        recipient,
    )

    if not result.ok:
        await state.clear()
        await target.answer(
            "این محصول فعلاً در دسترس نیست.",
            reply_markup=menu(tg_user.id),
        )
        return

    order = result.order

    if product.product_type in RECIPIENT_TYPES:
        await state.clear()
        await target.answer(
            factor_text(order),
            parse_mode="HTML",
            reply_markup=factor_kb(order.id),
        )
        return

    title = product.name + (f" برای {recipient}" if recipient else "")

    await state.set_state(UserFlow.waiting_product_receipt)
    await state.update_data(order_id=order.id)

    await target.answer(
        invoice_text(order.amount_toman, title, order.id),
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


async def proceed_order(target, tg_user, state, product):
    if product.product_type in RECIPIENT_TYPES:
        await state.set_state(UserFlow.waiting_premium_recipient)
        await state.update_data(product_id=product.id)

        await target.answer(
            f"{TYPE_ICONS[product.product_type]} "
            f"<b>{escape(product.name)}</b>\n\n"
            "🎯 یوزرنیم (مثل <code>@name</code>) یا آیدی عددی "
            "حسابی که باید شارژ شود را بفرست.",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
        return

    await create_and_invoice(target, tg_user, state, product, None)


@router.callback_query(F.data.regexp(r"^pay:\d+$"))
async def pay_start(callback: CallbackQuery, state: FSMContext):
    product = await services.get_product(int(callback.data.split(":")[1]))

    if (
        product is None
        or not product.is_active
        or product.price_toman <= 0
        or product.product_type not in PRODUCT_TYPES
        or product.product_type == "stars"
    ):
        await callback.answer("محصول در دسترس نیست.", show_alert=True)
        return

    user = await services.touch_user(callback.from_user)

    await state.clear()
    await state.update_data(product_id=product.id)

    if product.product_type in PHONE_REQUIRED and not user.phone:
        await state.set_state(UserFlow.waiting_phone)

        await callback.message.answer(
            "📱 <b>تأیید شماره‌ی موبایل</b>\n"
            f"{LINE}\n\n"
            "<blockquote>"
            "برای امنیت خریدت و جلوگیری از کلاهبرداری، شماره و آیدی "
            "تلگرامت یک‌بار ثبت می‌شود. فقط یک ضربه روی دکمه‌ی "
            "زیر کافی است 👇"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=phone_request_kb(),
        )
        await callback.answer()
        return

    await callback.answer()
    await proceed_order(callback.message, callback.from_user, state, product)


@router.message(UserFlow.waiting_phone, F.contact)
async def got_phone(message: Message, state: FSMContext):
    contact = message.contact

    # Only the user's own contact is accepted, never a forwarded one.
    if contact.user_id != message.from_user.id:
        await message.answer(
            "❌ فقط شماره‌ی خودت پذیرفته می‌شود. "
            "با دکمه‌ی «ارسال شماره‌ی من» بفرست.",
            reply_markup=phone_request_kb(),
        )
        return

    phone = services.normalize_phone(contact.phone_number)

    if not services.phone_allowed(phone):
        await message.answer(
            "❌ فقط شماره‌های ایران (۹۸+) پذیرفته می‌شوند.\n"
            "اگر مشکلی داری با پشتیبانی تماس بگیر.",
            reply_markup=phone_request_kb(),
        )
        return

    await services.touch_user(message.from_user)
    await services.save_phone(message.from_user.id, phone)

    data = await state.get_data()
    product = await services.get_product(data.get("product_id"))

    await message.answer("✅ شماره‌ات تأیید و ثبت شد.")

    if product is None or not product.is_active:
        await state.clear()
        await message.answer(
            "این محصول دیگر فعال نیست.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await proceed_order(message, message.from_user, state, product)


@router.message(UserFlow.waiting_phone)
async def phone_other(message: Message):
    await message.answer(
        "📱 لطفاً با دکمه‌ی «ارسال شماره‌ی من» شماره‌ات را بفرست.",
        reply_markup=phone_request_kb(),
    )


# Phone shared from the welcome screen (no purchase in progress).
@router.message(F.contact)
async def contact_shared(message: Message):
    contact = message.contact

    if contact.user_id != message.from_user.id:
        await message.answer(
            "❌ فقط شماره‌ی خودت پذیرفته می‌شود. "
            "با دکمه‌ی «ارسال شماره‌ی من» بفرست.",
            reply_markup=phone_request_kb(),
        )
        return

    phone = services.normalize_phone(contact.phone_number)

    if not services.phone_allowed(phone):
        await message.answer(
            "❌ فقط شماره‌های ایران (۹۸+) پذیرفته می‌شوند.\n"
            "اگر مشکلی داری با پشتیبانی تماس بگیر.",
            reply_markup=phone_request_kb(),
        )
        return

    await services.touch_user(message.from_user)
    await services.save_phone(message.from_user.id, phone)

    await message.answer(
        "✅ <b>شماره‌ات تأیید شد!</b>\n"
        f"{LINE}\n\n"
        "حالا می‌تونی خرید کنی. از منوی زیر انتخاب کن 👇",
        parse_mode="HTML",
        reply_markup=menu(message.from_user.id),
    )


@router.message(UserFlow.waiting_premium_recipient)
async def got_recipient(message: Message, state: FSMContext):
    recipient = (message.text or "").strip()

    if not RECIPIENT_PATTERN.match(recipient):
        await message.answer(
            "❌ شناسه نامعتبر است.\n"
            "یوزرنیم (مثل @name) یا آیدی عددی بفرست."
        )
        return

    data = await state.get_data()
    product = await services.get_product(data.get("product_id"))

    if product is None or not product.is_active:
        await state.clear()
        await message.answer(
            "این محصول دیگر فعال نیست.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await create_and_invoice(
        message,
        message.from_user,
        state,
        product,
        recipient,
    )


async def show_stars_factor(target, tg_user, state, quantity, recipient):
    result = await services.create_stars_order(
        tg_user.id,
        quantity,
        recipient,
    )

    if result.code == "range":
        config = await services.get_stars_config()
        await target.answer(
            f"❌ تعداد باید بین {config.minimum:,} تا {config.maximum:,} باشد."
        )
        return

    if not result.ok:
        await state.clear()
        await target.answer(
            "⏳ قیمت استارز در حال به‌روزرسانی است؛ کمی بعد دوباره امتحان کن.",
            reply_markup=menu(tg_user.id),
        )
        return

    await state.clear()
    await target.answer(
        factor_text(result.order),
        parse_mode="HTML",
        reply_markup=factor_kb(result.order.id),
    )


@router.message(UserFlow.waiting_stars_quantity, F.text)
async def got_stars_quantity(message: Message, state: FSMContext):
    config = await services.get_stars_config()

    try:
        quantity = services.parse_quantity(message.text)
    except ValueError:
        await message.answer(
            "❌ فقط عدد بفرست.\n"
            f"بین {config.minimum:,} تا {config.maximum:,} استارز."
        )
        return

    if quantity < config.minimum or quantity > config.maximum:
        await message.answer(
            f"❌ تعداد باید بین {config.minimum:,} تا {config.maximum:,} باشد."
        )
        return

    await state.set_state(UserFlow.waiting_stars_recipient)
    await state.update_data(stars_quantity=quantity)

    await message.answer(
        f"⭐ <b>{quantity:,} استارز</b>\n\n"
        "🎯 یوزرنیم (مثل <code>@name</code>) یا آیدی عددی حسابی که "
        "باید استارز بگیرد را بفرست:",
        parse_mode="HTML",
        reply_markup=stars_recipient_kb(message.from_user.username),
    )


@router.message(UserFlow.waiting_stars_quantity)
async def stars_quantity_other(message: Message):
    await message.answer("✍️ تعداد استارز را به‌صورت عدد بفرست.")


@router.message(UserFlow.waiting_stars_recipient, F.text)
async def got_stars_recipient(message: Message, state: FSMContext):
    recipient = (message.text or "").strip()

    if not RECIPIENT_PATTERN.match(recipient):
        await message.answer(
            "❌ شناسه نامعتبر است.\n"
            "یوزرنیم (مثل @name) یا آیدی عددی بفرست."
        )
        return

    data = await state.get_data()
    quantity = data.get("stars_quantity")

    if not quantity:
        await state.clear()
        await message.answer(
            "دوباره از «⭐ خرید استارز» شروع کن.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await show_stars_factor(
        message,
        message.from_user,
        state,
        quantity,
        recipient,
    )


@router.message(UserFlow.waiting_stars_recipient)
async def stars_recipient_other(message: Message):
    await message.answer("🎯 یوزرنیم یا آیدی عددی را به‌صورت متن بفرست.")


@router.callback_query(
    UserFlow.waiting_stars_recipient,
    F.data == "stars_self",
)
async def stars_for_self(callback: CallbackQuery, state: FSMContext):
    username = callback.from_user.username
    data = await state.get_data()
    quantity = data.get("stars_quantity")

    if not username or not quantity:
        await callback.answer(
            "یوزرنیم تلگرامت تنظیم نشده؛ آن را تایپ کن.",
            show_alert=True,
        )
        return

    await callback.answer()
    await show_stars_factor(
        callback.message,
        callback.from_user,
        state,
        quantity,
        f"@{username}",
    )


@router.callback_query(F.data == "stars_cancel")
async def stars_cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.answer(
        "❌ خرید لغو شد.",
        reply_markup=menu(callback.from_user.id),
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^confirm:\d+$"))
async def confirm_order(callback: CallbackQuery, state: FSMContext):
    order = await services.get_awaiting_order(
        int(callback.data.split(":")[1]),
        callback.from_user.id,
    )

    if order is None:
        await callback.answer(
            "این فاکتور دیگر معتبر نیست.",
            show_alert=True,
        )
        return

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    title = order.product_name + (
        f" برای {order.recipient}" if order.recipient else ""
    )

    await state.set_state(UserFlow.waiting_product_receipt)
    await state.update_data(order_id=order.id)

    await callback.message.answer(
        invoice_text(order.amount_toman, title, order.id),
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.regexp(r"^cancelorder:\d+$"))
async def cancel_order(callback: CallbackQuery, state: FSMContext):
    done = await services.cancel_user_order(
        int(callback.data.split(":")[1]),
        callback.from_user.id,
    )

    await state.clear()

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    if done:
        await callback.message.answer(
            "❌ خرید لغو شد.",
            reply_markup=menu(callback.from_user.id),
        )
        await callback.answer()
    else:
        await callback.answer(
            "این فاکتور دیگر معتبر نیست.",
            show_alert=True,
        )


@router.message(UserFlow.waiting_product_receipt, F.photo)
async def got_receipt(message: Message, state: FSMContext):
    data = await state.get_data()
    order_id = data.get("order_id")

    if not order_id:
        await state.clear()
        await message.answer(
            "سفارش پیدا نشد؛ دوباره شروع کن.",
            reply_markup=menu(message.from_user.id),
        )
        return

    result = await services.attach_receipt(
        order_id,
        message.from_user.id,
        message.photo[-1].file_id,
        message.photo[-1].file_unique_id,
    )

    if result.code == "duplicate":
        logger.warning(
            "Reused receipt photo on order %s by user %s",
            order_id,
            message.from_user.id,
        )
        await message.answer(
            "⚠️ این رسید قبلاً برای سفارش دیگری ثبت شده است.\n"
            "رسید همین پرداخت را بفرست."
        )
        return

    if result.code == "limit":
        await state.clear()
        await message.answer(
            "⚠️ چند سفارش در حال بررسی داری. "
            "تا نتیجه‌ی آن‌ها اعلام نشود سفارش جدید ثبت نمی‌شود.",
            reply_markup=menu(message.from_user.id),
        )
        return

    if not result.ok:
        await state.clear()
        await message.answer(
            "این سفارش دیگر معتبر نیست.",
            reply_markup=menu(message.from_user.id),
        )
        return

    await state.clear()

    await message.answer(
        f"✅ <b>رسید سفارش #{order_id} ثبت شد.</b>\n\n"
        "🔎 ادمین در حال بررسی است. نتیجه همین‌جا اعلام می‌شود.",
        parse_mode="HTML",
        reply_markup=menu(message.from_user.id),
    )

    await notify_admin_order(message.bot, order_id)


@router.message(UserFlow.waiting_product_receipt)
async def receipt_other(message: Message):
    await message.answer("📸 لطفاً رسید را به‌صورت عکس ارسال کن.")


# --------------------------------------------------
# My orders and VPN configs
# --------------------------------------------------

@router.message(F.text == "📦 سفارش‌های من")
@router.callback_query(F.data == "my_orders")
async def my_orders(event: Message | CallbackQuery):
    user_id = event.from_user.id
    target = event.message if isinstance(event, CallbackQuery) else event

    orders = await services.user_orders(user_id)

    if not orders:
        await target.answer("هنوز سفارشی ثبت نکردی.")
    else:
        lines = [f"📦 <b>آخرین سفارش‌های تو</b>\n{LINE}"]

        for order in orders:
            lines.append(
                f"🔖 <b>#{order.id}</b> | {escape(order.product_name)}\n"
                f"💰 {order.amount_toman:,} تومان\n"
                f"{STATUS_NAMES.get(order.status, escape(order.status))}"
            )

        lines.append("📡 دریافت دوباره‌ی کانفیگ VPN: /subscription")

        await target.answer("\n\n".join(lines), parse_mode="HTML")

    if isinstance(event, CallbackQuery):
        await event.answer()


@router.message(Command("subscription"))
async def subscription_command(message: Message):
    orders = await services.completed_vpn_orders(message.from_user.id)

    if not orders:
        await message.answer("هنوز سرویس VPN تکمیل‌شده‌ای نداری.")
        return

    for order in orders:
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[[
                InlineKeyboardButton(
                    text="📥 دریافت دوباره کانفیگ",
                    callback_data=f"resend_config:{order.id}",
                )
            ]]
        )

        await message.answer(
            "📡 <b>سرویس VPN</b>\n"
            f"سفارش: #{order.id}\n"
            f"نام سرویس: {escape(order.product_name)}",
            parse_mode="HTML",
            reply_markup=keyboard,
        )


@router.callback_query(F.data.regexp(r"^resend_config:\d+$"))
async def resend_config(callback: CallbackQuery):
    found = await services.get_user_config(
        int(callback.data.split(":")[1]),
        callback.from_user.id,
    )

    if found is None:
        await callback.answer(
            "کانفیگ این سرویس در دسترس نیست.",
            show_alert=True,
        )
        return

    order, config_text = found

    await callback.message.answer(
        f"📡 <b>{escape(order.product_name)}</b>\n\n"
        f"<code>{escape(config_text)}</code>",
        parse_mode="HTML",
    )
    await callback.answer("کانفیگ ارسال شد.")


# --------------------------------------------------
# Admin: approve with code
# --------------------------------------------------

async def finish_approval(message: Message, state: FSMContext, order_id, text):
    order = await services.get_order(order_id)

    if order is None:
        await state.clear()
        await message.answer("سفارش پیدا نشد.")
        return

    text = (text or "").strip()

    if order.product_type == "vpn":
        if len(text) < 5:
            await message.answer(
                "کانفیگ معتبر نیست؛ دوباره ارسال کن."
            )
            return
        code = text
    else:
        if not text:
            await message.answer("کد یا پیام را بفرست (یا - برای بدون کد).")
            return
        code = None if text == "-" else text

    result = await services.approve_order(order_id, code)
    await state.clear()

    if result.code == "bad_state":
        await message.answer("این سفارش قبلاً بررسی شده است.")
        return

    if not result.ok:
        await message.answer("سفارش پیدا نشد.")
        return

    icon = TYPE_ICONS.get(order.product_type, "🛒")
    lines = [
        "🎉 <b>سفارش شما تأیید شد!</b>",
        LINE,
        "",
        f"{icon} محصول: {escape(order.product_name)}",
        f"🔖 شماره سفارش: #{order.id}",
    ]

    if order.recipient:
        lines.append(f"🎯 گیرنده: {escape(order.recipient)}")

    # ⬇️⬇️⬇️ بخش اصلاح‌شده: تفکیک بر اساس نوع محصول ⬇️⬇️⬇️
    if code:
        if order.product_type == "vpn":
            lines += [
                "",
                "🔑 <b>کد / کانفیگ شما:</b>",
                f"<code>{escape(code)}</code>",
            ]
        elif order.product_type == "stars":
            lines += [
                "",
                "⭐ <b>استارز شما با موفقیت شارژ شد!</b>",
                f"<code>{escape(code)}</code>",
            ]
        elif order.product_type == "premium":
            lines += [
                "",
                "👑 <b>اشتراک پرمیوم شما فعال شد!</b>",
                f"<code>{escape(code)}</code>",
            ]
        else:
            lines += [
                "",
                "🔑 <b>اطلاعات سفارش شما:</b>",
                f"<code>{escape(code)}</code>",
            ]
    # ⬆️⬆️⬆️ پایان بخش اصلاح‌شده ⬆️⬆️⬆️

    if order.product_type == "vpn":
        lines += ["", "📡 دریافت دوباره: /subscription"]

    lines += ["", f"از خریدت ممنونیم 💙 {escape(settings.brand)}"]

    delivered = await notify_user(
        message.bot,
        order.telegram_id,
        "\n".join(lines),
    )

    await close_admin_message(message.bot, order)
    await post_receipt_to_channel(message.bot, order_id)

    if delivered:
        await message.answer(f"✅ سفارش #{order_id} تحویل داده شد.")
    else:
        await message.answer(
            f"⚠️ سفارش #{order_id} ثبت شد اما پیام به کاربر نرسید "
            "(احتمالاً ربات را بلاک کرده)."
        )
@router.callback_query(F.data.regexp(r"^approve:\d+$"))
async def approve_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("دسترسی نداری.", show_alert=True)
        return

    order_id = int(callback.data.split(":")[1])
    order = await services.get_order(order_id)

    if order is None or order.status not in OPEN_STATUSES:
        await callback.answer(
            "این سفارش قبلاً بررسی شده.",
            show_alert=True,
        )
        return

    await state.clear()
    await state.set_state(AdminFlow.waiting_config)
    await state.update_data(order_id=order_id)

    if order.product_type == "vpn":
        prompt = "کانفیگ VPN را بفرست."
    else:
        prompt = "کد یا پیام تحویل را بفرست (یا - برای بدون کد)."

    await callback.message.answer(
        f"✅ <b>تأیید سفارش #{order_id}</b>\n\n"
        f"{prompt}\n\n"
        "💡 با فیش‌های زیاد، بهتر است روی خود پیام فیش ریپلای بزنی.",
        parse_mode="HTML",
    )
    await callback.answer()


# The reply handler must stay before the state handler below.
@router.message(
    F.reply_to_message,
    F.text,
    ~F.text.startswith("/"),
    F.from_user.id == settings.admin_id,
)
async def approve_by_reply(message: Message, state: FSMContext):
    order = await services.find_order_by_admin_message(
        message.reply_to_message.message_id
    )

    if order is None:
        raise SkipHandler

    if order.status not in OPEN_STATUSES:
        await message.answer("این سفارش قبلاً بررسی شده است.")
        return

    await finish_approval(message, state, order.id, message.text)


@router.message(AdminFlow.waiting_config, F.text)
async def approve_by_state(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    order_id = data.get("order_id")

    if not order_id:
        await state.clear()
        await message.answer("سفارش پیدا نشد.")
        return

    await finish_approval(message, state, order_id, message.text)


# --------------------------------------------------
# Admin: reject
# --------------------------------------------------

@router.callback_query(F.data.regexp(r"^reject:\d+$"))
async def reject_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("دسترسی نداری.", show_alert=True)
        return

    order_id = int(callback.data.split(":")[1])
    order = await services.get_order(order_id)

    if order is None or order.status not in OPEN_STATUSES:
        await callback.answer(
            "این سفارش قبلاً بررسی شده.",
            show_alert=True,
        )
        return

    await state.clear()
    await state.set_state(AdminFlow.waiting_rejection_reason)
    await state.update_data(order_id=order_id)

    await callback.message.answer(
        f"❌ <b>رد سفارش #{order_id}</b>\n\n"
        "دلیل رد را بنویس تا برای کاربر ارسال شود "
        "(یا - برای بدون دلیل).",
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(AdminFlow.waiting_rejection_reason, F.text)
async def reject_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    order_id = data.get("order_id")
    reason = (message.text or "").strip()
    reason = None if reason == "-" else reason

    result = await services.reject_order(order_id, reason)
    await state.clear()

    if result.code == "bad_state":
        await message.answer("این سفارش قبلاً بررسی شده است.")
        return

    if not result.ok:
        await message.answer("سفارش پیدا نشد.")
        return

    text = f"❌ <b>سفارش #{order_id} رد شد.</b>"

    if reason:
        text += f"\n\n📝 دلیل: {escape(reason)}"

    text += "\n\nدر صورت اشتباه بودن، با پشتیبانی در ارتباط باش."

    await notify_user(message.bot, result.order.telegram_id, text)
    await close_admin_message(message.bot, result.order)
    await message.answer(f"❌ سفارش #{order_id} رد شد.")


# --------------------------------------------------
# Admin panel
# --------------------------------------------------

@router.message(F.text == "🛠 پنل مدیریت")
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "🛠 <b>پنل مدیریت</b>\n"
        f"{LINE}\n\n"
        "➕ افزودن محصول:\n"
        "<code>/addproduct نوع | نام | قیمت_تومان | توضیحات</code>\n"
        "نوع: vpn یا stars یا premium\n\n"
        "/products — فهرست محصولات\n"
        "/pending — سفارش‌های در انتظار\n\n"
        "🖼 برای گذاشتن بنر خوش‌آمدگویی، یک عکس برای ربات بفرست "
        "تا file_id آن را بدهد.",
        parse_mode="HTML",
    )


@router.message(Command("addproduct"))
async def add_product(message: Message):
    if not is_admin(message.from_user.id):
        return

    raw = (message.text or "").partition(" ")[2]
    parts = [part.strip() for part in raw.split("|", 3)]

    if len(parts) < 4 or parts[0] not in PRODUCT_TYPES:
        await message.answer(
            "فرمت دستور:\n"
            "/addproduct نوع | نام | قیمت_تومان | توضیحات\n"
            "نوع: vpn یا stars یا premium"
        )
        return

    product_type, name, raw_price, description = parts

    try:
        price = services.parse_int(raw_price)
    except ValueError:
        price = 0

    if not name or price <= 0:
        await message.answer("نام یا قیمت نامعتبر است.")
        return

    product = await services.add_product(
        product_type,
        name,
        price,
        description,
    )

    await message.answer(
        f"✅ محصول #{product.id} اضافه شد:\n"
        f"{escape(name)}\n{price:,} تومان",
        parse_mode="HTML",
    )


@router.message(Command("products"))
async def admin_products(message: Message):
    if not is_admin(message.from_user.id):
        return

    products = await services.list_products(active_only=False)

    if not products:
        await message.answer("محصولی ثبت نشده.")
        return

    lines = []

    for product in products:
        status = "فعال ✅" if product.is_active else "غیرفعال ⛔"
        lines.append(
            f"#{product.id} | {escape(product.product_type)} | "
            f"{escape(product.name)}\n"
            f"{product.price_toman:,} تومان | {status}\n"
            f"/toggle_{product.id}"
        )

    await message.answer("\n\n".join(lines), parse_mode="HTML")


@router.message(F.text.regexp(r"^/toggle_\d+$"))
async def toggle_product(message: Message):
    if not is_admin(message.from_user.id):
        return

    product = await services.toggle_product(
        int(message.text.split("_")[1])
    )

    if product is None:
        await message.answer("محصول پیدا نشد.")
        return

    status = "فعال" if product.is_active else "غیرفعال"
    await message.answer(f"وضعیت محصول تغییر کرد: {status}")


@router.message(Command("pending"))
async def pending_orders(message: Message):
    if not is_admin(message.from_user.id):
        return

    orders = await services.list_pending_orders()

    if not orders:
        await message.answer("سفارش در انتظاری وجود ندارد.")
        return

    await message.answer(f"📋 {len(orders)} سفارش در انتظار بررسی:")

    for order in orders:
        await notify_admin_order(message.bot, order.id)


# --------------------------------------------------
# Admin: get a photo's file_id (for the welcome banner)
# Must stay last so purchase receipts are handled first.
# --------------------------------------------------

@router.message(F.photo, F.from_user.id == settings.admin_id)
async def admin_photo_file_id(message: Message):
    file_id = message.photo[-1].file_id

    await message.answer(
        "🖼 <b>file_id این عکس:</b>\n\n"
        f"<code>{escape(file_id)}</code>\n\n"
        "برای بنر خوش‌آمدگویی، این را در فایل env به‌شکل "
        "<code>WELCOME_IMAGE=...</code> بگذار و ربات را دوباره اجرا کن.",
        parse_mode="HTML",
    )