import os
import json
import time
import hmac
import random
import hashlib
import secrets
import sqlite3
import asyncio
import logging
from pathlib import Path
from urllib.parse import parse_qsl
from datetime import datetime, timezone, timedelta

from aiohttp import web
from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton as B, InlineKeyboardMarkup as M,
    WebAppInfo, MenuButtonWebApp,
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler,
    ChatMemberHandler, ChatJoinRequestHandler, ContextTypes, filters,
)

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("videobot")

# ------------------------------------------------------------ config (.env)
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN = int(os.environ["ADMIN_CHAT_ID"])
AUTO_APPROVE = os.getenv("AUTO_APPROVE", "false").lower() == "true"
PROTECT = os.getenv("PROTECT_CONTENT", "true").lower() == "true"
VIDEO_DELAY = float(os.getenv("VIDEO_DELAY", "3"))      # video er majhe koy second gap
FREE_TAPS = int(os.getenv("FREE_TAPS", "4"))            # shurute koyta free tip
PER_TAP = int(os.getenv("PER_TAP", "50"))               # ek tip e koyta video
VIP_REFS = int(os.getenv("VIP_REFS", "5"))              # koyjon refer korle VIP
AD_COUNT = int(os.getenv("AD_COUNT", "3"))              # mini app e prottek video te koyta ad
ADS_MIN_GAP = float(os.getenv("ADS_MIN_GAP", "4"))      # duita ad er minimum gap (second)
WEBAPP_URL = os.getenv("WEBAPP_URL", "").rstrip("/")    # https://your-domain.com
PORT = int(os.getenv("PORT", "8080"))
DELETE_AFTER = 3 * 60 * 60                              # 3 ghonta por delete
TZ = timezone(timedelta(hours=6))                       # Dhaka
WEB_DIR = Path(__file__).parent / "webapp"
SENDING = set()
SESSIONS = {}
WEB = {}

DEFAULT_CATS = {
    "c1": "🇧🇩 Deshi Video",
    "c2": "🌍 Bideshi Video",
    "c3": "🧸 Kids / Cartoon Video",
    "c4": "🎵 TikToker Video",
}

BIO = (
    "🔥 বাংলাদেশি ভাইরাল ভিডিও, টিকটকার ভাইরাল, ইনস্টাগ্রাম ভাইরাল ভিডিও দেখতে "
    "নিচের গ্রুপ/চ্যানেলগুলোতে জয়েন করুন।\n\n"
    "✅ জয়েন করার পর Verify বাটনে চাপ দিন।"
)

# ------------------------------------------------------------ DB
DB_PATH = os.getenv("DB_PATH", "bot.db")   # Railway volume hole: /data/bot.db
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.executescript(f"""
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY, name TEXT, username TEXT,
  first_date TEXT, verified INTEGER DEFAULT 0,
  free_left INTEGER DEFAULT {FREE_TAPS}, coins INTEGER DEFAULT 0,
  vip INTEGER DEFAULT 0, ref_count INTEGER DEFAULT 0,
  referred_by INTEGER, credited INTEGER DEFAULT 0, ref_src TEXT);
CREATE TABLE IF NOT EXISTS channels(
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT, link TEXT, title TEXT);
CREATE TABLE IF NOT EXISTS join_requests(
  user_id INTEGER, chat_id TEXT, PRIMARY KEY(user_id, chat_id));
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, file_id TEXT, kind TEXT);
CREATE TABLE IF NOT EXISTS sent(
  chat_id INTEGER, message_id INTEGER, delete_at INTEGER);
CREATE TABLE IF NOT EXISTS seen(
  user_id INTEGER, video_id INTEGER, PRIMARY KEY(user_id, video_id));
CREATE TABLE IF NOT EXISTS ads(user_id INTEGER, day TEXT);
CREATE TABLE IF NOT EXISTS categories(id TEXT PRIMARY KEY, name TEXT, pos INTEGER);
CREATE TABLE IF NOT EXISTS pending_refs(user_id INTEGER PRIMARY KEY, ref INTEGER);
""")
# purono bot.db thakle notun column add hobe
for col, d in [("free_left", f"INTEGER DEFAULT {FREE_TAPS}"), ("coins", "INTEGER DEFAULT 0"),
               ("vip", "INTEGER DEFAULT 0"), ("ref_count", "INTEGER DEFAULT 0"),
               ("referred_by", "INTEGER"), ("credited", "INTEGER DEFAULT 0"), ("ref_src", "TEXT")]:
    try:
        db.execute(f"ALTER TABLE users ADD COLUMN {col} {d}")
    except sqlite3.OperationalError:
        pass
db.commit()

SEED_LINKS = [
    ("Channel 1", "https://t.me/+x4csW4vCV_w4ZDNl"),
    ("Channel 2", "https://t.me/+-JHlXily5M83MTE9"),
]
if not db.execute("SELECT 1 FROM channels").fetchone():
    for t, l in SEED_LINKS:
        db.execute("INSERT INTO channels(chat_id, link, title) VALUES('',?,?)", (l, t))
    db.commit()


