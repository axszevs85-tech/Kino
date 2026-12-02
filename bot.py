import os, sqlite3, logging, asyncio
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M, Update
from telegram.constants import ChatMemberStatus as CMS
from telegram.error import Forbidden, TelegramError
from telegram.ext import (Application, CommandHandler, CallbackQueryHandler,
                          MessageHandler, ContextTypes, filters)

logging.basicConfig(level=logging.INFO)
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
# Majburiy obuna kanallari, vergul bilan: @kanal1,@kanal2 (bot shu kanallarda admin bo'lishi kerak)
CHANNELS = [c.strip() for c in os.getenv("CHANNELS", "").split(",") if c.strip()]

db = sqlite3.connect("kino.db", check_same_thread=False)
db.executescript("""
CREATE TABLE IF NOT EXISTS movies(
  code TEXT PRIMARY KEY, title TEXT, file_id TEXT, views INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, joined INTEGER DEFAULT (strftime('%s','now')));
""")
db.commit()


def is_admin(uid):
    return uid == ADMIN_ID


def register(uid):
    db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
    db.commit()


async def missing_channels(bot, uid):
    """Obuna bo'lmagan kanallar ro'yxati."""
    missing = []
    for ch in CHANNELS:
        try:
            m = await bot.get_chat_member(ch, uid)
            if m.status in (CMS.LEFT, CMS.BANNED):
                missing.append(ch)
        except TelegramError:
            missing.append(ch)
    return missing


def sub_keyboard(missing, code=None):
    rows = [[B(f"📢 {ch}", url=f"https://t.me/{ch.lstrip('@')}")] for ch in missing]
    if code:
        rows.append([B("✅ Tekshirish", callback_data=f"check:{code}")])
    return M(rows)


async def send_movie(bot, chat_id, code):
    row = db.execute("SELECT title,file_id FROM movies WHERE code=?", (code,)).fetchone()
    if not row:
        return await bot.send_message(chat_id, "Bunday kodli kino topilmadi.")
    title, file_id = row
    await bot.send_video(chat_id, file_id, caption=f"🎬 {title}\nKod: {code}")
    db.execute("UPDATE movies SET views=views+1 WHERE code=?", (code,))
    db.commit()


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    register(u.effective_user.id)
    await u.message.reply_text(
        "🎬 Kino botga xush kelibsiz!\nKino kodini yoki nomini yuboring.")


async def text_handler(u: Update, c: ContextTypes.DEFAULT_TYPE):
    uid = u.effective_user.id
    register(uid)
    text = (u.message.text or "").strip()
    if not text:
        return

    missing = await missing_channels(c.bot, uid)
    if missing:
        c.user_data["pending"] = text
        return await u.message.reply_text(
            "Kinoni olish uchun quyidagi kanallarga a'zo bo'ling, so'ng «Tekshirish»ni bosing:",
            reply_markup=sub_keyboard(missing, code=text[:40]))

    exact = db.execute("SELECT code FROM movies WHERE code=?", (text,)).fetchone()
    if exact:
        return await send_movie(c.bot, u.effective_chat.id, text)

    # Nom bo'yicha qidiruv
    rows = db.execute("SELECT code,title FROM movies WHERE title LIKE ? LIMIT 10",
                      (f"%{text}%",)).fetchall()
    if not rows:
        return await u.message.reply_text("Hech narsa topilmadi. Kodni yoki nomini tekshiring.")
    await u.message.reply_text(
        "Topilgan kinolar:",
        reply_markup=M([[B(t, callback_data=f"m:{code}")] for code, t in rows]))


async def buttons(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q = u.callback_query
    await q.answer()
    uid = q.from_user.id
    kind, _, code = q.data.partition(":")

    if kind in ("m", "check"):
        missing = await missing_channels(c.bot, uid)
        if missing:
            return await q.message.reply_text(
                "Hali barcha kanallarga a'zo bo'lmagansiz.",
                reply_markup=sub_keyboard(missing, code=code))
        if kind == "check":
            await q.message.reply_text("✅ Obuna tasdiqlandi.")
        await send_movie(c.bot, q.message.chat_id, code)


async def admin_video(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """Admin video yuboradi, caption: KOD | Nomi"""
    if not is_admin(u.effective_user.id):
        return
    caption = (u.message.caption or "").strip()
    if "|" not in caption:
        return await u.message.reply_text("Caption formati: KOD | Kino nomi")
    code, title = (p.strip() for p in caption.split("|", 1))
    if not code or len(code) > 20:
        return await u.message.reply_text("Kod bo'sh bo'lmasligi va 20 belgidan oshmasligi kerak.")
    db.execute("INSERT OR REPLACE INTO movies(code,title,file_id,views) VALUES(?,?,?,COALESCE((SELECT views FROM movies WHERE code=?),0))",
               (code, title, u.message.video.file_id, code))
    db.commit()
    await u.message.reply_text(f"✅ Saqlandi: {code} — {title}")


async def delmovie(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    if not c.args:
        return await u.message.reply_text("Ishlatish: /delmovie KOD")
    db.execute("DELETE FROM movies WHERE code=?", (c.args[0],))
    db.commit()
    await u.message.reply_text(f"🗑 O'chirildi: {c.args[0]}")


async def stats(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    movies = db.execute("SELECT COUNT(*), COALESCE(SUM(views),0) FROM movies").fetchone()
    top = db.execute("SELECT code,title,views FROM movies ORDER BY views DESC LIMIT 5").fetchall()
    lines = [f"👥 Foydalanuvchilar: {users}", f"🎬 Kinolar: {movies[0]}",
             f"👁 Jami ko'rishlar: {movies[1]}", "", "Top 5:"]
    lines += [f"{i+1}. {t} ({code}) — {v}" for i, (code, t, v) in enumerate(top)]
    await u.message.reply_text("\n".join(lines))


async def broadcast(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    text = " ".join(c.args).strip()
    if not text:
        return await u.message.reply_text("Ishlatish: /broadcast MATN")
    sent = failed = 0
    for (uid,) in db.execute("SELECT user_id FROM users").fetchall():
        try:
            await c.bot.send_message(uid, text)
            sent += 1
        except Forbidden:
            failed += 1
        except TelegramError:
            failed += 1
        await asyncio.sleep(0.05)  # Telegram limitlari uchun
    await u.message.reply_text(f"📣 Yuborildi: {sent}, xato: {failed}")


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("delmovie", delmovie))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("broadcast", broadcast))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(filters.VIDEO, admin_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.run_polling()


if __name__ == "__main__":
    main()
  
