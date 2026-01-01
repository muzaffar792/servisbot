# main.py
"""
Serversiz Telegram Service Bot (skeleton)
Features:
- 7 languages (default: en)
- Menu with 6 services:
  1) Library PDF (send stored PDFs from Telegram storage)
  2) Music Library (send stored audios)
  3) Upload & Convert Video -> MP3 (uses local ffmpeg)
  4) Re-encode Audio (change bitrate)
  5) Favorites (save file_id)
  6) Playlist (create and send playlists)
- Admin commands: /addfile (reply to a file), /listfiles, /stats
- SQLite DB used locally
- No external backend required (run on your machine or any host)
"""

import logging
import os
import sqlite3
import subprocess
import uuid
from pathlib import Path

from aiogram import Bot, Dispatcher, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils import executor
from dotenv import load_dotenv

# Load .env
load_dotenv()

API_TOKEN = os.getenv("TG_TOKEN")  # Put your bot token in .env as TG_TOKEN
ADMIN_ID = int(os.getenv("ADMIN_ID") or "0")  # your Telegram ID for admin actions

if not API_TOKEN or ADMIN_ID == 0:
    raise RuntimeError("Set TG_TOKEN and ADMIN_ID in .env before running.")

# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Bot init
bot = Bot(token=API_TOKEN)
dp = Dispatcher(bot)

# Database
DB_PATH = "bot.db"
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cur = conn.cursor()

# Create tables
cur.executescript("""
CREATE TABLE IF NOT EXISTS users(
    user_id INTEGER PRIMARY KEY,
    lang TEXT DEFAULT 'en'
);

CREATE TABLE IF NOT EXISTS files(
    id TEXT PRIMARY KEY,
    tg_file_id TEXT,
    file_type TEXT,   -- 'document' | 'audio' | 'voice' | 'video'
    title TEXT,
    uploader INTEGER,
    added_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stats(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    service TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS favorites(
    user_id INTEGER,
    file_id TEXT,
    PRIMARY KEY(user_id, file_id)
);

CREATE TABLE IF NOT EXISTS playlists(
    id TEXT PRIMARY KEY,
    user_id INTEGER,
    name TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS playlist_items(
    playlist_id TEXT,
    file_id TEXT
);
""")
conn.commit()

# Supported languages
LANG_CODES = ["en", "uz", "ru", "tr", "fr", "de", "es"]
LANG = {
    "en": {"welcome": "Welcome! Please choose your language:", "menu": "Select a service:", "back": "Back to menu", "again": "Use this service again"},
    "uz": {"welcome": "Xush kelibsiz! Iltimos tilni tanlang:", "menu": "Kerakli servisni tanlang:", "back": "Asosiy menyuga qaytish", "again": "Xizmatni yana ishlatish"},
    "ru": {"welcome": "Добро пожаловать! Выберите язык:", "menu": "Выберите сервис:", "back":"Главное меню", "again":"Использовать снова"},
    "tr": {"welcome": "Hoş geldiniz! Lütfen dil seçin:", "menu":"Servisi seçin:", "back":"Ana menü", "again":"Tekrar kullan"},
    "fr": {"welcome": "Bienvenue! Veuillez choisir la langue:", "menu":"Sélectionnez un service:", "back":"Retour au menu", "again":"Réutiliser le service"},
    "de": {"welcome": "Willkommen! Bitte wählen Sie Ihre Sprache:", "menu":"Wählen Sie einen Service:", "back":"Zum Menü", "again":"Dienst erneut nutzen"},
    "es": {"welcome": "¡Bienvenido! Por favor seleccione su idioma:", "menu":"Seleccione un servicio:", "back":"Volver al menú", "again":"Usar de nuevo"}
}

# Helper functions for DB
def get_user_lang(user_id: int) -> str:
    cur.execute("SELECT lang FROM users WHERE user_id=?", (user_id,))
    row = cur.fetchone()
    return row[0] if row else "en"

