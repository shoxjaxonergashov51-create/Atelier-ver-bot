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
from aiogram.filters import Command, CommandObject, CommandStart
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
# Railway volume ulangan bo'lsa, ma'lumotlar o'sha yerda saqlanadi (deployda o'chmaydi)
DATA_DIR = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or BASE_DIR)
DB_FILE = DATA_DIR / "shop_db.json"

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
            [KeyboardButton(text="📢 Guruhga xabar"), KeyboardButton(text="📋 Buyurtmalar")],
            [KeyboardButton(text="📦 Qoralamalar"), KeyboardButton(text="🗑 Qoralamani tozalash")],
        ],
        resize_keyboard=True,
    )


def user_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🛒 Buyurtma berish")]],
        resize_keyboard=True,
    )


def choice_kb(options: list[str]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=o)] for o in options]
    rows.append([KeyboardButton(text="❌ Bekor qilish")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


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


def product_inline_kb(code: str, bot_username: str) -> InlineKeyboardMarkup:
    # Guruhdagi tugma botning lichkasini ochadi, buyurtma o'sha yerda to'ldiriladi
    order_url = f"https://t.me/{bot_username}?start=order_{code}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛒 Buyurtma berish", url=order_url)],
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
async def cmd_start(message: Message, state: FSMContext, command: CommandObject) -> None:
    await state.clear()
    args = command.args or ""
    if message.chat.type == "private" and args.startswith("order_"):
        await begin_order(message, state, args.removeprefix("order_"))
        return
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
            reply_markup=user_menu() if message.chat.type == "private" else None,
            parse_mode="HTML",
        )


