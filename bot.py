import os, sqlite3, logging, asyncio
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M, Update
from telegram.constants import ChatMemberStatus as CMS
from telegram.error import Forbidden, TelegramError
from telegram.ext import (Application, CommandHandler, CallbackQueryHandler,
                          MessageHandler, ContextTypes, filters)

logging.basicConfig(level=logging.INFO)
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
# Majburiy obuna kanallari, vergul bilan: @kanal1,@kanal2 (bot ularda administrator bo'lishi shart)
CHANNELS = [c.strip() for c in os.getenv("CHANNELS", "").split(",") if c.strip()]

db = sqlite3.connect("kino.db", check_same_thread=False)
db.executescript("""
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS movies(
  code TEXT PRIMARY KEY, title TEXT, file_id TEXT, views INTEGER DEFAULT 0, category_id INTEGER);
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, joined INTEGER DEFAULT (strftime('%s','now')));
""")
# Eski bazada category_id ustuni bo'lmasa, qo'shamiz
if "category_id" not in [r[1] for r in db.execute("PRAGMA table_info(movies)")]:
    db.execute("ALTER TABLE movies ADD COLUMN category_id INTEGER")
db.commit()


def is_admin(uid):
    return uid == ADMIN_ID


def register(uid):
    db.execute("INSERT OR IGNORE INTO users(user_id) VALUES(?)", (uid,))
    db.commit()


# ---------- Obuna ----------

async def missing_channels(bot, uid):
    if is_admin(uid):
        return []
    missing = []
    for ch in CHANNELS:
        try:
            m = await bot.get_chat_member(ch, uid)
            if m.status in (CMS.LEFT, CMS.BANNED):
                missing.append(ch)
        except TelegramError as e:
            logging.error("Kanal tekshiruvida xato %s: %s", ch, e)
            missing.append(ch)
    return missing


def sub_keyboard(missing, code=None):
    rows = [[B(f"📢 {ch}", url=f"https://t.me/{ch.lstrip('@')}")] for ch in missing]
    if code:
        rows.append([B("✅ Tekshirish", callback_data=f"check:{code}")])
    return M(rows)


# ---------- Foydalanuvchi ----------

def user_menu():
    return M([[B("📁 Kategoriyalar", callback_data="cats")]])


async def send_movie(bot, chat_id, code):
    row = db.execute("SELECT title,file_id FROM movies WHERE code=?", (code,)).fetchone()
    if not row:
        return await bot.send_message(chat_id, "Bunday kodli kino topilmadi.")
    title, file_id = row
    await bot.send_video(chat_id, file_id, caption=f"🎬 {title}\nKod: {code}")
    db.execute("UPDATE movies SET views=views+1 WHERE code=?", (code,))
    db.commit()


async def show_categories(msg):
    rows = db.execute("SELECT id,name FROM categories ORDER BY name").fetchall()
    if not rows:
        return await msg.reply_text("Hozircha kategoriya yo'q.")
    await msg.reply_text("📁 Kategoriyani tanlang:",
                         reply_markup=M([[B(n, callback_data=f"cat:{i}")] for i, n in rows]))


async def show_movies(msg, cat_id):
    cat = db.execute("SELECT name FROM categories WHERE id=?", (cat_id,)).fetchone()
    if not cat:
        return await msg.reply_text("Kategoriya topilmadi.")
    rows = db.execute("SELECT code,title FROM movies WHERE category_id=? ORDER BY title LIMIT 50",
                      (cat_id,)).fetchall()
    if not rows:
        return await msg.reply_text(f"📁 {cat[0]}: hozircha kino yo'q.",
                                    reply_markup=M([[B("🔙 Kategoriyalar", callback_data="cats")]]))
    kb = [[B(t, callback_data=f"m:{code}")] for code, t in rows]
    kb.append([B("🔙 Kategoriyalar", callback_data="cats")])
    await msg.reply_text(f"📁 {cat[0]}:", reply_markup=M(kb))


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    register(u.effective_user.id)
    await u.message.reply_text(
        "🎬 Kino botga xush kelibsiz!\nKategoriyalardan tanlang yoki kino kodi yoki nomini yuboring.",
        reply_markup=user_menu())


