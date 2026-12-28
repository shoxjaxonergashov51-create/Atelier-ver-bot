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

CATEGORIES = [
    {"id": "kids_clothes", "label": "👶 Bolalar kiyimi", "desc": "Sifatli va qulay"},
    {"id": "womens_clothes", "label": "👩 Ayollar kiyimi", "desc": "So‘nggi urfdagi liboslar"},
    {"id": "mens_clothes", "label": "👨 Erkaklar kiyimi", "desc": "Klassik va zamonaviy"},
    {"id": "kids_shoes", "label": "👟 Bolalar oyoq kiyimi", "desc": "Yumshoq va baquvvat"},
    {"id": "womens_shoes", "label": "👠 Ayollar oyoq kiyimi", "desc": "Nafis did egalari uchun"},
    {"id": "mens_shoes", "label": "👞 Erkaklar oyoq kiyimi", "desc": "Mustahkam va qulay"},
]


class AddItem(StatesGroup):
    category = State()
    photos = State()
    name = State()
    variants = State()
    sizes = State()


class SendGroupText(StatesGroup):
    text = State()


class OrderItem(StatesGroup):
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
    return "\n".join(f"• <b>{html.escape(v['label'])}</b>: {fmt_price(v['price'])}" for v in variants)


def format_group_product_card(product: dict) -> str:
    code = product["code"]
    name = html.escape(product["name"])
    category = html.escape(product.get("category", "Mahsulot"))
    emoji = product.get("category_emoji", "🛍")
    sizes = html.escape(", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan")
    variants_txt = format_variants_text(product.get("variants", []))

    return (
        f"🌟 <b>YANGI MAHSULOT</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 Kod: <code>#{code}</code>\n"
        f"{emoji} Kategoriya: <b>{category}</b>\n"
        f"🛍 Nomi: <b>{name}</b>\n"
        f"📏 Razmerlar: <i>{sizes}</i>\n\n"
        f"💰 <b>Narxlar / Variantlar:</b>\n{variants_txt}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🛒 <i>Buyurtma berish yoki savol yozish uchun pastdagi tugmalardan foydalaning.</i>"
    )


def format_private_product_card(product: dict) -> str:
    code = product["code"]
    name = html.escape(product["name"])
    category = html.escape(product.get("category", "Mahsulot"))
    emoji = product.get("category_emoji", "🛍")
    sizes = html.escape(", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan")
    variants_txt = format_variants_text(product.get("variants", []))

    return (
        f"🏷 Kod: <code>#{code}</code>\n"
        f"{emoji} Turi: <b>{category}</b>\n"
        f"🛍 Nomi: <b>{name}</b>\n"
        f"📏 Razmerlar: <b>{sizes}</b>\n"
        f"💰 Narx / variantlar:\n{variants_txt}"
    )


def customer_main_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛍 Katalog"), KeyboardButton(text="🛒 Savatcha")],
            [KeyboardButton(text="📦 Buyurtmalarim"), KeyboardButton(text="ℹ️ Biz haqimizda")],
        ],
        resize_keyboard=True,
    )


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


def category_admin_kb() -> ReplyKeyboardMarkup:
    kb_data = [[KeyboardButton(text=c["label"])] for c in CATEGORIES]
    kb_data.append([KeyboardButton(text="❌ Bekor qilish")])
    return ReplyKeyboardMarkup(keyboard=kb_data, resize_keyboard=True)


# JOSHIBALI 2 TALIK KATEGORIYALAR MENYUSI (INLINE)
def catalog_inline_kb() -> InlineKeyboardMarkup:
    buttons = []
    for c in CATEGORIES:
        buttons.append(InlineKeyboardButton(text=c["label"], callback_data=f"cat:{c['label']}"))

    # Tugmalarni 2 ta qilib qatordam joylaymiz
    rows = []
    for i in range(0, len(buttons), 2):
        row = buttons[i : i + 2]
        rows.append(row)

    return InlineKeyboardMarkup(inline_keyboard=rows)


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


def item_detail_inline_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Savatga qo‘shish", callback_data=f"cart:add:{code}")],
            [
                InlineKeyboardButton(text="💰 Narxlar", callback_data=f"info:prices:{code}"),
                InlineKeyboardButton(text="📏 Razmerlar", callback_data=f"info:sizes:{code}"),
            ]
        ]
    )