@dp.message(F.chat.type == "private", F.text == "❌ Bekor qilish")
async def cancel_state(message: Message, state: FSMContext) -> None:
    await state.clear()
    kb = admin_menu() if (message.from_user and message.from_user.id == ADMIN_ID) else user_menu()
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
    if file_id not in photos and len(photos) < 10:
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
    sizes = [s.strip().upper() for s in (message.text or "").split(",") if s.strip()]
    if not sizes:
        await message.answer("Kamida bitta razmer kiriting (masalan: S, M, L).")
        return

    data = await state.get_data()
    await state.clear()

    db = load_db()
    db["counter"] += 1
    code = f"K{db['counter']:03d}"

    photos = data.get("photos", [])
    item = {
        "code": code,
        "category": data.get("category", "Mahsulot"),
        "category_emoji": data.get("category_emoji", "🛍"),
        "photos": photos,
        "photo": photos[0] if photos else "",
        "name": data["name"],
        "variants": data["variants"],
        "sizes": sizes,
    }
    db["drafts"].append(item)
    save_db(db)

    await message.answer(
        f"✅ <b>{html.escape(item['name'])}</b> (<code>#{code}</code>) qoralamaga qo‘shildi!\n"
        f"{item['category_emoji']} Turi: <b>{item['category']}</b>\n"
        f"🖼 Rasmlar: {len(photos)} ta\n"
        f"📏 Razmerlar: {', '.join(item['sizes'])}\n"
        f"💰 Narx / variantlar:\n{format_variants_text(item['variants'])}",
        reply_markup=admin_menu(),
        parse_mode="HTML",
    )


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "📦 Qoralamalar")
async def show_drafts(message: Message) -> None:
    db = load_db()
    drafts = db.get("drafts", [])
    if not drafts:
        await message.answer("Qoralamada hozircha mahsulot yo‘q.", reply_markup=admin_menu())
        return

    lines = []
    for i, d in enumerate(drafts, start=1):
        emoji = d.get("category_emoji", "🛍")
        cat = d.get("category", "Mahsulot")
        p_cnt = len(d.get("photos") or ([d["photo"]] if d.get("photo") else []))
        v_short = ", ".join(f"{v['label']}:{fmt_price(v['price'])}" for v in d.get("variants", []))
        lines.append(f"{i}. <code>#{d['code']}</code> {emoji} [{cat}] <b>{html.escape(d['name'])}</b> ({p_cnt} rasm) — {v_short}")

    await message.answer("📦 <b>Guruhga tayyor mahsulotlar:</b>\n\n" + "\n".join(lines), reply_markup=admin_menu(), parse_mode="HTML")


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "🗑 Qoralamani tozalash")
async def clear_drafts(message: Message) -> None:
    db = load_db()
    db["drafts"] = []
    save_db(db)
    await message.answer("🗑 Qoralama tozalandi.", reply_markup=admin_menu())


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text.startswith("📤 Guruhga tashlash"))
async def publish_all_to_group(message: Message, bot: Bot) -> None:
    db = load_db()
    drafts = db.get("drafts", [])
    if not drafts:
        await message.answer("Avval <b>«➕ Kiyim qo‘shish»</b> orqali kamida 1 ta mahsulot qo‘shing.", reply_markup=admin_menu(), parse_mode="HTML")
        return

    bot_username = (await bot.me()).username
    sent_count = 0
    for item in list(drafts):
        photos = item.get("photos") or ([item["photo"]] if item.get("photo") else [])
        caption = format_product_card(item, include_reply_hint=True)

        if len(photos) > 1:
            media = [
                InputMediaPhoto(
                    media=file_id,
                    caption=caption if idx == 0 else None,
                    parse_mode="HTML" if idx == 0 else None,
                )
                for idx, file_id in enumerate(photos)
            ]
            sent_msgs = await bot.send_media_group(chat_id=GROUP_ID, media=media)
            main_msg = sent_msgs[0]
            info_msg = await bot.send_message(
                chat_id=GROUP_ID,
                text=f"🏷 Kod: <code>#{item['code']}</code> — {item.get('category_emoji', '🛍')} <b>{html.escape(item['name'])}</b>",
                reply_to_message_id=main_msg.message_id,
                reply_markup=product_inline_kb(item["code"], bot_username),
                parse_mode="HTML",
            )
            for m in sent_msgs:
                db["by_msg_id"][str(m.message_id)] = item["code"]
            db["by_msg_id"][str(info_msg.message_id)] = item["code"]
        else:
            photo_id = photos[0]
            sent = await bot.send_photo(
                chat_id=GROUP_ID,
                photo=photo_id,
                caption=caption,
                reply_markup=product_inline_kb(item["code"], bot_username),
                parse_mode="HTML",
            )
            db["by_msg_id"][str(sent.message_id)] = item["code"]

        db["by_code"][item["code"]] = item
        sent_count += 1
        drafts.remove(item)
        save_db(db)
        await asyncio.sleep(0.5)

    await message.answer(
        f"✅ <b>{sent_count} ta mahsulot</b> guruhga muvaffaqiyatli tashlandi!",
        reply_markup=admin_menu(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("info:"))
async def inline_product_info(call: CallbackQuery) -> None:
    _, info_type, code = call.data.split(":", 2)
    db = load_db()
    item = db["by_code"].get(code)
    if not item:
        await call.answer("Ma'lumot topilmadi.", show_alert=True)
        return

    if info_type == "prices":
        txt = ", ".join(f"{v['label']}: {fmt_price(v['price'])}" for v in item.get("variants", []))
        await call.answer(f"Narxlar: {txt}"[:200], show_alert=True)
    else:
        await call.answer(f"Razmerlar: {', '.join(item.get('sizes', []))}"[:200], show_alert=True)


@dp.message(F.chat.id == GROUP_ID, F.reply_to_message, F.text)
async def group_reply_qa(message: Message) -> None:
    if message.from_user and message.from_user.is_bot:
        return

    replied_id = str(message.reply_to_message.message_id)
    db = load_db()
    code = db["by_msg_id"].get(replied_id)
    if not code:
        return

    product = db["by_code"].get(code)
    if not product:
        return

    await message.reply(answer_question(product, message.text or ""), parse_mode="HTML")


# ==========================================
# BUYURTMA BERISH
# ==========================================
def variant_button(variant: dict) -> str:
    return f"{variant['label']} — {fmt_price(variant['price'])}"


async def ask_size(message: Message, state: FSMContext, product: dict) -> None:
    await state.set_state(OrderItem.size)
    await message.answer("📏 Razmerni tanlang:", reply_markup=choice_kb(product["sizes"]))


async def begin_order(message: Message, state: FSMContext, code: str) -> None:
    product = load_db()["by_code"].get(code)
    if not product:
        await message.answer("Mahsulot topilmadi.", reply_markup=user_menu())
        return

    await state.clear()
    await state.update_data(code=code)
    await message.answer(
        f"🛒 <b>{html.escape(product['name'])}</b> (<code>#{code}</code>) buyurtmasi.",
        parse_mode="HTML",
    )
    variants = product["variants"]
    if len(variants) == 1:
        await state.update_data(variant=variants[0])
        await ask_size(message, state, product)
        return
    await state.set_state(OrderItem.variant)
    await message.answer("Variantni tanlang:", reply_markup=choice_kb([variant_button(v) for v in variants]))


@dp.message(F.chat.type == "private", F.text == "🛒 Buyurtma berish")
async def order_by_button(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Buyurtma bermoqchi bo‘lgan mahsulot kodini yuboring (masalan: <code>K001</code>).",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("order:start:"))
async def order_start(call: CallbackQuery, state: FSMContext) -> None:
    await call.answer()
    await begin_order(call.message, state, call.data.split(":", 2)[2])


@dp.message(OrderItem.variant)
async def order_variant(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    product = load_db()["by_code"][data["code"]]
    variant = next((v for v in product["variants"] if variant_button(v) == message.text), None)
    if not variant:
        await message.answer("Iltimos, tugmalardan birini tanlang.")
        return
    await state.update_data(variant=variant)
    await ask_size(message, state, product)


@dp.message(OrderItem.size)
async def order_size(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    product = load_db()["by_code"][data["code"]]
    size = (message.text or "").strip().upper()
    if size not in product["sizes"]:
        await message.answer("Iltimos, tugmalardan birini tanlang.")
        return
    await state.update_data(size=size)
    await state.set_state(OrderItem.phone)
    await message.answer("📱 Telefon raqamingizni yuboring:", reply_markup=phone_kb())


@dp.message(OrderItem.phone)
async def order_phone(message: Message, state: FSMContext) -> None:
    phone = message.contact.phone_number if message.contact else (message.text or "").strip()
    if not 9 <= len(re.sub(r"\D", "", phone)) <= 15:
        await message.answer("Raqam noto‘g‘ri. Masalan: +998901234567", reply_markup=phone_kb())
        return
    await state.update_data(phone=phone)
    await state.set_state(OrderItem.note)
    await message.answer("📝 Izoh yozing (manzil, rang va h.k.) yoki o‘tkazib yuboring:", reply_markup=note_kb())


@dp.message(OrderItem.note, F.text)
async def order_finish(message: Message, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    await state.clear()
    note = "" if message.text == "⏭ O‘tkazib yuborish" else message.text.strip()[:500]

    db = load_db()
    product = db["by_code"][data["code"]]
    db["order_counter"] += 1
    order = {
        "id": db["order_counter"],
        "code": data["code"],
        "name": product["name"],
        "variant": data["variant"],
        "size": data["size"],
        "phone": data["phone"],
        "note": note,
        "user_id": message.from_user.id,
        "user_name": message.from_user.full_name,
        "status": "new",
        "created": datetime.now(TZ).strftime("%d.%m.%Y %H:%M"),
    }
    db["orders"].append(order)
    save_db(db)

    await message.answer(
        f"✅ Buyurtmangiz qabul qilindi! Raqami: <b>№{order['id']}</b>. Tez orada bog‘lanamiz.",
        reply_markup=admin_menu() if order["user_id"] == ADMIN_ID else user_menu(),
        parse_mode="HTML",
    )
    try:
        await bot.send_message(ADMIN_ID, format_order(order), reply_markup=admin_order_kb(order["id"]), parse_mode="HTML")
    except Exception:
        logging.exception("Buyurtma №%s adminga yuborilmadi", order["id"])


def format_order(order: dict) -> str:
    status = {"new": "🆕 Yangi", "accept": "✅ Qabul qilindi", "cancel": "❌ Bekor qilindi"}[order["status"]]
    return (
        f"🛒 <b>Buyurtma №{order['id']}</b> — {status}\n"
        f"🏷 <code>#{order['code']}</code> {html.escape(order['name'])}\n"
        f"💰 {html.escape(variant_button(order['variant']))}\n"
        f"📏 {html.escape(order['size'])}\n"
        f"👤 <a href=\"tg://user?id={order['user_id']}\">{html.escape(order['user_name'])}</a>\n"
        f"📱 {html.escape(order['phone'])}\n"
        f"📝 {html.escape(order['note'] or '—')}\n"
        f"🕒 {order['created']}"
    )


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "📋 Buyurtmalar")
async def show_orders(message: Message) -> None:
    new_orders = [o for o in load_db()["orders"] if o["status"] == "new"]
    if not new_orders:
        await message.answer("Yangi buyurtma yo‘q.", reply_markup=admin_menu())
        return
    for order in new_orders[-20:]:
        await message.answer(format_order(order), reply_markup=admin_order_kb(order["id"]), parse_mode="HTML")


@dp.callback_query(F.data.startswith("ord:"), F.from_user.id == ADMIN_ID)
async def order_decide(call: CallbackQuery, bot: Bot) -> None:
    _, action, order_id = call.data.split(":", 2)
    db = load_db()
    order = next((o for o in db["orders"] if o["id"] == int(order_id)), None)
    if not order or order["status"] != "new":
        await call.answer("Bu buyurtma allaqachon ko‘rib chiqilgan yoki topilmadi.", show_alert=True)
        return

    order["status"] = action
    save_db(db)
    await call.answer("Saqlandi.")
    await call.message.edit_text(format_order(order), parse_mode="HTML")
    verdict = "qabul qilindi ✅" if action == "accept" else "bekor qilindi ❌"
    try:
        await bot.send_message(order["user_id"], f"Buyurtmangiz №{order['id']} {verdict}")
    except Exception:
        logging.exception("Mijozga xabar yuborilmadi (buyurtma №%s)", order["id"])


@dp.message(F.chat.type == "private", F.text)
async def private_user_lookup(message: Message) -> None:
    if message.from_user and message.from_user.id == ADMIN_ID:
        return

    raw = (message.text or "").strip().upper()
    match = re.search(r"\bK\d+\b", raw)
    if not match:
        await message.answer(
            "Mahsulot haqida ma’lumot olish uchun kodini yuboring (masalan: <code>K001</code>).",
            parse_mode="HTML",
        )
        return

    code = match.group(0)
    db = load_db()
    product = db["by_code"].get(code)
    if not product:
        await message.answer(f"<code>#{code}</code> kodli mahsulot topilmadi.", parse_mode="HTML")
        return

    photos = product.get("photos") or ([product["photo"]] if product.get("photo") else [])
    caption = format_product_card(product, include_reply_hint=False)

    if len(photos) > 1:
        media = [
            InputMediaPhoto(
                media=file_id,
                caption=caption if idx == 0 else None,
                parse_mode="HTML" if idx == 0 else None,
            )
            for idx, file_id in enumerate(photos)
        ]
        await message.answer_media_group(media=media)
        await message.answer("Buyurtma berish uchun tugmani bosing:", reply_markup=lookup_order_kb(code))
    elif photos:
        await message.answer_photo(photo=photos[0], caption=caption, reply_markup=lookup_order_kb(code), parse_mode="HTML")
    else:
        await message.answer(caption, reply_markup=lookup_order_kb(code), parse_mode="HTML")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Bot ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