def set_user_lang(user_id: int, lang_code: str):
    cur.execute("INSERT OR REPLACE INTO users(user_id, lang) VALUES (?,?)", (user_id, lang_code))
    conn.commit()

def add_file_record(tg_file_id: str, file_type: str, title: str, uploader: int) -> str:
    fid = str(uuid.uuid4())
    cur.execute("INSERT INTO files(id,tg_file_id,file_type,title,uploader) VALUES (?,?,?,?,?)", (fid, tg_file_id, file_type, title, uploader))
    conn.commit()
    return fid

def list_files_by_type(file_type: str):
    cur.execute("SELECT id, title FROM files WHERE file_type=? ORDER BY added_at DESC", (file_type,))
    return cur.fetchall()

def get_file_record(fid: str):
    cur.execute("SELECT tg_file_id, file_type, title FROM files WHERE id=?", (fid,))
    return cur.fetchone()

def update_stats(user_id: int, service: str):
    cur.execute("INSERT INTO stats(user_id, service) VALUES (?,?)", (user_id, service))
    conn.commit()

def get_aggregate_stats():
    cur.execute("SELECT service, COUNT(*) FROM stats GROUP BY service")
    return cur.fetchall()

def add_favorite(user_id:int, file_id:str):
    cur.execute("INSERT OR IGNORE INTO favorites(user_id, file_id) VALUES (?,?)", (user_id, file_id))
    conn.commit()

def remove_favorite(user_id:int, file_id:str):
    cur.execute("DELETE FROM favorites WHERE user_id=? AND file_id=?", (user_id, file_id))
    conn.commit()

def get_favorites(user_id:int):
    cur.execute("SELECT f.file_id, files.title FROM favorites f JOIN files ON f.file_id=files.id WHERE f.user_id=?", (user_id,))
    return cur.fetchall()

def create_playlist(user_id:int, name:str):
    pid = str(uuid.uuid4())
    cur.execute("INSERT INTO playlists(id,user_id,name) VALUES (?,?,?)", (pid, user_id, name))
    conn.commit()
    return pid

def add_to_playlist(pid:str, file_id:str):
    cur.execute("INSERT INTO playlist_items(playlist_id, file_id) VALUES (?,?)", (pid, file_id))
    conn.commit()

def list_playlists(user_id:int):
    cur.execute("SELECT id, name FROM playlists WHERE user_id=?", (user_id,))
    return cur.fetchall()

def list_playlist_items(pid:str):
    cur.execute("SELECT file_id FROM playlist_items WHERE playlist_id=?", (pid,))
    return [r[0] for r in cur.fetchall()]

# Keyboards
def lang_keyboard():
    kb = InlineKeyboardMarkup(row_width=3)
    for code in LANG_CODES:
        kb.insert(InlineKeyboardButton(code.upper(), callback_data=f"lang_{code}"))
    return kb

def main_menu_kb(user_id:int):
    kb = InlineKeyboardMarkup(row_width=2)
    services = [
        ("Library PDF", "svc_pdf"),
        ("Music Library", "svc_music"),
        ("Upload→MP3 (video file)", "svc_upload_convert"),
        ("Re-encode Audio", "svc_reencode"),
        ("Favorites", "svc_fav"),
        ("Playlists", "svc_playlist"),
    ]
    for title, cb in services:
        kb.insert(InlineKeyboardButton(title, callback_data=cb))
    return kb

def back_menu_kb(user_id:int):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton(LANG[get_user_lang(user_id)]["back"], callback_data="back"))
    return kb

# Start / language
@dp.message_handler(commands=["start"])
async def cmd_start(msg: types.Message):
    # default language 'en'
    lang = get_user_lang(msg.from_user.id)
    if not lang:
        set_user_lang(msg.from_user.id, "en")
        lang = "en"
    await msg.answer(LANG["en"]["welcome"], reply_markup=lang_keyboard())