def admin_order_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Qabul qilindi", callback_data=f"ord:accept:{order_id}"),
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"ord:cancel:{order_id}"),
            ]
        ]
    )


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
            "✨ <b>Xush kelibsiz!</b>\n\n"
            "👔 <b>Shox Store</b> — Sifatli kiyimlar va oyoq kiyimlar do‘koni.\n"
            "Sizga eng sara modellarni yetkazib beramiz.\n\n"
            "Salom, sizga qaysi kategoriya bo‘yicha mahsulotlar kerak?",
            reply_markup=customer_main_kb(),
            parse_mode="HTML",
        )
        await show_catalog_categories_msg(message)


@dp.message(F.chat.type == "private", F.text == "❌ Bekor qilish")
async def cancel_state(message: Message, state: FSMContext) -> None:
    await state.clear()
    kb = admin_menu() if (message.from_user and message.from_user.id == ADMIN_ID) else customer_main_kb()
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
    await message.answer("Qaysi kategoriyani qo‘shmoqchisiz? Tanlang:", reply_markup=category_admin_kb())


@dp.message(AddItem.category)
async def add_item_category(message: Message, state: FSMContext) -> None:
    chosen_label = message.text
    if chosen_label not in [c["label"] for c in CATEGORIES]:
        await message.answer("Iltimos, pastdagi tugmalardan tanlang:", reply_markup=category_admin_kb())
        return

    emoji = chosen_label.split(" ", 1)[0]
    await state.update_data(category=chosen_label, category_emoji=emoji, photos=[])
    await state.set_state(AddItem.photos)
    await message.answer(
        f"{chosen_label} tanlandi.\n\n"
        "📸 Endi rasm(lar)ini yuboring (bir nechta rasm yuborishingiz mumkin).\n"
        "Tugagach <b>«✅ Rasmlar tugadi»</b> tugmasini bosing.",
        reply_markup=photos_done_kb(),
        parse_mode="HTML",
    )


@dp.message(AddItem.photos, F.photo)
async def add_item_photo(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    photos = list(data.get("photos", []))
    file_id = message.photo[-1].file_id
    if file_id not in photos:
        photos.append(file_id)
    await state.update_data(photos=photos)
    await message.answer(
        f"🖼 Rasm qabul qilindi (jami: <b>{len(photos)} ta</b>).\nYana yuboring yoki tugmani bosing.",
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
        "💰 Variant va narxlarni yozing (vergul bilan).\n\n"
        "Masalan:\n"
        "<code>S/M - 290000, L/XL - 310000</code>\n"
        "yoki bitta narx:\n"
        "<code>250000</code>",
        parse_mode="HTML",
    )


@dp.message(AddItem.variants)
async def add_item_variants(message: Message, state: FSMContext) -> None:
    variants = parse_variants(message.text or "")
    if not variants:
        await message.answer("Noto‘g‘ri format. Kamida bitta narx yozing (masalan: <code>250000</code>).", parse_mode="HTML")
        return
    await state.update_data(variants=variants)
    await state.set_state(AddItem.sizes)
    await message.answer("📏 Razmerlarni vergul bilan yozing (masalan: <code>S, M, L, XL</code>):", parse_mode="HTML")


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
        f"✅ <b>{html.escape(item['name'])}</b> (<code>#{code}</code>) qoralamaga qo‘shildi!\n\n"
        f"Turi: {item['category']}\n"
        f"🖼 Rasmlar: {len(photos)} ta\n"
        f"📏 Razmerlar: {', '.join(item['sizes'])}\n"
        f"💰 Narxlar:\n{format_variants_text(item['variants'])}",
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
        cat = html.escape(d.get("category", "Mahsulot"))
        p_cnt = len(d.get("photos") or ([d["photo"]] if d.get("photo") else []))
        v_short = ", ".join(f"{html.escape(v['label'])}:{fmt_price(v['price'])}" for v in d.get("variants", []))
        lines.append(f"{i}. <code>#{d['code']}</code> {emoji} [{cat}] <b>{html.escape(d['name'])}</b> ({p_cnt} rasm) — {v_short}")

    await message.answer("📦 <b>Guruhga tayyor mahsulotlar:</b>\n\n" + "\n".join(lines), reply_markup=admin_menu(), parse_mode="HTML")


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "🗑 Qoralamani tozalash")
async def clear_drafts(message: Message) -> None:
    db = load_db()
    db["drafts"] = []
    save_db(db)
    await message.answer("🗑 Qoralama tozalandi.", reply_markup=admin_menu())


