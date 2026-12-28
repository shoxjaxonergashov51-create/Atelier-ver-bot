import asyncio
import json
import logging
import os
import re
from pathlib import Path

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


def load_db() -> dict:
    if not DB_FILE.exists():
        return {"counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}}
    try:
        data = json.loads(DB_FILE.read_text(encoding="utf-8"))
        data.setdefault("counter", 0)
        data.setdefault("drafts", [])
        data.setdefault("by_code", {})
        data.setdefault("by_msg_id", {})
        return data
    except Exception:
        return {"counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}}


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
    return "\n".join(f"• {v['label']}: <b>{fmt_price(v['price'])}</b>" for v in variants)


def format_product_card(product: dict, include_reply_hint: bool = False) -> str:
    code = product["code"]
    name = product["name"]
    category = product.get("category", "Mahsulot")
    emoji = product.get("category_emoji", "🛍")
    sizes = ", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan"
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


def product_inline_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💰 Narxlar", callback_data=f"info:prices:{code}"),
                InlineKeyboardButton(text="📏 Razmerlar", callback_data=f"info:sizes:{code}"),
            ]
        ]
    )


def answer_question(product: dict, text: str) -> str:
    q = text.lower()
    code = product["code"]
    name = product["name"]
    sizes = ", ".join(product.get("sizes", [])) or "Ko‘rsatilmagan"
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
            "1. <b>«➕ Kiyim qo‘shish»</b> orqali kategoriya, 1 yoki bir nechta rasm, variant va narxlarni yig‘ing.\n"
            "2. <b>«📤 Guruhga tashlash»</b> tugmasini bossangiz, hammasi kodi bilan guruhga yuboriladi.",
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


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "➕ Kiyim qo‘shish")
async def add_item_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AddItem.category)
    await message.answer(
        "Qaysi kategoriyani qo‘shmoqchisiz? Tanlang:",
        reply_markup=category_kb(),
    )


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
        f"✅ <b>{item['name']}</b> (<code>#{code}</code>) qoralamaga qo‘shildi!\n"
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
        lines.append(f"{i}. <code>#{d['code']}</code> {emoji} [{cat}] <b>{d['name']}</b> ({p_cnt} rasm) — {v_short}")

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

    sent_count = 0
    for item in drafts:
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
                text=f"🏷 Kod: <code>#{item['code']}</code> — {item.get('category_emoji', '🛍')} <b>{item['name']}</b>",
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
    elif photos:
        await message.answer_photo(photo=photos[0], caption=caption, parse_mode="HTML")
    else:
        await message.answer(caption, parse_mode="HTML")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Bot ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