if not db.execute("SELECT 1 FROM categories").fetchone():
    for i, (k, n) in enumerate(DEFAULT_CATS.items()):
        db.execute("INSERT INTO categories VALUES(?,?,?)", (k, n, i))
    db.commit()


def q(sql, args=(), one=False, commit=False):
    cur = db.execute(sql, args)
    if commit:
        db.commit()
    return cur.fetchone() if one else cur.fetchall()


def cats():
    """Admin panel theke add/rename kora category gulo (order shoho)."""
    return {r[0]: r[1] for r in q("SELECT id, name FROM categories ORDER BY pos, rowid")}


def today():
    return datetime.now(TZ).strftime("%Y-%m-%d")


# ------------------------------------------------------------ helpers
def is_admin(update: Update) -> bool:
    chat = update.effective_chat
    return bool(chat and chat.id == ADMIN)


def find_channel(chat):
    for ch in q("SELECT id, chat_id, link, title FROM channels"):
        cid = ch[1].strip()
        if not cid:
            continue
        if cid == str(chat.id) or (chat.username and cid.lower() == "@" + chat.username.lower()):
            return ch
    return None


async def is_member(bot, ch, uid) -> bool:
    if not ch[1]:
        return True  # chat id set kora hoyni, check skip
    try:
        m = await bot.get_chat_member(ch[1], uid)
        if m.status in ("member", "administrator", "creator"):
            return True
        if m.status == "restricted" and getattr(m, "is_member", False):
            return True
    except Exception as e:
        log.warning("get_chat_member failed for %s: %s (bot channel-e admin to?)", ch[1], e)
    return q("SELECT 1 FROM join_requests WHERE user_id=? AND chat_id=?",
             (uid, ch[1]), one=True) is not None


async def missing_channels(bot, uid):
    miss = []
    for ch in q("SELECT id, chat_id, link, title FROM channels"):
        if not await is_member(bot, ch, uid):
            miss.append(ch)
    return miss


def join_kb(channels):
    rows, row = [], []
    for ch in channels:
        row.append(B(f"📢 Join {ch[3]}", url=ch[2]))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([B("✅ Verify", callback_data="verify")])
    if WEBAPP_URL:
        rows.append([webapp_btn()])
    return M(rows)


def webapp_btn():
    return B("📱 Open App", web_app=WebAppInfo(url=WEBAPP_URL))


def menu_kb():
    items = [B(name, callback_data=f"cat:{k}") for k, name in cats().items()]
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    rows.append([B("👥 Refer & Earn", callback_data="ref"), B("📊 My Status", callback_data="me")])
    if WEBAPP_URL:
        rows.append([webapp_btn()])
    return M(rows)


def status_line(uid):
    r = q("SELECT free_left, coins, vip, ref_count FROM users WHERE user_id=?", (uid,), one=True)
    if not r:
        return ""
    free, coins, vip, refs = r
    if vip:
        return "👑 VIP — আনলিমিটেড ভিডিও"
    return f"🎟 ফ্রি টিপ: {free} | 🪙 কয়েন: {coins} | 👥 রেফার: {refs}/{VIP_REFS}"


def menu_text(uid):
    return "🎬 কোন ধরনের ভিডিও দেখতে চান? সিলেক্ট করুন 👇\n\n" + status_line(uid)


def ref_link(bot, uid):
    return f"https://t.me/{bot.username}?start=ref_{uid}"


def links_text(bot, uid):
    return f"🔗 আপনার রেফার লিংক:\n{ref_link(bot, uid)}"


def track(chat_id, message_id):
    q("INSERT INTO sent VALUES(?,?,?)", (chat_id, message_id, int(time.time()) + DELETE_AFTER), commit=True)


async def send_media(bot, chat_id, kind, file_id):
    if kind == "video":
        return await bot.send_video(chat_id, file_id, protect_content=PROTECT)
    if kind == "animation":
        return await bot.send_animation(chat_id, file_id, protect_content=PROTECT)
    return await bot.send_document(chat_id, file_id, protect_content=PROTECT)


async def show_join(target_msg, channels, edit=False):
    kb = join_kb(channels)
    if edit:
        try:
            await target_msg.edit_text(BIO, reply_markup=kb)
            return
        except Exception:
            pass
    await target_msg.reply_text(BIO, reply_markup=kb)


async def mark_verified(bot, uid):
    """Verify hole refer credit dey (ekbar-i)."""
    q("UPDATE users SET verified=1 WHERE user_id=?", (uid,), commit=True)
    r = q("SELECT referred_by, credited FROM users WHERE user_id=?", (uid,), one=True)
    if not (r and r[0] and not r[1]):
        return
    ref = r[0]
    q("UPDATE users SET credited=1 WHERE user_id=?", (uid,))
    q("UPDATE users SET coins=coins+1, ref_count=ref_count+1 WHERE user_id=?", (ref,), commit=True)
    rc = q("SELECT ref_count, vip FROM users WHERE user_id=?", (ref,), one=True)
    msg = "🎉 আপনার রেফারে একজন জয়েন করেছে! আপনি +1 🪙 কয়েন পেয়েছেন।"
    if rc and rc[0] >= VIP_REFS and not rc[1]:
        q("UPDATE users SET vip=1 WHERE user_id=?", (ref,), commit=True)
        msg += f"\n\n👑 অভিনন্দন! {VIP_REFS} জন রেফার করায় আপনি এখন VIP — যতবার ইচ্ছা ভিডিও দেখুন!"
    try:
        await bot.send_message(ref, msg)
    except Exception:
        pass