# JOSHIBALI GURUHGA TASHLASH
@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text.startswith("📤 Guruhga tashlash"))
async def publish_all_to_group(message: Message, bot: Bot) -> None:
    db = load_db()
    drafts = db.get("drafts", [])
    if not drafts:
        await message.answer("Avval <b>«➕ Kiyim qo‘shish»</b> orqali kamida 1 ta mahsulot qo‘shing.", reply_markup=admin_menu(), parse_mode="HTML")
        return

    sent_count = 0
    for item in drafts:
        photos = item.get("photos") or ([item["photo"]] if item.get("photo") else [])
        caption = format_group_product_card(item)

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
                text=f"📌 Kod: <code>#{item['code']}</code> | <b>{html.escape(item['name'])}</b>",
                reply_to_message_id=main_msg.message_id,
                reply_markup=product_inline_kb(item["code"]),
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
                reply_markup=product_inline_kb(item["code"]),
                parse_mode="HTML",
            )
            db["by_msg_id"][str(sent.message_id)] = item["code"]

        db["by_code"][item["code"]] = item
        sent_count += 1
        await asyncio.sleep(0.5)

    db["drafts"] = []
    save_db(db)
    await message.answer(
        f"✅ <b>{sent_count} ta mahsulot</b> guruhga muvaffaqiyatli tashlandi!",
        reply_markup=admin_menu(),
        parse_mode="HTML",
    )


# ==========================================
# INLINE TUGMALAR
# ==========================================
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
        await call.answer(f"Narxlar: {txt[:100]}", show_alert=True)
    else:
        await call.answer(f"Razmerlar: {', '.join(item.get('sizes', []))}", show_alert=True)


# ==========================================
# MIJOZ: KATALOG 2 TALIK YANI CHISTO
# ==========================================
@dp.message(F.chat.type == "private", F.text == "🛍 Katalog")
async def show_catalog_categories_msg(message: Message) -> None:
    await message.answer(
        "✨ <b>Shox Store Catalog</b>\n\n"
        "Har bir mahsulot sifat va uslub uyg‘unligi. "
        "O‘zingizga mos bo‘limni tanlang:\n\n"
        "👇 <i>Pastdagi tugmalardan foydalaning:</i>",
        reply_markup=catalog_inline_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("cat:"))
async def show_category_items(call: CallbackQuery) -> None:
    chosen_cat = call.data.split(":", 1)[1]
    db = load_db()
    items = [d for d in db.get("by_code", {}).values() if d.get("category") == chosen_cat]

    if not items:
        await call.answer(f"Ushbu bo‘limda hali mahsulotlar qo‘shilmagan.", show_alert=True)
        return

    await call.message.answer(f"📦 <b>{chosen_cat} bo‘limi</b>", parse_mode="HTML")

    for item in items:
        code = item["code"]
        text = format_private_product_card(item)
        photos = item.get("photos") or ([item["photo"]] if item.get("photo") else [])

        if len(photos) > 1:
            media = [
                InputMediaPhoto(
                    media=file_id,
                    caption=text if idx == 0 else None,
                    parse_mode="HTML" if idx == 0 else None,
                )
                for idx, file_id in enumerate(photos)
            ]
            await call.message.answer_media_group(media=media)
            await call.message.answer(
                f"🏷 Kod: <code>#{code}</code>",
                reply_markup=item_detail_inline_kb(code),
                parse_mode="HTML",
            )
        elif photos:
            await call.message.answer_photo(
                photo=photos[0],
                caption=text,
                reply_markup=item_detail_inline_kb(code),
                parse_mode="HTML",
            )
        else:
            await call.message.answer(
                text,
                reply_markup=item_detail_inline_kb(code),
                parse_mode="HTML",
            )

    await call.answer()


