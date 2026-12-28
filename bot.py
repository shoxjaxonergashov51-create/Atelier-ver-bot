import asyncio
import html
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

# ==========================================
# SOZLAMALAR (Hosting Variables / Env orqali)
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()
GROUP_ID_RAW = os.getenv("GROUP_ID", "").strip()

if not BOT_TOKEN or ":" not in BOT_TOKEN:
    raise ValueError("BOT_TOKEN environment variable topilmadi yoki noto'g'ri.")
if not ADMIN_ID_RAW or not GROUP_ID_RAW:
    raise ValueError("ADMIN_ID va GROUP_ID environment variables kiritilishi shart.")

ADMIN_ID = int(ADMIN_ID_RAW)
GROUP_ID = int(GROUP_ID_RAW)
TZ = ZoneInfo("Asia/Tashkent")

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "shop_db.json"

CATEGORIES = {
    "👶 Bolalar kiyimi": ("👶", "Bolalar kiyimi"),
    "👩 Ayollar kiyimi": ("👩", "Ayollar kiyimi"),
    "👨 Erkaklar kiyimi": ("👨", "Erkaklar kiyimi"),
    "👟 Bolalar oyoq kiyimi": ("👟", "Bolalar oyoq kiyimi"),
    "👠 Ayollar oyoq kiyimi": ("👠", "Ayollar oyoq kiyimi"),
    "👞 Erkaklar oyoq kiyimi": ("👞", "Erkaklar oyoq kiyimi"),
}


class AddItem(StatesGroup):
    category = State()
    photos = State()
    name = State()
    variants = State()
    sizes = State()


class SendGroupText(StatesGroup):
    text = State()


class OrderItem(StatesGroup):
    variant = State()
    size = State()
    phone = State()
    note = State()


def load_db() -> dict:
    if not DB_FILE.exists():
        return {"counter": 0, "order_counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}, "orders": []}
    try:
        data = json.loads(DB_FILE.read_text(encoding="utf-8"))
        data.setdefault("counter", 0)
        data.setdefault("order_counter", 0)
        data.setdefault("drafts", [])
        data.setdefault("by_code", {})
        data.setdefault("by_msg_id", {})
        data.setdefault("orders", [])
        return data
    except Exception:
        return {"counter": 0, "order_counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}, "orders": []}


def save_db(data: dict) -> None:
    DB_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def fmt_price(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


def parse_variants(raw: str) -> list[dict]:
    text = (raw or "").strip()
    if not text:
        return []

    parts = [p.strip() for p in re.split(r"[,\n;]+", text) if p.strip()]
    variants = []

    for idx, part in enumerate(parts, start=1):
        match = re.match(r"^(.+?)\s*[-:=–—]\s*(.+)$", part)
        if match:
            label = match.group(1).strip()
            price_digits = re.sub(r"\D", "", match.group(2))
            if price_digits:
                variants.append({"label": label, "price": int(price_digits)})
        else:
            digits = re.sub(r"\D", "", part)
            if digits:
                label = "Standart" if len(parts) == 1 else f"Variant {idx}"
                variants.append({"label": label, "price": int(digits)})

    return variants


def format_variants_text(variants: list[dict]) -> str:
    if not variants:
        return "Ko‘rsatilmagan"
    if len(variants) == 1 and variants[0]["label"].lower() == "standart":
        return fmt_price(variants[0]["price"])
    return "\n".join(f"• {html.escape(v['label'])}: <b>{fmt_price(v['price'])}</b>" for v in variants)


def format_product_card(product: dict, include_reply_hint: bool = False) -> str:
    code = product["code"]
    name = html.escape(product["name"])
    category = html.escape(product.get("category", "Mahsulot"))
    emoji = product.get("category_emoji", "🛍")
    sizes = html.escape(", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan")
    variants_txt = format_variants_text(product.get("variants", []))

    text = (
        f"🏷 Kod: <code>#{code}</code>\n"
        f"{emoji} Turi: <b>{category}</b>\n"
        f"🛍 Nomi: <b>{name}</b>\n"
        f"📏 Razmerlar: <b>{sizes}</b>\n"
        f"💰 Narx / variantlar:\n{variants_txt}"
    )
    if include_reply_hint:
        text += (
            "\n\n❓ <i>Savol bo‘lsa, shu postga Reply qiling, tugmani bosing "
            "yoki bot lichkasiga <code>" + code + "</code> yuboring.</i>"
        )
    return text


def admin_menu() -> ReplyKeyboardMarkup:
    db = load_db()
    draft_count = len(db.get("drafts", []))
    publish_text = f"📤 Guruhga tashlash ({draft_count})" if draft_count else "📤 Guruhga tashlash"
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="➕ Kiyim qo‘shish")],
            [KeyboardButton(text=publish_text)],
            [KeyboardButton(text="📢 Guruhga xabar")],
            [KeyboardButton(text="📦 Qoralamalar"), KeyboardButton(text="🗑 Qoralamani tozalash")],
        ],
        resize_keyboard=True,
    )