def pick_videos(uid, cat):
    rows = q("SELECT id, file_id, kind FROM videos WHERE category=?", (cat,))
    seen = {r[0] for r in q("SELECT video_id FROM seen WHERE user_id=?", (uid,))}
    fresh = [r for r in rows if r[0] not in seen]
    old = [r for r in rows if r[0] in seen]
    random.shuffle(fresh)
    random.shuffle(old)
    return (fresh + old)[:PER_TAP]


# ------------------------------------------------------------ user flow
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if update.effective_chat.type != "private":
        return
    if not q("SELECT 1 FROM users WHERE user_id=?", (u.id,), one=True):
        ref = None
        if ctx.args and ctx.args[0].startswith("ref_"):
            try:
                cand = int(ctx.args[0][4:])
                if cand != u.id and q("SELECT 1 FROM users WHERE user_id=?", (cand,), one=True):
                    ref = cand
            except ValueError:
                pass
        q("INSERT INTO users(user_id,name,username,first_date,verified,free_left,referred_by,ref_src) "
          "VALUES(?,?,?,?,0,?,?,?)", (u.id, u.full_name, u.username, today(), FREE_TAPS, ref, "bot" if ref else None), commit=True)

    miss = await missing_channels(ctx.bot, u.id)
    if not miss:
        await mark_verified(ctx.bot, u.id)
        await update.message.reply_text(menu_text(u.id), reply_markup=menu_kb())
    else:
        q("UPDATE users SET verified=0 WHERE user_id=?", (u.id,), commit=True)
        await show_join(update.message, q("SELECT id, chat_id, link, title FROM channels"))


async def verify_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    uid = qr.from_user.id
    if not q("SELECT 1 FROM users WHERE user_id=?", (uid,), one=True):
        q("INSERT INTO users(user_id,name,username,first_date,verified,free_left) VALUES(?,?,?,?,0,?)",
          (uid, qr.from_user.full_name, qr.from_user.username, today(), FREE_TAPS), commit=True)
    miss = await missing_channels(ctx.bot, uid)
    if miss:
        await qr.answer("❌ আপনি এখনো সব গ্রুপ/চ্যানেলে জয়েন করেননি!", show_alert=True)
        return
    await mark_verified(ctx.bot, uid)
    await qr.answer("✅ Verified!")
    try:
        await qr.message.edit_text(menu_text(uid), reply_markup=menu_kb())
    except Exception:
        await qr.message.reply_text(menu_text(uid), reply_markup=menu_kb())


def limit_text(bot, uid):
    return (
        "⚠️ আপনার ফ্রি লিমিট শেষ!\n\n"
        f"🪙 প্রতি ১ জন রেফারে ১ কয়েন — ১ কয়েনে আরও একবার ক্যাটাগরি ওপেন করতে পারবেন।\n"
        f"👑 {VIP_REFS} জন রেফার করলে VIP — যতবার ইচ্ছা ভিডিও দেখুন।\n"
        + ("📱 অথবা Mini App-এ অ্যাড দেখে যত খুশি ভিডিও দেখুন।\n" if WEBAPP_URL else "")
        + f"\n{links_text(bot, uid)}"
    )


def limit_kb(bot, uid):
    share = f"https://t.me/share/url?url={ref_link(bot, uid)}&text=" + "🔥 বাংলাদেশি ভাইরাল ভিডিও দেখতে জয়েন করুন"
    rows = [[B("📤 বন্ধুদের শেয়ার করুন", url=share)]]
    if WEBAPP_URL:
        rows.append([webapp_btn()])
    rows.append([B("⬅️ Menu", callback_data="menu")])
    return M(rows)