@dp.callback_query(F.data.startswith("cart:add:"))
async def add_to_cart_flow(call: CallbackQuery, state: FSMContext) -> None:
    code = call.data.split(":", 2)[2]
    db = load_db()
    product = db["by_code"].get(code)
    if not product:
        await call.answer("Mahsulot topilmadi.", show_alert=True)
        return

    user_id = call.from_user.id
    variants = product.get("variants") or [{"label": "Standart", "price": 0}]
    sizes = product.get("sizes") or ["Standart"]

    await state.set_state(OrderItem.phone)
    await state.update_data(
        code=code,
        variant_label=variants[0]["label"],
        variant_price=variants[0]["price"],
        size=sizes[0],
    )

    await call.message.answer(
        f"✅ <b>{html.escape(product['name'])}</b> (<code>#{code}</code>) tanlandi.\n\n"
        "📱 Buyurtmani qabul qilishimiz uchun telefon raqamingizni yuboring:",
        reply_markup=phone_kb(),
        parse_mode="HTML",
    )
    await call.answer()


@dp.message(OrderItem.phone, F.contact)
async def order_phone_contact(message: Message, state: FSMContext) -> None:
    phone = message.contact.phone_number if message.contact else ""
    await state.update_data(phone=phone)
    await state.set_state(OrderItem.note)
    await message.answer(
        "📍 Yetkazib berish manzili yoki izoh yozing:\n"
        "(agar shart bo‘lmasa, <b>«⏭ O‘tkazib yuborish»</b> tugmasini bosing)",
        reply_markup=note_kb(),
        parse_mode="HTML",
    )


@dp.message(OrderItem.phone, F.text)
async def order_phone_text(message: Message, state: FSMContext) -> None:
    phone = (message.text or "").strip()
    if len(re.sub(r"\D", "", phone)) < 7:
        await message.answer("Iltimos, to‘g‘ri telefon raqam kiriting (masalan: +998901234567).", reply_markup=phone_kb())
        return
    await state.update_data(phone=phone)
    await state.set_state(OrderItem.note)
    await message.answer(
        "📍 Yetkazib berish manzili yoki izoh yozing:",
        reply_markup=note_kb(),
        parse_mode="HTML",
    )


@dp.message(OrderItem.note, F.text)
async def order_finish(message: Message, state: FSMContext, bot: Bot) -> None:
    raw_note = (message.text or "").strip()
    note = "Ko‘rsatilmagan" if raw_note == "⏭ O‘tkazib yuborish" else raw_note

    data = await state.get_data()
    await state.clear()

    db = load_db()
    code = data.get("code", "")
    product = db["by_code"].get(code)
    if not product:
        await message.answer("Xatolik yuz berdi. Iltimos, yana urinib ko‘ring.", reply_markup=customer_main_kb())
        return

    db["order_counter"] += 1
    order_id = db["order_counter"]
    user = message.from_user
    created_at = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")

    order_record = {
        "id": order_id,
        "code": code,
        "product_name": product["name"],
        "category": product.get("category", "Mahsulot"),
        "variant_label": data.get("variant_label", "Standart"),
        "variant_price": data.get("variant_price", 0),
        "size": data.get("size", "-"),
        "phone": data.get("phone", "-"),
        "note": note,
        "user_id": user.id if user else 0,
        "username": user.username if user else "",
        "full_name": user.full_name if user else "",
        "status": "new",
        "created_at": created_at,
    }
    db["orders"].append(order_record)
    save_db(db)

    user_link = (
        f"<a href='tg://user?id={user.id}'>{html.escape(user.full_name)}</a>"
        if user
        else "Noma’lum"
    )

    admin_text = (
        f"🆕 <b>YANGI BUYURTMA #{order_id}</b>\n"
        f"🕒 Sana: <code>{created_at}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 Kod: <code>#{code}</code>\n"
        f"🛍 Mahsulot: <b>{html.escape(product['name'])}</b>\n"
        f"💰 Variant: <b>{html.escape(order_record['variant_label'])}</b> — <b>{fmt_price(order_record['variant_price'])}</b>\n"
        f"📏 Razmer: {html.escape(order_record['size'])}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 Buyurtmachi: {user_link}\n"
        f"📱 Telefon: <code>{html.escape(order_record['phone'])}</code>\n"
        f"📍 Manzil: {html.escape(order_record['note'])}"
    )

    try:
        await bot.send_message(
            chat_id=ADMIN_ID,
            text=admin_text,
            reply_markup=admin_order_kb(order_id),
            parse_mode="HTML",
        )
    except Exception as exc:
        logging.warning("Adminga buyurtma yuborishda xato: %s", exc)

    await message.answer(
        f"🎉 <b>Buyurtmangiz qabul qilindi!</b>\n\n"
        f"Kod: <code>#{code}</code>\n"
        f"Raqamingiz: <code>{html.escape(order_record['phone'])}</code>\n\n"
        f"Menejerimiz qisqa vaqt ichida siz bilan bog‘lanadi.",
        reply_markup=customer_main_kb(),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("ord:"))