@dp.callback_query_handler(lambda c: c.data.startswith("lang_"))
async def choose_lang(cb: types.CallbackQuery):
    code = cb.data.split("_",1)[1]
    set_user_lang(cb.from_user.id, code)
    await bot.answer_callback_query(cb.id)
    await bot.send_message(cb.from_user.id, LANG[code]["menu"], reply_markup=main_menu_kb(cb.from_user.id))

@dp.callback_query_handler(lambda c: c.data=="back")
async def back_menu(cb: types.CallbackQuery):
    await bot.answer_callback_query(cb.id)
    await bot.send_message(cb.from_user.id, LANG[get_user_lang(cb.from_user.id)]["menu"], reply_markup=main_menu_kb(cb.from_user.id))

# Service handlers
@dp.callback_query_handler(lambda c: c.data=="svc_pdf")
async def svc_pdf(cb: types.CallbackQuery):
    user = cb.from_user
    await bot.answer_callback_query(cb.id)
    files = list_files_by_type("document")
    if not files:
        await bot.send_message(user.id, "No PDFs available yet. Admin can /addfile", reply_markup=back_menu_kb(user.id))
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for fid, title in files:
        kb.add(InlineKeyboardButton(title or "No title", callback_data=f"sendfile_{fid}"))
    await bot.send_message(user.id, "PDF Library:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data=="svc_music")
async def svc_music(cb: types.CallbackQuery):
    user = cb.from_user
    await bot.answer_callback_query(cb.id)
    files = list_files_by_type("audio")
    if not files:
        await bot.send_message(user.id, "No audio files available yet. Admin can /addfile", reply_markup=back_menu_kb(user.id))
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for fid, title in files:
        kb.add(InlineKeyboardButton(title or "No title", callback_data=f"sendfile_{fid}"))
    await bot.send_message(user.id, "Music Library:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data.startswith("sendfile_"))
async def send_file(cb: types.CallbackQuery):
    fid = cb.data.split("_",1)[1]
    rec = get_file_record(fid)
    if not rec:
        await bot.answer_callback_query(cb.id, text="File not found")
        return
    tg_file_id, ftype, title = rec
    # send according to type
    try:
        if ftype == "document":
            await bot.send_document(cb.from_user.id, tg_file_id, caption=title or "")
        elif ftype in ("audio","voice"):
            await bot.send_audio(cb.from_user.id, tg_file_id, caption=title or "")
        elif ftype == "video":
            await bot.send_video(cb.from_user.id, tg_file_id, caption=title or "")
        else:
            await bot.send_message(cb.from_user.id, "Unknown file type.")
    except Exception as e:
        await bot.send_message(cb.from_user.id, f"Error sending file: {e}")
    # update stats
    update_stats(cb.from_user.id, f"send_{ftype}")
    # show options: favorite / back
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("⭐ Add to Favorites", callback_data=f"fav_add_{fid}"))
    kb.add(InlineKeyboardButton(LANG[get_user_lang(cb.from_user.id)]["back"], callback_data="back"))
    await bot.send_message(cb.from_user.id, "Options:", reply_markup=kb)
    await bot.answer_callback_query(cb.id)

@dp.callback_query_handler(lambda c: c.data.startswith("fav_add_"))
async def fav_add(cb: types.CallbackQuery):
    fid = cb.data.split("_",2)[2]
    add_favorite(cb.from_user.id, fid)
    await bot.answer_callback_query(cb.id, text="Added to favorites ✅")
    await bot.send_message(cb.from_user.id, "You can view favorites from the main menu.", reply_markup=back_menu_kb(cb.from_user.id))

@dp.callback_query_handler(lambda c: c.data=="svc_fav")
async def svc_fav(cb: types.CallbackQuery):
    user = cb.from_user
    await bot.answer_callback_query(cb.id)
    favs = get_favorites(user.id)
    if not favs:
        await bot.send_message(user.id, "You have no favorites yet.", reply_markup=back_menu_kb(user.id))
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for fid, title in favs:
        kb.add(InlineKeyboardButton(title or "No title", callback_data=f"sendfile_{fid}"))
    await bot.send_message(user.id, "Your favorites:", reply_markup=kb)

# Upload & Convert: user will send a video file to bot after choosing this service
PENDING_CONVERT = {}  # user_id -> expected action

@dp.callback_query_handler(lambda c: c.data=="svc_upload_convert")
async def svc_upload_convert(cb: types.CallbackQuery):
    await bot.answer_callback_query(cb.id)
    PENDING_CONVERT[cb.from_user.id] = "video_to_mp3"
    await bot.send_message(cb.from_user.id, "Please send a video file (as a file, not external link). Bot will convert it to MP3 locally and return the audio.", reply_markup=back_menu_kb(cb.from_user.id))

@dp.message_handler(content_types=types.ContentType.VIDEO)
async def handle_video(msg: types.Message):
    if PENDING_CONVERT.get(msg.from_user.id) != "video_to_mp3":
        return  # ignore unsolicited videos
    # download video
    await msg.reply("Received. Downloading and converting locally...")
    video_file = await msg.video.get_file()
    local_video_path = Path(f"tmp/{msg.from_user.id}_{video_file.file_id}.mp4")
    local_video_path.parent.mkdir(exist_ok=True)
    await video_file.download(destination_file=local_video_path)
    # convert with ffmpeg to mp3
    out_mp3 = local_video_path.with_suffix(".mp3")
    try:
        subprocess.check_call([
            "ffmpeg", "-y", "-i", str(local_video_path),
            "-vn", "-ab", "192k", "-ar", "44100", str(out_mp3)
        ])
        # send audio
        with out_mp3.open("rb") as f:
            sent = await bot.send_audio(msg.from_user.id, f, caption="Here is your MP3 (converted).")
        # store in DB as audio (we can store tg file_id by using sent.audio.file_id)
        tg_fid = sent.audio.file_id
        add_file_record(tg_fid, "audio", msg.video.file_name or "Converted MP3", msg.from_user.id)
        update_stats(msg.from_user.id, "video_convert")
        await msg.reply("Conversion done and saved to library ✅", reply_markup=back_menu_kb(msg.from_user.id))
    except Exception as e:
        await msg.reply(f"Conversion failed: {e}")
    finally:
        try:
            local_video_path.unlink(missing_ok=True)
            out_mp3.unlink(missing_ok=True)
        except Exception:
            pass
        PENDING_CONVERT.pop(msg.from_user.id, None)

# Re-encode audio service
PENDING_REENCODE = {}  # user -> expecting audio

@dp.callback_query_handler(lambda c: c.data=="svc_reencode")
async def svc_reencode(cb: types.CallbackQuery):
    PENDING_REENCODE[cb.from_user.id] = "await_audio"
    await bot.answer_callback_query(cb.id)
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("128k", callback_data="br_128"))
    kb.add(InlineKeyboardButton("192k", callback_data="br_192"))
    kb.add(InlineKeyboardButton("256k", callback_data="br_256"))
    kb.add(InlineKeyboardButton(LANG[get_user_lang(cb.from_user.id)]["back"], callback_data="back"))
    await bot.send_message(cb.from_user.id, "Send an audio file (or voice). Then choose bitrate.", reply_markup=kb)