async def cat_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    uid = qr.from_user.id
    cat = qr.data.split(":")[1]
    if cat not in cats():
        await qr.answer()
        return
    u = q("SELECT free_left, coins, vip FROM users WHERE user_id=?", (uid,), one=True)
    if not u:
        await qr.answer("আগে /start দিন", show_alert=True)
        return
    free, coins, vip = u

    miss = await missing_channels(ctx.bot, uid)
    if miss:
        q("UPDATE users SET verified=0 WHERE user_id=?", (uid,), commit=True)
        await qr.answer("⚠️ আগে সব গ্রুপ/চ্যানেলে জয়েন করুন!", show_alert=True)
        await show_join(qr.message, miss, edit=True)
        return

    if not vip and free <= 0 and coins <= 0:
        await qr.answer()
        try:
            await qr.message.edit_text(limit_text(ctx.bot, uid), reply_markup=limit_kb(ctx.bot, uid))
        except Exception:
            await qr.message.reply_text(limit_text(ctx.bot, uid), reply_markup=limit_kb(ctx.bot, uid))
        return

    if uid in SENDING:
        await qr.answer("⏳ আগের ভিডিও পাঠানো চলছে, একটু অপেক্ষা করুন...", show_alert=True)
        return
    vids = pick_videos(uid, cat)
    if not vids:
        await qr.answer("এই ক্যাটাগরিতে এখনো কোনো ভিডিও নেই।", show_alert=True)
        return

    # tip consume (VIP hole kichu kate na)
    if not vip:
        if free > 0:
            q("UPDATE users SET free_left=free_left-1 WHERE user_id=?", (uid,), commit=True)
        else:
            q("UPDATE users SET coins=coins-1 WHERE user_id=?", (uid,), commit=True)

    await qr.answer("⏳ ভিডিও পাঠানো হচ্ছে...")
    SENDING.add(uid)
    chat_id = qr.message.chat_id
    try:
        await qr.message.delete()
    except Exception:
        pass

    try:
        note = await ctx.bot.send_message(
            chat_id, f"📤 {cats()[cat]} পাঠানো হচ্ছে ({len(vids)} টি)...\n"
                     "⏳ ৩ ঘণ্টা পর সব ভিডিও অটো ডিলিট হয়ে যাবে।")
        track(chat_id, note.message_id)
        for vid, file_id, kind in vids:
            try:
                m = await send_media(ctx.bot, chat_id, kind, file_id)
                track(chat_id, m.message_id)
                q("INSERT OR IGNORE INTO seen VALUES(?,?)", (uid, vid), commit=True)
            except Exception as e:
                log.warning("send failed: %s", e)
                if "blocked" in str(e).lower() or "forbidden" in str(e).lower():
                    return
            await asyncio.sleep(VIDEO_DELAY)
    finally:
        SENDING.discard(uid)

    await ctx.bot.send_message(chat_id, "✅ সব ভিডিও পাঠানো হয়েছে। আরও দেখতে সিলেক্ট করুন 👇\n\n" + status_line(uid),
                               reply_markup=menu_kb())


async def menu_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    await qr.answer()
    try:
        await qr.message.edit_text(menu_text(qr.from_user.id), reply_markup=menu_kb())
    except Exception:
        await qr.message.reply_text(menu_text(qr.from_user.id), reply_markup=menu_kb())


async def me_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    await qr.answer(status_line(qr.from_user.id), show_alert=True)


async def ref_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    uid = qr.from_user.id
    await qr.answer()
    text = (
        "👥 Refer & Earn\n\n"
        "🪙 প্রতি ১ জন রেফারে ১ কয়েন (১ কয়েন = আরও ১ বার ক্যাটাগরি ওপেন)\n"
        f"👑 {VIP_REFS} জন রেফার করলে VIP — আনলিমিটেড ভিডিও\n"
        "(বন্ধু বটে এসে সব চ্যানেলে জয়েন করে Verify করলে তবেই রেফার গণনা হবে)\n\n"
        f"{status_line(uid)}\n\n{links_text(ctx.bot, uid)}"
    )
    await qr.message.reply_text(text, reply_markup=limit_kb(ctx.bot, uid),
                                disable_web_page_preview=True)