async def text_handler(u: Update, c: ContextTypes.DEFAULT_TYPE):
    uid = u.effective_user.id
    register(uid)
    text = (u.message.text or "").strip()
    if not text:
        return

    # Admin jarayonida bo'lsa (kategoriya/kino qo'shish)
    if is_admin(uid) and "adm" in c.user_data:
        return await admin_text(u, c, text)

    missing = await missing_channels(c.bot, uid)
    if missing:
        return await u.message.reply_text(
            "Kinoni olish uchun quyidagi kanallarga a'zo bo'ling, so'ng «Tekshirish»ni bosing:",
            reply_markup=sub_keyboard(missing, code=text[:20]))

    exact = db.execute("SELECT code FROM movies WHERE code=?", (text,)).fetchone()
    if exact:
        return await send_movie(c.bot, u.effective_chat.id, text)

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
    kind, _, arg = q.data.partition(":")
    msg = q.message

    if kind == "cats":
        return await show_categories(msg)
    if kind == "cat":
        return await show_movies(msg, int(arg))
    if kind in ("m", "check"):
        missing = await missing_channels(c.bot, uid)
        if missing:
            return await msg.reply_text("Hali barcha kanallarga a'zo bo'lmagansiz.",
                                        reply_markup=sub_keyboard(missing, code=arg))
        if kind == "check":
            await msg.reply_text("✅ Obuna tasdiqlandi.")
            if arg and db.execute("SELECT 1 FROM movies WHERE code=?", (arg,)).fetchone():
                return await send_movie(c.bot, msg.chat_id, arg)
            return await msg.reply_text("Endi kino kodini qayta yuboring.")
        return await send_movie(c.bot, msg.chat_id, arg)

    # Quyidagilar faqat admin uchun
    if not is_admin(uid):
        return
    if kind == "a":
        return await admin_action(q, c, arg)
    if kind == "mvcat":
        return await pick_category(q, c, int(arg))
    if kind == "delcat":
        return await delete_category(q, int(arg))


# ---------- Admin ----------

def admin_menu():
    return M([
        [B("📁 Kategoriya qo'shish", callback_data="a:addcat")],
        [B("🗑 Kategoriya o'chirish", callback_data="a:delcat")],
        [B("🎬 Kino qo'shish", callback_data="a:addmv")],
        [B("🗑 Kino o'chirish", callback_data="a:delmv")],
        [B("📊 Statistika", callback_data="a:stats")],
    ])


def stats_text():
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    movies = db.execute("SELECT COUNT(*), COALESCE(SUM(views),0) FROM movies").fetchone()
    cats = db.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    top = db.execute("SELECT code,title,views FROM movies ORDER BY views DESC LIMIT 5").fetchall()
    lines = [f"👥 Foydalanuvchilar: {users}", f"📁 Kategoriyalar: {cats}",
             f"🎬 Kinolar: {movies[0]}", f"👁 Jami ko'rishlar: {movies[1]}", "", "Top 5:"]
    lines += [f"{i+1}. {t} ({code}) — {v}" for i, (code, t, v) in enumerate(top)]
    return "\n".join(lines)