def category_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👶 Bolalar kiyimi")],
            [KeyboardButton(text="👩 Ayollar kiyimi")],
            [KeyboardButton(text="👨 Erkaklar kiyimi")],
            [KeyboardButton(text="👟 Bolalar oyoq kiyimi")],
            [KeyboardButton(text="👠 Ayollar oyoq kiyimi")],
            [KeyboardButton(text="👞 Erkaklar oyoq kiyimi")],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def photos_done_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="✅ Rasmlar tugadi")],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Bekor qilish")]],
        resize_keyboard=True,
    )


def phone_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📱 Raqamni yuborish", request_contact=True)],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def note_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⏭ O‘tkazib yuborish")],
            [KeyboardButton(text="❌ Bekor qilish")],
        ],
        resize_keyboard=True,
    )


def product_inline_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💰 Narxlar", callback_data=f"info:prices:{code}"),
                InlineKeyboardButton(text="📏 Razmerlar", callback_data=f"info:sizes:{code}"),
            ]
        ]
    )


def lookup_order_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛒 Buyurtma berish", callback_data=f"order:start:{code}")]
        ]
    )


def admin_order_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Qabul qilindi", callback_data=f"ord:accept:{order_id}"),
                InlineKeyboardButton(text="❌ Bekor qilindi", callback_data=f"ord:cancel:{order_id}"),
            ]
        ]
    )


def answer_question(product: dict, text: str) -> str:
    q = text.lower()
    code = product["code"]
    name = html.escape(product["name"])
    sizes = html.escape(", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan")
    variants_txt = format_variants_text(product.get("variants", []))

    if any(w in q for w in ("narx", "variant", "necha", "qancha", "sum", "so'm", "so‘m", "pul")):
        return f"💰 <b>{name}</b> (<code>#{code}</code>) narxlari:\n{variants_txt}"

    if any(w in q for w in ("razmer", "o'lcham", "o‘lcham", "size", "bormi", "qoldi")):
        return f"📏 <b>{name}</b> (<code>#{code}</code>) razmerlari: <b>{sizes}</b>."

    return format_product_card(product, include_reply_hint=False)


dp = Dispatcher()


@dp.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"Chat ID: <code>{message.chat.id}</code>", parse_mode="HTML")


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    if message.chat.type == "private" and message.from_user and message.from_user.id == ADMIN_ID:
        await message.answer(
            "✨ <b>Admin Panel</b>\n\n"
            "• <b>«➕ Kiyim qo‘shish»</b> — katalogga mahsulot yig‘ish.\n"
            "• <b>«📤 Guruhga tashlash»</b> — qoralamalarni guruhga chiqarish.\n"
            "• <b>«📢 Guruhga xabar»</b> yoki <code>/send matn</code> — buyurgan so‘zingizni guruhga yuborish.",
            reply_markup=admin_menu(),
            parse_mode="HTML",
        )
    else:
        await message.answer(
            "✨ Xush kelibsiz!\n"
            "Guruhdagi mahsulot kodini yuboring (masalan: <code>K001</code>), "
            "men uning rasmlari, turi, variantlari va narxlarini chiqarib beraman.",
            parse_mode="HTML",
        )


@dp.message(F.chat.type == "private", F.text == "❌ Bekor qilish")
async def cancel_state(message: Message, state: FSMContext) -> None:
    await state.clear()
    kb = admin_menu() if (message.from_user and message.from_user.id == ADMIN_ID) else ReplyKeyboardRemove()
    await message.answer("Bekor qilindi.", reply_markup=kb)


# ==========================================
# ADMIN: GURUHGA ERKIN XABAR YUBORISH
# ==========================================
@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, Command("send", "guruh"))
async def cmd_send_to_group(message: Message, bot: Bot) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Foydalanish: <code>/send guruhga yuboriladigan matn</code>", parse_mode="HTML")
        return

    text = parts[1].strip()
    await bot.send_message(chat_id=GROUP_ID, text=text)
    await message.answer("✅ Guruhga yuborildi.", reply_markup=admin_menu())


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "📢 Guruhga xabar")
async def ask_group_text(message: Message, state: FSMContext) -> None:
    await state.set_state(SendGroupText.text)
    await message.answer(
        "✍️ Guruhga yubormoqchi bo‘lgan so‘z yoki matnni yozing:",
        reply_markup=cancel_kb(),
    )