# ------------------------------------------------------------ leave / join-request tracking
async def chat_member_update(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cm = update.chat_member
    if not cm:
        return
    ch = find_channel(cm.chat)
    if not ch:
        return
    uid = cm.new_chat_member.user.id
    if cm.new_chat_member.status in ("left", "kicked"):
        q("DELETE FROM join_requests WHERE user_id=? AND chat_id=?", (uid, ch[1]), commit=True)
        row = q("SELECT verified FROM users WHERE user_id=?", (uid,), one=True)
        if row and row[0] == 1:
            q("UPDATE users SET verified=0 WHERE user_id=?", (uid,), commit=True)
            kb = M([[B(f"📢 Join {ch[3]}", url=ch[2])], [B("✅ Verify", callback_data="verify")]])
            try:
                await ctx.bot.send_message(
                    uid, f"⚠️ আপনি {ch[3]} থেকে বের হয়ে গেছেন, তাই বট লক হয়ে গেছে।\n\n{BIO}",
                    reply_markup=kb)
            except Exception as e:
                log.warning("leave notice failed: %s", e)


async def my_chat_member_update(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = update.my_chat_member
    if m.chat.type == "private" or m.new_chat_member.status not in ("administrator", "member"):
        return
    pending = q("SELECT id, title, link FROM channels WHERE chat_id=''")
    if not pending:
        await ctx.bot.send_message(ADMIN, f"ℹ️ Bot add hoyeche: {m.chat.title}\nChat ID: {m.chat.id}")
        return
    kb = [[B(f"🔗 {t}", callback_data=f"adm:bind:{i}:{m.chat.id}")] for i, t, _ in pending]
    await ctx.bot.send_message(
        ADMIN, f"✅ Bot add hoyeche: {m.chat.title}\n\nEta kon link er channel/group? Ekta chap din 👇",
        reply_markup=M(kb))


async def join_request_update(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    r = update.chat_join_request
    ch = find_channel(r.chat)
    if not ch:
        return
    q("INSERT OR IGNORE INTO join_requests VALUES(?,?)", (r.from_user.id, ch[1]), commit=True)
    if AUTO_APPROVE:
        try:
            await r.approve()
        except Exception as e:
            log.warning("approve failed: %s", e)


# ------------------------------------------------------------ admin panel
def admin_kb():
    return M([
        [B("➕ Channel Add", callback_data="adm:addch"), B("🗑 Channel Remove", callback_data="adm:delch")],
        [B("📊 Stats", callback_data="adm:stats"), B("🎬 Upload Video", callback_data="adm:up")],
        [B("🗂 Categories (add / rename / delete)", callback_data="adm:cats")],
    ])


async def admin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    ctx.user_data.clear()
    await update.message.reply_text("🛠 Admin Panel", reply_markup=admin_kb())


async def admin_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    qr = update.callback_query
    if qr.message.chat_id != ADMIN:
        await qr.answer()
        return
    parts = qr.data.split(":")
    act = parts[1]
    await qr.answer()

    if act == "bind":
        row_id, chat_id = int(parts[2]), ":".join(parts[3:])
        try:
            chat = await ctx.bot.get_chat(chat_id)
            title = chat.title or "Channel"
        except Exception:
            title = "Channel"
        q("UPDATE channels SET chat_id=?, title=? WHERE id=?", (chat_id, title, row_id), commit=True)
        await qr.message.edit_text(f"✅ Set hoyeche: {title}\nChat ID: {chat_id}")
        left = q("SELECT COUNT(*) FROM channels WHERE chat_id=''", one=True)[0]
        if left:
            await qr.message.reply_text(f"আরও {left} ta channel baki. Bot ke oi channel e admin banan.")
        else:
            await qr.message.reply_text("🎉 Shob channel set! Ebar /admin diye video upload korun.")

    elif act == "home":
        ctx.user_data.clear()
        await qr.message.edit_text("🛠 Admin Panel", reply_markup=admin_kb())

    elif act == "addch":
        ctx.user_data.clear()
        ctx.user_data["await"] = "addch"
        await qr.message.reply_text(
            "নতুন channel/group যোগ করতে এভাবে পাঠান (৩ লাইনে):\n\n"
            "১) Chat ID (যেমন -1001234567890) অথবা @username\n"
            "২) Join link (যেমন https://t.me/+AbCd...)\n"
            "৩) বাটনের নাম (ঐচ্ছিক)\n\n"
            "⚠️ বটকে ওই channel/group-এ admin বানাতে হবে।")

    elif act == "delch":
        chs = q("SELECT id, title FROM channels")
        if not chs:
            await qr.message.reply_text("কোনো channel নেই।")
            return
        kb = [[B(f"🗑 {t}", callback_data=f"adm:rm:{i}")] for i, t in chs]
        kb.append([B("⬅️ Back", callback_data="adm:home")])
        await qr.message.reply_text("কোনটা রিমুভ করবেন?", reply_markup=M(kb))

    elif act == "rm":
        q("DELETE FROM channels WHERE id=?", (int(parts[2]),), commit=True)
        await qr.message.edit_text("✅ রিমুভ হয়েছে।", reply_markup=M([[B("⬅️ Back", callback_data="adm:home")]]))

    elif act == "stats":
        total = q("SELECT COUNT(*) FROM users", one=True)[0]
        ver = q("SELECT COUNT(*) FROM users WHERE verified=1", one=True)[0]
        tod = q("SELECT COUNT(*) FROM users WHERE first_date=?", (today(),), one=True)[0]
        vip = q("SELECT COUNT(*) FROM users WHERE vip=1", one=True)[0]
        refs = q("SELECT COUNT(*) FROM users WHERE credited=1", one=True)[0]
        ads_t = q("SELECT COUNT(*) FROM ads WHERE day=?", (today(),), one=True)[0]
        ads_all = q("SELECT COUNT(*) FROM ads", one=True)[0]
        days = q("SELECT first_date, COUNT(*) FROM users GROUP BY first_date ORDER BY first_date DESC LIMIT 7")
        chs = q("SELECT COUNT(*) FROM channels", one=True)[0]
        lines = [
            "📊 *Stats*",
            f"👥 মোট ইউজার: *{total}*",
            f"✅ Verified: *{ver}*",
            f"🆕 আজকে নতুন: *{tod}*",
            f"🤝 মোট সফল রেফার: *{refs}*",
            f"👑 VIP: *{vip}*",
            f"📢 Channels: *{chs}*",
            f"📺 Ad দেখা আজ: *{ads_t}* | মোট: *{ads_all}*",
            "",
            "📅 *প্রতিদিন (শেষ ৭ দিন):*",
        ]
        lines += [f"`{d}` → {c}" for d, c in days] or ["—"]
        lines += ["", "🎬 *ভিডিও:*"]
        for k, name in cats().items():
            n = q("SELECT COUNT(*) FROM videos WHERE category=?", (k,), one=True)[0]
            lines.append(f"{name}: {n}")
        text = "\n".join(lines).replace("*", "").replace("`", "")
        await qr.message.reply_text(text, reply_markup=M([[B("⬅️ Back", callback_data="adm:home")]]))

    elif act == "cats":
        ctx.user_data.clear()
        cs = cats()
        kb = []
        for k, n in cs.items():
            cnt = q("SELECT COUNT(*) FROM videos WHERE category=?", (k,), one=True)[0]
            kb.append([B(f"✏️ {n} ({cnt})", callback_data=f"adm:catren:{k}"),
                       B("🗑", callback_data=f"adm:catdel:{k}")])
        kb.append([B("➕ নতুন Category", callback_data="adm:catadd")])
        kb.append([B("⬅️ Back", callback_data="adm:home")])
        await qr.message.reply_text(
            "🗂 Categories\n✏️ নামে চাপলে নাম বদলাবে, 🗑 চাপলে ডিলিট। নতুন নাম দিলে বট ও Mini App-এ অটো আসবে।",
            reply_markup=M(kb))

    elif act == "catadd":
        ctx.user_data.clear()
        ctx.user_data["await"] = "catadd"
        await qr.message.reply_text("নতুন Category র নাম পাঠান (ইমোজি দিতে পারেন, যেমন: 🔥 Viral Video):")

    elif act == "catren":
        if parts[2] not in cats():
            return
        ctx.user_data.clear()
        ctx.user_data["await"] = "catren"
        ctx.user_data["catid"] = parts[2]
        await qr.message.reply_text(f"'{cats()[parts[2]]}' এর নতুন নাম পাঠান:")

    elif act == "catdel":
        k = parts[2]
        if k not in cats():
            return
        cnt = q("SELECT COUNT(*) FROM videos WHERE category=?", (k,), one=True)[0]
        await qr.message.reply_text(
            f"⚠️ '{cats()[k]}' ডিলিট করবেন? এর {cnt} টি ভিডিও-ও মুছে যাবে।",
            reply_markup=M([[B("✅ হ্যাঁ, ডিলিট", callback_data=f"adm:catdelok:{k}"),
                             B("❌ না", callback_data="adm:cats")]]))

    elif act == "catdelok":
        k = parts[2]
        vids = [r[0] for r in q("SELECT id FROM videos WHERE category=?", (k,))]
        for v in vids:
            q("DELETE FROM seen WHERE video_id=?", (v,))
        q("DELETE FROM videos WHERE category=?", (k,))
        q("DELETE FROM categories WHERE id=?", (k,), commit=True)
        await qr.message.edit_text("✅ Category ডিলিট হয়েছে।",
                                   reply_markup=M([[B("🗂 Categories", callback_data="adm:cats")]]))

    elif act == "up":
        ctx.user_data.clear()
        kb = [[B(n, callback_data=f"adm:upc:{k}")] for k, n in cats().items()]
        kb.append([B("⬅️ Back", callback_data="adm:home")])
        await qr.message.reply_text("কোন ক্যাটাগরিতে ভিডিও আপলোড করবেন?", reply_markup=M(kb))

    elif act == "upc":
        cat = parts[2]
        ctx.user_data.clear()
        ctx.user_data["upcat"] = cat
        ctx.user_data["upn"] = 0
        await qr.message.reply_text(
            f"📥 {cats().get(cat, cat)}\nএখন ভিডিও ফরোয়ার্ড বা আপলোড করুন। শেষ হলে Done চাপুন।",
            reply_markup=M([[B("✅ Done", callback_data="adm:done")]]))

    elif act == "done":
        n = ctx.user_data.get("upn", 0)
        ctx.user_data.clear()
        await qr.message.reply_text(f"✅ আপলোড শেষ। মোট {n} টি ভিডিও সেভ হয়েছে।", reply_markup=admin_kb())


async def admin_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    mode = ctx.user_data.get("await")
    if mode in ("catadd", "catren"):
        name = update.message.text.strip()[:40]
        if not name:
            return
        if mode == "catadd":
            nums = [int(k[1:]) for k in cats() if k[1:].isdigit()] or [0]
            k = "c" + str(max(nums) + 1)
            pos = (q("SELECT COALESCE(MAX(pos),-1) FROM categories", one=True)[0]) + 1
            q("INSERT INTO categories VALUES(?,?,?)", (k, name, pos), commit=True)
            msg = f"✅ নতুন Category যোগ হয়েছে: {name}"
        else:
            q("UPDATE categories SET name=? WHERE id=?", (name, ctx.user_data.get("catid")), commit=True)
            msg = f"✅ নাম বদলে হয়েছে: {name}"
        ctx.user_data.clear()
        await update.message.reply_text(msg, reply_markup=M([[B("🗂 Categories", callback_data="adm:cats")],
                                                              [B("🎬 Upload Video", callback_data="adm:up")]]))
        return
    if mode != "addch":
        return
    lines = [l.strip() for l in update.message.text.strip().splitlines() if l.strip()]
    if len(lines) < 2:
        await update.message.reply_text("❌ কমপক্ষে ২ লাইন দিন (chat id + link)।")
        return
    chat_id, link = lines[0], lines[1]
    title = lines[2] if len(lines) > 2 else None
    try:
        chat = await ctx.bot.get_chat(chat_id)
        if not title:
            title = chat.title or chat_id
        me = await ctx.bot.get_chat_member(chat.id, ctx.bot.id)
        warn = "" if me.status in ("administrator", "creator") else \
            "\n⚠️ বট এখানে admin না! Admin না করলে membership check কাজ করবে না।"
        stored_id = str(chat.id)
    except Exception as e:
        await update.message.reply_text(f"❌ Chat পাওয়া যায়নি: {e}\nবটকে আগে ওই chat-এ admin করুন।")
        return
    if q("SELECT 1 FROM channels WHERE link=?", (link,), one=True):
        q("UPDATE channels SET chat_id=?, title=? WHERE link=?", (stored_id, title, link), commit=True)
    else:
        q("INSERT INTO channels(chat_id, link, title) VALUES(?,?,?)", (stored_id, link, title), commit=True)
    ctx.user_data.clear()
    await update.message.reply_text(f"✅ যোগ হয়েছে: {title}{warn}", reply_markup=admin_kb())


async def admin_media(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cat = ctx.user_data.get("upcat")
    if not cat:
        return
    m = update.message
    if m.video:
        fid, kind = m.video.file_id, "video"
    elif m.animation:
        fid, kind = m.animation.file_id, "animation"
    elif m.document:
        fid, kind = m.document.file_id, "document"
    else:
        return
    q("INSERT INTO videos(category, file_id, kind) VALUES(?,?,?)", (cat, fid, kind), commit=True)
    ctx.user_data["upn"] = ctx.user_data.get("upn", 0) + 1
    await m.reply_text(f"✅ সেভ হয়েছে ({cats().get(cat, cat)}) — #{ctx.user_data['upn']}")


# ------------------------------------------------------------ Mini App web server
def verify_init(init_data: str):
    """Telegram WebApp initData verify kore user id dey."""
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        got = parsed.pop("hash", "")
        check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got):
            return None, ""
        if time.time() - int(parsed.get("auth_date", "0")) > 24 * 3600:
            return None, ""
        return int(json.loads(parsed["user"])["id"]), parsed.get("start_param", "")
    except Exception:
        return None, ""


def jerr(msg, status=200):
    return web.json_response({"ok": False, "msg": msg}, status=status)


async def read_auth(request):
    d = await request.json()
    uid, sp = verify_init(d.get("initData", ""))
    d["_sp"] = sp
    return d, uid


async def web_index(request):
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    cfg = {"cats": cats(), "adCount": AD_COUNT, "bot": WEB["bot"].username}
    return web.Response(text=html.replace("__CONFIG__", json.dumps(cfg, ensure_ascii=False)),
                        content_type="text/html", headers={"Cache-Control": "no-store"})


async def api_list(request):
    d, uid = await read_auth(request)
    if not uid:
        return jerr("auth", 401)
    exists = q("SELECT 1 FROM users WHERE user_id=?", (uid,), one=True) is not None
    cat = d.get("cat", "all")
    page = max(0, int(d.get("page", 0)))
    size = 20
    if cat in cats():
        rows = q("SELECT id, category FROM videos WHERE category=? ORDER BY id DESC LIMIT ? OFFSET ?",
                 (cat, size, page * size))
        total = q("SELECT COUNT(*) FROM videos WHERE category=?", (cat,), one=True)[0]
    else:
        rows = q("SELECT id, category FROM videos ORDER BY id DESC LIMIT ? OFFSET ?", (size, page * size))
        total = q("SELECT COUNT(*) FROM videos", one=True)[0]
    seen = {r[0] for r in q("SELECT video_id FROM seen WHERE user_id=?", (uid,))}
    items = [{"id": r[0], "cat": r[1], "seen": r[0] in seen} for r in rows]
    return web.json_response({"ok": True, "items": items, "more": (page + 1) * size < total,
                              "needs_start": not exists})


async def api_start(request):
    d, uid = await read_auth(request)
    if not uid:
        return jerr("auth", 401)
    if not q("SELECT 1 FROM users WHERE user_id=?", (uid,), one=True):
        return jerr("আগে বটে /start দিন।")
    miss = await missing_channels(WEB["bot"], uid)
    if miss:
        return jerr("আগে বটে গিয়ে সব চ্যানেলে জয়েন করে Verify করুন।")
    vid = int(d.get("video_id", 0))
    if not q("SELECT 1 FROM videos WHERE id=?", (vid,), one=True):
        return jerr("ভিডিও পাওয়া যায়নি।")
    now = time.time()
    for k in [k for k, v in SESSIONS.items() if now - v["t"] > 1800]:
        SESSIONS.pop(k, None)
    token = secrets.token_urlsafe(12)
    SESSIONS[token] = {"uid": uid, "vid": vid, "done": 0, "last": 0.0, "t": now}
    return web.json_response({"ok": True, "token": token, "need": AD_COUNT})


async def api_ad(request):
    d, uid = await read_auth(request)
    if not uid:
        return jerr("auth", 401)
    s = SESSIONS.get(d.get("token"))
    if not s or s["uid"] != uid:
        return jerr("সেশন শেষ, আবার চেষ্টা করুন।")
    now = time.time()
    if s["done"] >= AD_COUNT or now - s["last"] < ADS_MIN_GAP:
        return jerr("খুব দ্রুত! পুরো অ্যাড দেখুন।")
    s["done"] += 1
    s["last"] = now
    q("INSERT INTO ads VALUES(?,?)", (uid, today()), commit=True)
    return web.json_response({"ok": True, "done": s["done"], "need": AD_COUNT})


async def api_claim(request):
    d, uid = await read_auth(request)
    if not uid:
        return jerr("auth", 401)
    s = SESSIONS.get(d.get("token"))
    if not s or s["uid"] != uid:
        return jerr("সেশন শেষ, আবার চেষ্টা করুন।")
    if s["done"] < AD_COUNT:
        return jerr(f"আরও {AD_COUNT - s['done']} টি অ্যাড দেখতে হবে।")
    row = q("SELECT file_id, kind FROM videos WHERE id=?", (s["vid"],), one=True)
    SESSIONS.pop(d.get("token"), None)
    if not row:
        return jerr("ভিডিও পাওয়া যায়নি।")
    try:
        m = await send_media(WEB["bot"], uid, row[1], row[0])
        track(uid, m.message_id)
        q("INSERT OR IGNORE INTO seen VALUES(?,?)", (uid, s["vid"]), commit=True)
    except Exception as e:
        log.warning("webapp send failed: %s", e)
        return jerr("ভিডিও পাঠানো যায়নি। বটটি Block/Stop করা নেই তো?")
    return web.json_response({"ok": True})


async def start_web(app: Application):
    wa = web.Application()
    wa.router.add_get("/", web_index)
    wa.router.add_post("/api/list", api_list)
    wa.router.add_post("/api/start", api_start)
    wa.router.add_post("/api/ad", api_ad)
    wa.router.add_post("/api/claim", api_claim)
    wa.router.add_static("/static", WEB_DIR)
    runner = web.AppRunner(wa)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    WEB["bot"] = app.bot
    log.info("Mini App server running on port %s -> %s", PORT, WEBAPP_URL)


# ------------------------------------------------------------ jobs / main
async def cleanup(ctx: ContextTypes.DEFAULT_TYPE):
    rows = q("SELECT rowid, chat_id, message_id FROM sent WHERE delete_at<=?", (int(time.time()),))
    for rid, chat_id, mid in rows:
        try:
            await ctx.bot.delete_message(chat_id, mid)
        except Exception:
            pass
        q("DELETE FROM sent WHERE rowid=?", (rid,))
        await asyncio.sleep(0.05)
    if rows:
        db.commit()


async def post_init(app: Application):
    try:
        await app.bot.set_my_description(BIO)
        await app.bot.set_my_short_description("বাংলাদেশি ভাইরাল ভিডিও | জয়েন করে Verify করুন")
    except Exception as e:
        log.warning("set bio failed: %s", e)
    if WEBAPP_URL:
        await start_web(app)
        try:
            await app.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="Open App", web_app=WebAppInfo(url=WEBAPP_URL)))
        except Exception as e:
            log.warning("menu button failed: %s", e)
    app.job_queue.run_repeating(cleanup, interval=60, first=15)
    pending = q("SELECT title, link FROM channels WHERE chat_id=''")
    if pending:
        txt = "⚠️ Ei channel gulor Chat ID set kora nei (check kaj korbe na):\n" + \
              "\n".join(f"• {t}: {l}" for t, l in pending) + \
              "\n\nBot ke oi channel e admin banan, tahole button ashbe."
        try:
            await app.bot.send_message(ADMIN, txt)
        except Exception:
            pass


def main():
    app = (Application.builder().token(BOT_TOKEN).post_init(post_init)
           .concurrent_updates(True).build())
    adm = filters.Chat(chat_id=ADMIN)

    app.add_handler(CommandHandler("admin", admin_cmd, filters=adm))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(verify_cb, pattern=r"^verify$"))
    app.add_handler(CallbackQueryHandler(cat_cb, pattern=r"^cat:"))
    app.add_handler(CallbackQueryHandler(menu_cb, pattern=r"^menu$"))
    app.add_handler(CallbackQueryHandler(me_cb, pattern=r"^me$"))
    app.add_handler(CallbackQueryHandler(ref_cb, pattern=r"^ref$"))
    app.add_handler(CallbackQueryHandler(admin_cb, pattern=r"^adm:"))
    app.add_handler(ChatMemberHandler(chat_member_update, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(my_chat_member_update, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatJoinRequestHandler(join_request_update))
    app.add_handler(MessageHandler(
        adm & (filters.VIDEO | filters.Document.VIDEO | filters.ANIMATION), admin_media))
    app.add_handler(MessageHandler(adm & filters.TEXT & ~filters.COMMAND, admin_text))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