async def admin_command(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    c.user_data.pop("adm", None)
    await u.message.reply_text("🛠 Admin panel:", reply_markup=admin_menu())


async def cancel(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if is_admin(u.effective_user.id):
        c.user_data.pop("adm", None)
        await u.message.reply_text("Bekor qilindi.", reply_markup=admin_menu())


async def admin_action(q, c, arg):
    msg = q.message
    if arg == "addcat":
        c.user_data["adm"] = {"step": "addcat"}
        return await msg.reply_text("Yangi kategoriya nomini yozing:")
    if arg == "delcat":
        rows = db.execute("SELECT id,name FROM categories ORDER BY name").fetchall()
        if not rows:
            return await msg.reply_text("Kategoriya yo'q.")
        return await msg.reply_text(
            "O'chiriladigan kategoriyani tanlang (ichidagi kinolar kategoriyasiz qoladi):",
            reply_markup=M([[B(n, callback_data=f"delcat:{i}")] for i, n in rows]))
    if arg == "addmv":
        rows = db.execute("SELECT id,name FROM categories ORDER BY name").fetchall()
        kb = [[B(n, callback_data=f"mvcat:{i}")] for i, n in rows]
        kb.append([B("Kategoriyasiz", callback_data="mvcat:0")])
        c.user_data["adm"] = {"step": "mv_cat"}
        return await msg.reply_text("Kino qaysi kategoriyaga qo'shilsin?", reply_markup=M(kb))
    if arg == "delmv":
        c.user_data["adm"] = {"step": "delmv"}
        return await msg.reply_text("O'chiriladigan kino kodini yozing:")
    if arg == "stats":
        return await msg.reply_text(stats_text())


async def pick_category(q, c, cat_id):
    adm = c.user_data.get("adm")
    if not adm or adm.get("step") != "mv_cat":
        return await q.message.reply_text("Avval «🎬 Kino qo'shish»ni bosing.")
    c.user_data["adm"] = {"step": "mv_video", "cat": cat_id or None}
    await q.message.reply_text("Endi kino videosini yuboring.")


async def delete_category(q, cat_id):
    db.execute("UPDATE movies SET category_id=NULL WHERE category_id=?", (cat_id,))
    db.execute("DELETE FROM categories WHERE id=?", (cat_id,))
    db.commit()
    await q.message.reply_text("🗑 Kategoriya o'chirildi.")


async def admin_text(u: Update, c: ContextTypes.DEFAULT_TYPE, text):
    adm = c.user_data["adm"]
    step = adm["step"]

    if step == "addcat":
        try:
            db.execute("INSERT INTO categories(name) VALUES(?)", (text,))
            db.commit()
            await u.message.reply_text(f"✅ Kategoriya qo'shildi: {text}", reply_markup=admin_menu())
        except sqlite3.IntegrityError:
            await u.message.reply_text("Bu nomli kategoriya allaqachon bor.")
        c.user_data.pop("adm", None)
        return

    if step == "delmv":
        db.execute("DELETE FROM movies WHERE code=?", (text,))
        db.commit()
        c.user_data.pop("adm", None)
        return await u.message.reply_text(f"🗑 O'chirildi: {text}", reply_markup=admin_menu())

    if step == "mv_info":
        if "|" not in text:
            return await u.message.reply_text("Format: KOD | Kino nomi")
        code, title = (p.strip() for p in text.split("|", 1))
        if not code or len(code) > 20:
            return await u.message.reply_text("Kod bo'sh bo'lmasligi va 20 belgidan oshmasligi kerak.")
        db.execute(
            "INSERT OR REPLACE INTO movies(code,title,file_id,views,category_id) "
            "VALUES(?,?,?,COALESCE((SELECT views FROM movies WHERE code=?),0),?)",
            (code, title, adm["file_id"], code, adm.get("cat")))
        db.commit()
        c.user_data.pop("adm", None)
        return await u.message.reply_text(f"✅ Saqlandi: {code} — {title}", reply_markup=admin_menu())

    if step == "mv_video":
        return await u.message.reply_text("Iltimos, kino videosini yuboring.")
    if step == "mv_cat":
        return await u.message.reply_text("Kategoriyani tugmadan tanlang.")


async def video_handler(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    adm = c.user_data.get("adm")
    if not adm or adm.get("step") != "mv_video":
        return await u.message.reply_text("Kino qo'shish uchun /admin dan foydalaning.")
    adm["file_id"] = u.message.video.file_id
    adm["step"] = "mv_info"
    await u.message.reply_text("Endi kino kodi va nomini yuboring:\nKOD | Kino nomi")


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
        except (Forbidden, TelegramError):
            failed += 1
        await asyncio.sleep(0.05)
    await u.message.reply_text(f"📣 Yuborildi: {sent}, xato: {failed}")


async def check_channels(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not is_admin(u.effective_user.id):
        return
    lines = []
    for ch in CHANNELS:
        try:
            m = await c.bot.get_chat_member(ch, u.effective_user.id)
            lines.append(f"{ch}: ✅ ({m.status})")
        except TelegramError as e:
            lines.append(f"{ch}: ❌ {e}")
    await u.message.reply_text("\n".join(lines) or "CHANNELS bo'sh.")


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("broadcast", broadcast))
    app.add_handler(CommandHandler("kanal", check_channels))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(filters.VIDEO, video_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.run_polling()


if __name__ == "__main__":
    main()
  