@dp.message(SendGroupText.text, F.text)
async def send_group_text_finish(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip()
    await state.clear()
    if not text:
        await message.answer("Matn bo‘sh bo‘lmasin.", reply_markup=admin_menu())
        return

    await bot.send_message(chat_id=GROUP_ID, text=text)
    await message.answer("✅ Guruhga yuborildi.", reply_markup=admin_menu())


# ==========================================
# ADMIN: MAHSULOT QO'SHISH
# ==========================================
@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "➕ Kiyim qo‘shish")
async def add_item_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AddItem.category)
    await message.answer("Qaysi kategoriyani qo‘shmoqchisiz? Tanlang:", reply_markup=category_kb())


@dp.message(AddItem.category, F.text.in_(CATEGORIES.keys()))
async def add_item_category(message: Message, state: FSMContext) -> None:
    emoji, label = CATEGORIES[message.text]
    await state.update_data(category=label, category_emoji=emoji, photos=[])
    await state.set_state(AddItem.photos)
    await message.answer(
        f"{emoji} <b>{label}</b> tanlandi.\n\n"
        "📸 Endi rasmlarni bitta-bitta yuboring (bir nechta rasm mumkin).\n"
        "Tugagach <b>«✅ Rasmlar tugadi»</b> tugmasini bosing.",
        reply_markup=photos_done_kb(),
        parse_mode="HTML",
    )


@dp.message(AddItem.category)
async def add_item_category_err(message: Message) -> None:
    await message.answer("Iltimos, tugmalardan birini tanlang:", reply_markup=category_kb())


@dp.message(AddItem.photos, F.photo)
async def add_item_photo(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    photos = list(data.get("photos", []))
    file_id = message.photo[-1].file_id
    if file_id not in photos:
        photos.append(file_id)
    await state.update_data(photos=photos)
    await message.answer(
        f"🖼 Rasm qabul qilindi (jami: <b>{len(photos)} ta</b>). Yana yuboring yoki <b>«✅ Rasmlar tugadi»</b> bosing.",
        reply_markup=photos_done_kb(),
        parse_mode="HTML",
    )


@dp.message(AddItem.photos, F.text == "✅ Rasmlar tugadi")
async def add_item_photos_done(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    photos = data.get("photos", [])
    if not photos:
        await message.answer("Kamida 1 ta rasm yuboring.", reply_markup=photos_done_kb())
        return
    await state.set_state(AddItem.name)
    await message.answer("🛍 Mahsulot nomini yozing:", reply_markup=ReplyKeyboardRemove())


@dp.message(AddItem.photos)
async def add_item_photo_err(message: Message) -> None:
    await message.answer("Iltimos, rasm yuboring yoki <b>«✅ Rasmlar tugadi»</b> tugmasini bosing.", parse_mode="HTML")


@dp.message(AddItem.name)
async def add_item_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("Nom kamida 2 ta harf bo‘lsin.")
        return
    await state.update_data(name=name)
    await state.set_state(AddItem.variants)
    await message.answer(
        "💰 Variant va narxlarni yozing (vergul bilan).\n"
        "Masalan:\n"
        "<code>S/M - 220000, L/XL - 250000, Maxsus - 290000</code>\n"
        "Yoki bitta narx: <code>250000</code>",
        parse_mode="HTML",
    )


@dp.message(AddItem.variants)
async def add_item_variants(message: Message, state: FSMContext) -> None:
    variants = parse_variants(message.text or "")
    if not variants:
        await message.answer("Kamida bitta narx kiriting (masalan: <code>S/M - 220000, L/XL - 250000</code>).", parse_mode="HTML")
        return
    await state.update_data(variants=variants)
    await state.set_state(AddItem.sizes)
    await message.answer("📏 Razmerlarni vergul bilan yozing (masalan: <code>S, M, L, XL</code> yoki <code>38, 39, 40</code>):", parse_mode="HTML")


@dp.message(AddItem.sizes)
async def add_item_sizes(message: Message, state: FSMContext) -> None:
    sizes = [s.strip().upper() for s in (message.text or "").split(",") if s.