async def admin_order_status(call: CallbackQuery) -> None:
    if not call.from_user or call.from_user.id != ADMIN_ID:
        await call.answer("Faqat admin uchun.", show_alert=True)
        return

    _, action, order_id_str = call.data.split(":", 2)
    order_id = int(order_id_str)
    status_label = "✅ Qabul qilindi" if action == "accept" else "❌ Bekor qilindi"

    db = load_db()
    for o in db.get("orders", []):
        if o.get("id") == order_id:
            o["status"] = action
            break
    save_db(db)

    base_text = call.message.html_text if call.message else f"Buyurtma #{order_id}"
    updated_text = f"{base_text}\n\n<b>Holati:</b> {status_label}"
    if call.message:
        await call.message.edit_text(updated_text, parse_mode="HTML")
    await call.answer(status_label)


@dp.message(F.chat.type == "private", F.text == "🛒 Savatcha")
async def show_cart(message: Message) -> None:
    await message.answer("Savat hozircha bo‘sh. Katalogdan mahsulot tanlashingiz mumkin.", reply_markup=customer_main_kb())


@dp.message(F.chat.type == "private", F.text == "📦 Buyurtmalarim")
async def show_my_orders(message: Message) -> None:
    db = load_db()
    user_id = message.from_user.id
    user_orders = [o for o in db.get("orders", []) if o.get("user_id") == user_id]

    if not user_orders:
        await message.answer("Sizda hali buyurtmalar yo‘q.", reply_markup=customer_main_kb())
        return

    lines = ["<b>So‘nggi buyurtmalaringiz:</b>\n"]
    for o in user_orders[-5:]:
        status = "🟢 Qabul qilingan" if o.get("status") == "accept" else ("🔴 Bekor qilingan" if o.get("status") == "cancel" else "⏳ Ko‘rib chiqilmoqda")
        lines.append(f"• Buyurtma #{o['id']}: <b>{html.escape(o['product_name'])}</b> ({fmt_price(o['variant_price'])}) — <b>{status}</b>")

    await message.answer("\n".join(lines), reply_markup=customer_main_kb(), parse_mode="HTML")


@dp.message(F.chat.type == "private", F.text == "ℹ️ Biz haqimizda")
async def show_about(message: Message) -> None:
    await message.answer(
        "✨ <b>Shox Store</b> — Sifatli kiyimlar va oyoq kiyimlar do‘koni.\n\n"
        "Doimiy yangilanib turuvchi kolleksiya va mijozlar uchun qulaylik.",
        reply_markup=customer_main_kb(),
        parse_mode="HTML",
    )


# ==========================================
# LICHKADA KOD ORQALI QIDIRUV (Fallback)
# ==========================================
@dp.message(F.chat.type == "private", F.text)
async def private_user_lookup(message: Message) -> None:
    if message.from_user and message.from_user.id == ADMIN_ID:
        return

    raw = (message.text or "").strip().upper()
    match = re.search(r"\bK\d+\b", raw)
    if not match:
        await message.answer(
            "Menyudan tanlang yoki mahsulot kodini yuboring (masalan: <code>K001</code>).",
            reply_markup=customer_main_kb(),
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
    caption = format_private_product_card(product)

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
        await message.answer(
            f"🛒 <b>{html.escape(product['name'])}</b> (<code>#{code}</code>) ni buyurtma qilasizmi?",
            reply_markup=item_detail_inline_kb(code),
            parse_mode="HTML",
        )
    elif photos:
        await message.answer_photo(
            photo=photos[0],
            caption=caption,
            reply_markup=item_detail_inline_kb(code),
            parse_mode="HTML",
        )
    else:
        await message.answer(
            caption,
            reply_markup=item_detail_inline_kb(code),
            parse_mode="HTML",
        )


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Bot ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
