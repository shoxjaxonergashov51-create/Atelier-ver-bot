import asyncio
import html
import io
import logging
import os
import re
import sqlite3
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from PIL import Image

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN or ":" not in BOT_TOKEN:
    raise ValueError("BOT_TOKEN environment variable topilmadi!")

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = Path(os.getenv("DB_PATH", str(BASE_DIR / "products.db")))
HASH_THRESHOLD = 10  # 0 = aynan bir xil, 8-12 = siqilgan/o'xshash rasm


# ==========================================
# VIZUAL HASH (dHash)
# ==========================================
def compute_dhash(image_bytes: bytes, hash_size: int = 8) -> int:
    with Image.open(io.BytesIO(image_bytes)) as img:
        gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = list(gray.getdata())

    bits = 0
    row_len = hash_size + 1
    for r in range(hash_size):
        offset = r * row_len
        for c in range(hash_size):
            bits = (bits << 1) | (1 if pixels[offset + c] > pixels[offset + c + 1] else 0)
    return bits


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


async def download_photo_dhash(bot: Bot, file_id: str) -> str | None:
    try:
        tg_file = await bot.get_file(file_id)
        buf = io.BytesIO()
        await bot.download_file(tg_file.file_path, destination=buf)
        dhash_val = compute_dhash(buf.getvalue())
        return str(dhash_val)
    except Exception as exc:
        logging.warning("dHash hisoblashda xato: %s", exc)
        return None