USER_TEMP_AUDIO = {}  # user_id -> local path

@dp.message_handler(content_types=[types.ContentType.AUDIO, types.ContentType.VOICE])
async def capture_audio(msg: types.Message):
    if PENDING_REENCODE.get(msg.from_user.id) != "await_audio":
        return
    # download
    await msg.reply("Audio received — downloading...")
    file_obj = msg.audio if msg.audio else msg.voice
    f = await file_obj.get_file()
    local = Path(f"tmp/{msg.from_user.id}_{f.file_id}.{file_obj.mime_type.split('/')[-1]}")
    local.parent.mkdir(exist_ok=True)
    await f.download(destination_file=local)
    USER_TEMP_AUDIO[msg.from_user.id] = local
    await msg.reply("Now choose bitrate (e.g., 192k) from the menu.")

@dp.callback_query_handler(lambda c: c.data.startswith("br_"))
async def do_reencode(cb: types.CallbackQuery):
    user = cb.from_user
    if user.id not in USER_TEMP_AUDIO:
        await bot.answer_callback_query(cb.id, text="No audio uploaded yet.")
        return
    bitrate = cb.data.split("_")[1]
    local_path = USER_TEMP_AUDIO.pop(user.id)
    outp = local_path.with_suffix(".reenc.mp3")
    await bot.answer_callback_query(cb.id)
    try:
        subprocess.check_call(["ffmpeg","-y","-i", str(local_path), "-b:a", bitrate, str(outp)])
        with outp.open("rb") as f:
            sent = await bot.send_audio(user.id, f, caption=f"Re-encoded to {bitrate}")
        # store file
        add_file_record(sent.audio.file_id, "audio", f"Re-encoded {bitrate}", user.id)
        update_stats(user.id, "reencode_audio")
        await bot.send_message(user.id, "Saved to library.", reply_markup=back_menu_kb(user.id))
    except Exception as e:
        await bot.send_message(user.id, f"Re-encode failed: {e}")
    finally:
        local_path.unlink(missing_ok=True)
        outp.unlink(missing_ok=True)

