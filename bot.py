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
# Railway volume ulangan bo'lsa, ma'lumotlar o'sha yerda saqlanadi (deployda o'chmaydi)
DATA_DIR = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or BASE_DIR)
DB_FILE = DATA_DIR / "shop_db.json"


class AddItem(StatesGroup):
    photo = State()
    name = State()
    price = State()
    sizes = State()


def load_db() -> dict:
    if not DB_FILE.exists():
        return {"counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}}
    try:
        return json.loads(DB_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"counter": 0, "drafts": [], "by_code": {}, "by_msg_id": {}}


def save_db(data: dict) -> None:
    DB_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def fmt_price(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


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


def product_inline_kb(code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="💰 Narxi", callback_data=f"info:price:{code}"),
                InlineKeyboardButton(text="📏 Razmerlar", callback_data=f"info:sizes:{code}"),
            ]
        ]
    )


def answer_question(product: dict, text: str) -> str:
    q = text.lower()
    name = product["name"]
    price = fmt_price(product["price"])
    sizes = ", ".join(product["sizes"])

    if any(w in q for w in ("narx", "necha", "qancha", "sum", "so'm", "so‘m", "pul")):
        return f"💰 <b>{name}</b> narxi: <b>{price}</b>."

    if any(w in q for w in ("razmer", "o'lcham", "o‘lcham", "size", "bormi", "qoldi")):
        return f"📏 <b>{name}</b> mavjud razmerlari: <b>{sizes}</b>."

    return (
        f"👗 <b>{name}</b>\n"
        f"💰 Narxi: <b>{price}</b>\n"
        f"📏 Razmerlari: <b>{sizes}</b>"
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
            "1. <b>«➕ Kiyim qo‘shish»</b> orqali mahsulotlarni yig‘ing.\n"
            "2. <b>«📤 Guruhga tashlash»</b> tugmasini bossangiz, hammasi guruhga yuboriladi.",
            reply_markup=admin_menu(),
            parse_mode="HTML",
        )
    else:
        await message.answer("✨ Xush kelibsiz! Guruhdagi kiyimlar haqida ma’lumot olishingiz mumkin.")


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "➕ Kiyim qo‘shish")
async def add_item_start(message: Message, state: FSMContext) -> None:
    await state.set_state(AddItem.photo)
    await message.answer("📸 Kiyim rasmini yuboring:", reply_markup=ReplyKeyboardRemove())


@dp.message(AddItem.photo, F.photo)
async def add_item_photo(message: Message, state: FSMContext) -> None:
    await state.update_data(photo=message.photo[-1].file_id)
    await state.set_state(AddItem.name)
    await message.answer("👗 Kiyim nomini yozing:")


@dp.message(AddItem.photo)
async def add_item_photo_err(message: Message) -> None:
    await message.answer("Iltimos, rasm yuboring.")


@dp.message(AddItem.name)
async def add_item_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("Nom kamida 2 ta harf bo‘lsin.")
        return
    await state.update_data(name=name)
    await state.set_state(AddItem.price)
    await message.answer("💰 Narxini raqamda yozing (masalan: <code>250000</code>):", parse_mode="HTML")


@dp.message(AddItem.price)
async def add_item_price(message: Message, state: FSMContext) -> None:
    digits = re.sub(r"\D", "", message.text or "")
    if not digits:
        await message.answer("Faqat raqam kiriting (masalan: 250000).")
        return
    await state.update_data(price=int(digits))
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

    item = {
        "code": code,
        "photo": data["photo"],
        "name": data["name"],
        "price": data["price"],
        "sizes": sizes,
    }
    db["drafts"].append(item)
    save_db(db)

    await message.answer(
        f"✅ <b>{item['name']}</b> qoralamaga qo‘shildi!\n"
        f"💰 Narxi: {fmt_price(item['price'])}\n"
        f"📏 Razmerlar: {', '.join(item['sizes'])}\n\n"
        f"Yana kiyim qo‘shishingiz yoki <b>«📤 Guruhga tashlash»</b> tugmasini bosishingiz mumkin.",
        reply_markup=admin_menu(),
        parse_mode="HTML",
    )


@dp.message(F.chat.type == "private", F.from_user.id == ADMIN_ID, F.text == "📦 Qoralamalar")
async def show_drafts(message: Message) -> None:
    db = load_db()
    drafts = db.get("drafts", [])
    if not drafts:
        await message.answer("Qoralamada hozircha kiyim yo‘q.", reply_markup=admin_menu())
        return

    lines = [
        f"{i}. <b>{d['name']}</b> — {fmt_price(d['price'])} [{', '.join(d['sizes'])}]"
        for i, d in enumerate(drafts, start=1)
    ]
    await message.answer("📦 <b>Guruhga tayyor kiyimlar:</b>\n\n" + "\n".join(lines), reply_markup=admin_menu(), parse_mode="HTML")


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
        await message.answer("Avval <b>«➕ Kiyim qo‘shish»</b> orqali kamida 1 ta kiyim qo‘shing.", reply_markup=admin_menu(), parse_mode="HTML")
        return

    sent_count = 0
    for item in drafts:
        caption = (
            f"👗 <b>{item['name']}</b> <code>#{item['code']}</code>\n"
            f"💰 Narxi: <b>{fmt_price(item['price'])}</b>\n"
            f"📏 Razmerlar: <b>{', '.join(item['sizes'])}</b>\n\n"
            f"❓ <i>Savol bo‘lsa, shu postga Reply qilib yozing yoki pastdagi tugmalarni bosing.</i>"
        )
        sent = await bot.send_photo(
            chat_id=GROUP_ID,
            photo=item["photo"],
            caption=caption,
            reply_markup=product_inline_kb(item["code"]),
            parse_mode="HTML",
        )
        db["by_code"][item["code"]] = item
        db["by_msg_id"][str(sent.message_id)] = item["code"]
        sent_count += 1
        await asyncio.sleep(0.4)

    db["drafts"] = []
    save_db(db)
    await message.answer(
        f"✅ <b>{sent_count} ta kiyim</b> guruhga muvaffaqiyatli tashlandi!",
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

    if info_type == "price":
        await call.answer(f"Narxi: {fmt_price(item['price'])}", show_alert=True)
    else:
        await call.answer(f"Razmerlar: {', '.join(item['sizes'])}", show_alert=True)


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


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Bot ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