# ==========================================
# SQLITE BAZA
# ==========================================
def init_db() -> None:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            message_id INTEGER,
            name TEXT,
            price TEXT,
            sizes TEXT,
            raw_text TEXT,
            photo_id TEXT,
            photo_dhash TEXT,
            UNIQUE(chat_id, message_id)
        )
        """
    )
    cols = {r[1] for r in cur.execute("PRAGMA table_info(products)").fetchall()}
    if "photo_dhash" not in cols:
        cur.execute("ALTER TABLE products ADD COLUMN photo_dhash TEXT")
    conn.commit()
    conn.close()


def save_product(
    chat_id: int,
    message_id: int,
    name: str,
    price: str,
    sizes: str,
    raw_text: str,
    photo_id: str | None = None,
    photo_dhash: str | None = None,
) -> None:
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR REPLACE INTO products
        (chat_id, message_id, name, price, sizes, raw_text, photo_id, photo_dhash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (chat_id, message_id, name, price, sizes, raw_text, photo_id, photo_dhash),
    )
    conn.commit()
    conn.close()


def get_product_by_msg(chat_id: int, message_id: int) -> dict | None:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    row = cur.execute(
        "SELECT * FROM products WHERE chat_id = ? AND message_id = ?",
        (chat_id, message_id),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def find_product_by_dhash(query_dhash: str, chat_id: int | None = None) -> tuple[dict, int] | None:
    q_val = int(query_dhash)
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    if chat_id is not None:
        rows = cur.execute(
            "SELECT * FROM products WHERE chat_id = ? AND photo_dhash IS NOT NULL ORDER BY id DESC LIMIT 5000",
            (chat_id,),
        ).fetchall()
    else:
        rows = cur.execute(
            "SELECT * FROM products WHERE photo_dhash IS NOT NULL ORDER BY id DESC LIMIT 5000"
        ).fetchall()
    conn.close()

    best_row = None
    best_dist = 999
    for r in rows:
        try:
            dist = hamming_distance(q_val, int(r["photo_dhash"]))
        except (TypeError, ValueError):
            continue
        if dist < best_dist:
            best_dist = dist
            best_row = dict(r)

    if best_row is not None and best_dist <= HASH_THRESHOLD:
        return best_row, best_dist
    return None


def search_products(query: str, chat_id: int | None = None, limit: int = 5) -> list[dict]:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    like_q = f"%{query.strip()}%"
    if chat_id:
        rows = cur.execute(
            """
            SELECT * FROM products
            WHERE chat_id = ? AND (name LIKE ? OR raw_text LIKE ?)
            ORDER BY id DESC LIMIT ?
            """,
            (chat_id, like_q, like_q, limit),
        ).fetchall()
    else:
        rows = cur.execute(
            """
            SELECT * FROM products
            WHERE name LIKE ? OR raw_text LIKE ?
            ORDER BY id DESC LIMIT ?
            """,
            (like_q, like_q, limit),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ==========================================
# MATN TAHLILI
# ==========================================
def parse_product_text(text: str) -> dict | None:
    if not text or len(text.strip()) < 3:
        return None

    price_match = re.search(
        r"(\d[\d\s.,]{1,12}\s*(?:so'?m|sum|ming|₽|\$|usd|uzs)?)",
        text.lower(),
        re.IGNORECASE,
    )
    price = "Ko‘rsatilmagan"
    if price_match:
        raw_p = price_match.group(1).strip()
        digits_only = re.sub(r"\D", "", raw_p)
        if len(digits_only) >= 3 or any(w in raw_p for w in ["so'm", "som", "sum", "ming", "$"]):
            price = raw_p

    size_match = re.search(
        r"(?:razmer(?:lari|i)?|o['’`]?lcham(?:lari|i)?|size|размер)\s*[:\-–—]?\s*([^\n]+)",
        text,
        re.IGNORECASE,
    )
    if size_match:
        sizes = size_match.group(1).strip()
    else:
        letters = re.findall(r"\b(?:XXS|XS|S|M|L|XL|XXL|2XL|3XL|4XL|5XL)\b", text.upper())
        sizes = ", ".join(dict.fromkeys(letters)) if letters else "Ko‘rsatilmagan"

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    name = lines[0][:80] if lines else "Kiyim"

    if price == "Ko‘rsatilmagan" and sizes == "Ko‘rsatilmagan":
        return None
    return {"name": name, "price": price, "sizes": sizes}


def is_price_question(text: str) -> bool:
    t = (text or "").lower()
    keywords = [
        "narx", "qancha", "necha", "nechpul", "nech pul", "razmer",
        "size", "o'lcham", "olcham", "bormi", "цена", "сколько", "размер",
    ]
    return any(k in t for k in keywords)


def format_answer(item: dict, dist: int | None = None) -> str:
    extra = f"\n🔎 Moslik darajasi: <i>{max(0, 100 - dist * 4)}%</i>" if dist is not None else ""
    return (
        f"🛍 <b>{html.escape(item['name'])}</b>\n"
        f"💰 Narxi: <b>{html.escape(item['price'])}</b>\n"
        f"📏 Razmerlar: <b>{html.escape(item['sizes'])}</b>{extra}"
    )


# ==========================================
# HANDLERLAR
# ==========================================
dp = Dispatcher()


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.answer(
        "👋 <b>Salom!</b>\n"
        "Guruhdagi postlardan narx/razmer va rasm barmoq izini (dHash) saqlayman.\n"
        "Mijoz <b>reply qilmasdan</b> rasm tashlasa ham o‘xshash mahsulotni topib javob beraman.",
        parse_mode="HTML",
    )


@dp.message(F.chat.type.in_({"group", "supergroup"}), F.photo)
async def group_photo_handler(message: Message, bot: Bot) -> None:
    photo_id = message.photo[-1].file_id
    caption = (message.caption or "").strip()
    dhash = await download_photo_dhash(bot, photo_id)

    # 1. Agar bu yangi mahsulot posti bo'lsa — saqlaymiz
    parsed = parse_product_text(caption)
    if parsed and not is_price_question(caption):
        save_product(
            message.chat.id,
            message.message_id,
            parsed["name"],
            parsed["price"],
            parsed["sizes"],
            caption,
            photo_id=photo_id,
            photo_dhash=dhash,
        )
        return

    # 2. Aks holda mijoz rasm tashlab narx/razmer so'rayotgan bo'lishi mumkin
    if dhash:
        match = find_product_by_dhash(dhash, chat_id=message.chat.id)
        if match:
            item, dist = match
            await message.reply(format_answer(item, dist=dist), parse_mode="HTML")


@dp.message(F.chat.type.in_({"group", "supergroup"}), F.text)
async def group_text_handler(message: Message) -> None:
    text = (message.text or "").strip()
    if not text:
        return

    if message.reply_to_message and is_price_question(text):
        item = get_product_by_msg(message.chat.id, message.reply_to_message.message_id)
        if item:
            await message.reply(format_answer(item), parse_mode="HTML")
            return

    if is_price_question(text):
        clean_q = re.sub(
            r"\b(narxi|narx|qancha|necha|nechpul|nech|pul|razmeri|razmer|bormi|kerak|shu|bu|цена|сколько)\b",
            "",
            text.lower(),
        )
        clean_q = re.sub(r"[?!.,]", " ", clean_q).strip()
        if len(clean_q) >= 3:
            results = search_products(clean_q, chat_id=message.chat.id, limit=3)
            if results:
                ans = "\n\n".join(format_answer(r) for r in results)
                await message.reply(f"🔎 <b>Topilgan ma'lumotlar:</b>\n\n{ans}", parse_mode="HTML")


@dp.message(F.chat.type == "private", F.photo)
async def private_photo_search(message: Message, bot: Bot) -> None:
    photo_id = message.photo[-1].file_id
    dhash = await download_photo_dhash(bot, photo_id)
    if not dhash:
        await message.answer("Rasmni o‘qib bo‘lmadi, qayta yuboring.")
        return

    match = find_product_by_dhash(dhash)
    if not match:
        await message.answer("😔 Ushbu rasmga mos mahsulot bazadan topilmadi.")
        return

    item, dist = match
    caption = format_answer(item, dist=dist)
    if item.get("photo_id"):
        await message.answer_photo(photo=item["photo_id"], caption=caption, parse_mode="HTML")
    else:
        await message.answer(caption, parse_mode="HTML")


@dp.message(F.chat.type == "private", F.text)
async def private_text_search(message: Message) -> None:
    query = message.text.strip()
    if len(query) < 2:
        return
    results = search_products(query, limit=5)
    if not results:
        await message.answer("😔 Bunday nomdagi mahsulot topilmadi.")
        return

    for item in results:
        caption = format_answer(item)
        if item.get("photo_id"):
            await message.answer_photo(photo=item["photo_id"], caption=caption, parse_mode="HTML")
        else:
            await message.answer(caption, parse_mode="HTML")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    init_db()
    bot = Bot(token=BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Rasm bo'yicha qidiruvli bot ishga tushdi!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