# Playlists simple flow
@dp.callback_query_handler(lambda c: c.data=="svc_playlist")
async def svc_playlist(cb: types.CallbackQuery):
    user = cb.from_user
    await bot.answer_callback_query(cb.id)
    pls = list_playlists(user.id)
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("➕ Create playlist", callback_data="pl_create"))
    for pid, name in pls:
        kb.add(InlineKeyboardButton(name, callback_data=f"pl_open_{pid}"))
    kb.add(InlineKeyboardButton(LANG[get_user_lang(user.id)]["back"], callback_data="back"))
    await bot.send_message(user.id, "Your playlists:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data=="pl_create")
async def pl_create(cb: types.CallbackQuery):
    await bot.answer_callback_query(cb.id)
    await bot.send_message(cb.from_user.id, "Send playlist name (text).")
    # next message handler will capture -> use simple state via dict
    PENDING_CONVERT[cb.from_user.id] = "await_playlist_name"

@dp.message_handler(lambda m: PENDING_CONVERT.get(m.from_user.id)=="await_playlist_name", content_types=types.ContentType.TEXT)
async def get_playlist_name(msg: types.Message):
    name = msg.text.strip()[:80]
    pid = create_playlist(msg.from_user.id, name)
    PENDING_CONVERT.pop(msg.from_user.id, None)
    await msg.reply(f"Created playlist '{name}'. Use /addtoplaylist to add files (replying to a file message).", reply_markup=back_menu_kb(msg.from_user.id))

@dp.message_handler(commands=["addtoplaylist"])
async def cmd_add_to_playlist(msg: types.Message):
    # admin or user: expects reply to a file and playlist id in text
    if not msg.reply_to_message:
        await msg.reply("Reply to a file message and send playlist ID or name in the command text: /addtoplaylist <playlist_id or name>")
        return
    parts = msg.text.split(maxsplit=1)
    if len(parts) < 2:
        await msg.reply("Provide playlist id or name after command.")
        return
    identifier = parts[1].strip()
    # find playlist by id or name for this user
    cur.execute("SELECT id FROM playlists WHERE user_id=? AND (id=? OR name=?)", (msg.from_user.id, identifier, identifier))
    row = cur.fetchone()
    if not row:
        await msg.reply("Playlist not found.")
        return
    pid = row[0]
    # get file_id from replied message
    rm = msg.reply_to_message
    # determine file type
    fid_of_msg = None
    if rm.document:
        tg_id = rm.document.file_id
        title = rm.document.file_name
        ftype = "document"
    elif rm.audio:
        tg_id = rm.audio.file_id
        title = rm.audio.title or "audio"
        ftype = "audio"
    elif rm.video:
        tg_id = rm.video.file_id
        title = rm.video.file_name or "video"
        ftype = "video"
    elif rm.voice:
        tg_id = rm.voice.file_id
        title = "voice"
        ftype = "voice"
    else:
        await msg.reply("Replied message doesn't contain a supported file.")
        return
    # Add to files DB if not exists by checking tg_file_id
    cur.execute("SELECT id FROM files WHERE tg_file_id=?", (tg_id,))
    r = cur.fetchone()
    if r:
        fid_of_msg = r[0]
    else:
        fid_of_msg = add_file_record(tg_id, ftype, title, msg.from_user.id)
    add_to_playlist(pid, fid_of_msg)
    await msg.reply("Added to playlist ✅")

# Admin commands
@dp.message_handler(commands=["addfile"])
async def cmd_addfile(msg: types.Message):
    # Admin must reply to a message with file (document/audio/video/voice)
    if msg.from_user.id != ADMIN_ID:
        return
    if not msg.reply_to_message:
        await msg.reply("Reply to a message that contains the file you want to add to library.")
        return
    rm = msg.reply_to_message
    if rm.document:
        tg_id = rm.document.file_id
        title = rm.document.file_name
        ftype = "document"
    elif rm.audio:
        tg_id = rm.audio.file_id
        title = rm.audio.title or rm.audio.file_name or "audio"
        ftype = "audio"
    elif rm.video:
        tg_id = rm.video.file_id
        title = rm.video.file_name or "video"
        ftype = "video"
    elif rm.voice:
        tg_id = rm.voice.file_id
        title = "voice"
        ftype = "voice"
    else:
        await msg.reply("Replied message doesn't contain a supported file type.")
        return
    fid = add_file_record(tg_id, ftype, title, msg.from_user.id)
    await msg.reply(f"Added to library with id: {fid}")

@dp.message_handler(commands=["listfiles"])
async def cmd_listfiles(msg: types.Message):
    if msg.from_user.id != ADMIN_ID:
        return
    cur.execute("SELECT id, title, file_type FROM files ORDER BY added_at DESC LIMIT 100")
    rows = cur.fetchall()
    text = "Files (latest 100):\n"
    for r in rows:
        text += f"{r[0]} | {r[2]} | {r[1]}\n"
    await msg.reply(text or "No files.")

@dp.message_handler(commands=["stats"])
async def cmd_stats(msg: types.Message):
    if msg.from_user.id != ADMIN_ID:
        return
    rows = get_aggregate_stats()
    text = "Bot Stats:\n"
    for svc, cnt in rows:
        text += f"{svc}: {cnt}\n"
    await msg.reply(text or "No stats yet.")

# A simple handler for main menu entry
@dp.message_handler(commands=["menu"])
async def cmd_menu(msg: types.Message):
    await msg.reply(LANG[get_user_lang(msg.from_user.id)]["menu"], reply_markup=main_menu_kb(msg.from_user.id))

# Fallback: show menu on text
@dp.message_handler(content_types=types.ContentType.TEXT)
async def default_text(msg: types.Message):
    txt = msg.text.strip().lower()
    if txt in ("/start", "start"):
        await cmd_start(msg)
        return
    # if user types 'menu'
    await msg.reply(LANG[get_user_lang(msg.from_user.id)]["menu"], reply_markup=main_menu_kb(msg.from_user.id))

# Run
if __name__ == "__main__":
    # Ensure tmp dir exists
    Path("tmp").mkdir(exist_ok=True)
    logger.info("Bot starting...")
    executor.start_polling(dp, skip_updates=True)
