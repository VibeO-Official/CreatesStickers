"""
StickerGift — Telegram-бот для создания стикеров из фото и GIF из видео, GIF и кружков.
Готовый GIF можно по желанию превратить в анимированный стикер.

Запуск:
    python python.py
или двойной клик по start.bat
"""

import asyncio
import io
import logging
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramUnauthorizedError,
)
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputProfilePhotoStatic,
    InputSticker,
    Message,
)

# Чтобы русский текст в логах нормально читался в любой консоли/файле
for _stream in (sys.stdout, sys.stderr):
    with suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("StickerGift")
logging.getLogger("aiogram.event").setLevel(logging.WARNING)

# ==========================================
# CONFIG
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    raise SystemExit(
        "❌ BOT_TOKEN не найден!\n"
        "Создай файл .env рядом с python.py и добавь строку:\n"
        "BOT_TOKEN=твой_токен_от_BotFather"
    )

ADMIN_IDS = {
    int(part)
    for part in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if part.strip().isdigit()
}

REMBG_MODEL = (os.getenv("REMBG_MODEL") or "u2net").strip()
FFMPEG_PATH = (os.getenv("FFMPEG_PATH") or "").strip()
DB_PATH = BASE_DIR / "stickers.db"

BOT_NAME = "CreatesStickers"
VERSION = "2.2"
BOT_USERNAME = "StickersGifts_bot"  # обновится после get_me()

SHORT_DESCRIPTION = "Стикеры из твоих фото и настоящие GIF из видео."
BOT_DESCRIPTION = (
    "StickerGift превращает твои фото в стикеры, а видео, GIF и кружки — в настоящие GIF.\n\n"
    "• Фото → стикер с удалением фона или с оригинальным фоном\n"
    "• GIF, видео и кружки → анимированный GIF (файл .gif)\n"
    "• Любой GIF можно превратить в стикер одной кнопкой\n"
    "• Личные наборы стикеров для каждого пользователя\n\n"
    "Нажми «Начать», чтобы попробовать."
)

MAX_TELEGRAM_DOWNLOAD = 20 * 1024 * 1024  # лимит Bot API на скачивание файла
MAX_VIDEO_STICKER_BYTES = 256 * 1024  # лимит Telegram на video-стикер
MAX_GIF_BYTES = 12 * 1024 * 1024  # комфортный размер GIF для отправки в Telegram
VIDEO_STICKER_SECONDS = 3.0
STICKER_SIZE = 512

OUTLINE_THICKNESS = 15  # нечётное число, радиус обводки = 7 px
OUTLINE_MARGIN = 5

PENDING_TTL = 60 * 60  # сколько секунд ждём выбора действия для фото
GIF_TTL = 60 * 60  # сколько хранится последний GIF для кнопки «Сделать стикером»

EMOJIS = ["✨", "😀", "😂", "❤️", "🔥", "👍", "😎", "🥳", "😍", "🤩", "💯", "🎉"]
DEFAULT_EMOJI = "✨"

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True,
    ),
)
dp = Dispatcher()


# ==========================================
# TEXTS
# ==========================================

START_TEXT = (
    "👋 <b>StickerGift</b> — стикеры из твоих фото и настоящие GIF из видео\n\n"
    "📸 <b>Стикер из фото</b> — удалю фон и добавлю обводку или сохраню оригинальный фон\n"
    "🎬 <b>GIF</b> — настоящий анимированный GIF из GIF, видео или кружка\n\n"
    "Выбери действие или просто отправь фото / GIF / видео:"
)

NEW_STICKER_TEXT = (
    "✨ <b>Новый стикер</b>\n\n"
    "📸 Отправь фото — предложу удалить фон или оставить как есть, "
    "а также выбрать обводку и эмодзи.\n\n"
    "Жду твоё фото 👇"
)

NEW_GIF_TEXT = (
    "🎬 <b>Новый GIF</b>\n\n"
    "Отправь <b>GIF</b>, видео или кружок — возьму первые 3 секунды "
    "и пришлю готовый анимированный <b>GIF-файл</b> (.gif).\n"
    "А если захочешь — из него можно сделать стикер одной кнопкой ✨\n\n"
    "Жду твой GIF или видео 👇"
)

PHOTO_PROMPT_TEXT = (
    "📸 <b>Фото получено</b>\n\n"
    "✂️ <b>Удалить фон</b> — вырежу объект и добавлю белую обводку\n"
    "🖼 <b>Оставить фон</b> — сохраню фон; неквадратные фото дополню размытым фоном\n\n"
    "Ниже — обводка и эмодзи для стикера:"
)

HELP_TEXT = (
    "❓ <b>Помощь</b>\n\n"
    "<b>Стикеры из фото</b>\n"
    "• /newSticker или просто фото — обычный стикер\n"
    "• Для фото доступны: удаление фона, обводка, выбор эмодзи\n\n"
    "<b>GIF</b>\n"
    "• /newGIF или просто GIF / видео / кружок — настоящий анимированный GIF\n"
    "• Берутся первые 3 секунды, результат приходит как GIF-файл (.gif)\n"
    "• Кнопка «✨ Сделать стикером» добавит GIF в набор анимированных стикеров\n\n"
    "<b>Команды</b>\n"
    "/start — главное меню\n"
    "/newSticker — создать стикер\n"
    "/newGIF — создать GIF\n"
    "/mysets — мои наборы\n"
    "/cancel — отменить действие\n"
    "/help — помощь\n\n"
    "💡 Совет: фон лучше всего удаляется на фото с одним крупным объектом."
)

ABOUT_TEXT = (
    "ℹ️ <b>StickerGift</b> · версия {version}\n\n"
    "Стикеры из твоих фото и настоящие GIF из видео.\n\n"
    "• Фото → стикер 512×512 (WebP)\n"
    "• GIF, видео, кружки → анимированный GIF (.gif)\n"
    "• Кнопка «Сделать стикером» → стикер WebM (VP9) в набор\n"
    "• Личные наборы стикеров для каждого пользователя\n\n"
    "Удаление фона: rembg ({model}) · GIF/видео: FFmpeg · Графика: Pillow"
).format(version=VERSION, model=REMBG_MODEL)


# ==========================================
# DATABASE
# ==========================================

CREATE_USERS_SQL = """
CREATE TABLE users (
    user_id INTEGER PRIMARY KEY,
    static_set TEXT,
    video_set TEXT,
    first_name TEXT,
    username TEXT,
    static_count INTEGER NOT NULL DEFAULT 0,
    video_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_active TEXT
)
"""

CREATE_META_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
)
"""


class Database:
    """Небольшая обёртка над SQLite с потокобезопасным доступом."""

    PACK_COLUMNS = ("static_set", "video_set")

    NEEDED_COLUMNS = {
        "static_set",
        "video_set",
        "first_name",
        "username",
        "static_count",
        "video_count",
        "created_at",
        "last_active",
    }

    def __init__(self, path: Path):
        self._lock = threading.Lock()
        # isolation_level=None — управляем транзакциями вручную,
        # чтобы миграция схемы была атомарной (DDL тоже откатывается при ошибке)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @staticmethod
    def _copy_from_old(conn: sqlite3.Connection, old_columns: set[str], source: str) -> None:
        """Переносит данные из старой таблицы в новую схему users."""
        static_parts = []
        if "static_set" in old_columns:
            static_parts.append("static_set")
        if "set_name" in old_columns:
            static_parts.append("set_name")
        if len(static_parts) >= 2:
            static_expr = f"COALESCE({', '.join(static_parts)})"
        elif static_parts:
            static_expr = static_parts[0]
        else:
            static_expr = "NULL"

        def column_or(name: str, default: str) -> str:
            return name if name in old_columns else default

        conn.execute(
            f"""
            INSERT OR IGNORE INTO users (
                user_id, static_set, video_set, first_name, username,
                static_count, video_count, created_at, last_active
            )
            SELECT
                user_id,
                {static_expr},
                {column_or("video_set", "NULL")},
                {column_or("first_name", "NULL")},
                {column_or("username", "NULL")},
                {column_or("static_count", "0")},
                {column_or("video_count", "0")},
                {column_or("created_at", "CURRENT_TIMESTAMP")},
                {column_or("last_active", "NULL")}
            FROM {source}
            """
        )

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(CREATE_META_SQL)
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }

                if "users" not in tables and "users_old" not in tables:
                    conn.execute(CREATE_USERS_SQL)
                    conn.execute("COMMIT")
                    return

                if "users" in tables:
                    columns = {
                        row[1] for row in conn.execute("PRAGMA table_info(users)")
                    }
                else:
                    columns = set()

                # Незавершённая миграция: осталась таблица users_old
                if "users_old" in tables:
                    old_columns = {
                        row[1] for row in conn.execute("PRAGMA table_info(users_old)")
                    }
                    if "users" not in tables:
                        conn.execute("ALTER TABLE users_old RENAME TO users")
                        columns = old_columns
                    else:
                        self._copy_from_old(conn, old_columns, source="users_old")
                        conn.execute("DROP TABLE users_old")
                        conn.execute("COMMIT")
                        logger.info("База данных восстановлена после прерванной миграции.")
                        return

                if self.NEEDED_COLUMNS.issubset(columns):
                    conn.execute("COMMIT")
                    return

                # Миграция старой базы в актуальную схему
                conn.execute("ALTER TABLE users RENAME TO users_tmp_old")
                conn.execute(CREATE_USERS_SQL)
                self._copy_from_old(conn, columns, source="users_tmp_old")
                conn.execute("DROP TABLE users_tmp_old")
                conn.execute("COMMIT")
                logger.info("База данных обновлена до новой схемы.")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def upsert_user(self, user_id: int, first_name: str, username: str | None) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (user_id, first_name, username, last_active)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    first_name = excluded.first_name,
                    username = excluded.username,
                    last_active = CURRENT_TIMESTAMP
                """,
                (user_id, first_name, username),
            )

    def get_user(self, user_id: int) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()

    def get_pack_name(self, user_id: int, column: str) -> str | None:
        if column not in self.PACK_COLUMNS:
            raise ValueError(column)
        with self._lock:
            row = self._conn.execute(
                f"SELECT {column} FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row[0] if row and row[0] else None

    def all_pack_names(self, column: str) -> list[str]:
        if column not in self.PACK_COLUMNS:
            raise ValueError(column)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {column} FROM users WHERE {column} IS NOT NULL"
            ).fetchall()
            return [row[0] for row in rows if row[0]]

    def set_pack_name(self, user_id: int, column: str, name: str) -> None:
        if column not in self.PACK_COLUMNS:
            raise ValueError(column)
        with self._lock:
            self._conn.execute(
                f"""
                INSERT INTO users (user_id, {column}, last_active)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    {column} = excluded.{column},
                    last_active = CURRENT_TIMESTAMP
                """,
                (user_id, name),
            )

    def _increment_counter(self, user_id: int, column: str) -> None:
        with self._lock:
            self._conn.execute(
                f"""
                INSERT INTO users (user_id, {column}, last_active)
                VALUES (?, 1, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    {column} = {column} + 1,
                    last_active = CURRENT_TIMESTAMP
                """,
                (user_id,),
            )

    def increment_stickers(self, user_id: int, pack_type: str) -> None:
        self._increment_counter(
            user_id, "static_count" if pack_type == "static" else "video_count"
        )

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
            return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def stats(self) -> dict:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS users,
                    COALESCE(SUM(static_count), 0) AS static_stickers,
                    COALESCE(SUM(video_count), 0) AS video_stickers,
                    COALESCE(SUM(CASE WHEN static_set IS NOT NULL THEN 1 ELSE 0 END), 0) AS static_packs,
                    COALESCE(SUM(CASE WHEN video_set IS NOT NULL THEN 1 ELSE 0 END), 0) AS video_packs
                FROM users
                """
            ).fetchone()
            return dict(row)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


db = Database(DB_PATH)


# ==========================================
# STATE
# ==========================================

# user_id -> {"bytes": ..., "outline": bool, "emoji": str, "ts": float, "busy": bool}
pending_photos: dict[int, dict] = {}
# user_id -> {"gif": bytes, "ts": float, "busy": bool}
last_gifs: dict[int, dict] = {}
_warmup_task: asyncio.Task | None = None


class UserFacingError(Exception):
    """Ошибка, текст которой можно показать пользователю как есть."""


def _cleanup_caches() -> None:
    now = time.time()
    for uid in [u for u, s in pending_photos.items() if now - s["ts"] > PENDING_TTL]:
        pending_photos.pop(uid, None)
    for uid in [u for u, g in last_gifs.items() if now - g["ts"] > GIF_TTL]:
        last_gifs.pop(uid, None)


# ==========================================
# KEYBOARDS
# ==========================================

def photo_keyboard(state: dict) -> InlineKeyboardMarkup:
    emoji_buttons = [
        InlineKeyboardButton(
            text=(f"· {emoji} ·" if state.get("emoji") == emoji else emoji),
            callback_data=f"photo:emoji:{index}",
        )
        for index, emoji in enumerate(EMOJIS)
    ]
    outline_label = "⚪ Обводка: вкл" if state.get("outline", True) else "⚫ Обводка: выкл"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✂️ Удалить фон", callback_data="photo:cut", style="primary")],
            [InlineKeyboardButton(text="🖼 Оставить фон", callback_data="photo:keep", style="success")],
            [InlineKeyboardButton(text=outline_label, callback_data="photo:toggle_outline")],
            emoji_buttons[:6],
            emoji_buttons[6:],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="photo:cancel", style="danger")],
        ]
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✨ Новый стикер", callback_data="sg:newsticker", style="primary"),
                InlineKeyboardButton(text="🎬 Новый GIF", callback_data="sg:newgif", style="success"),
            ],
            [
                InlineKeyboardButton(text="🎨 Мои наборы", callback_data="menu:mysets", style="primary"),
                InlineKeyboardButton(text="❓ Помощь", callback_data="menu:help", style="primary"),
            ],
            [InlineKeyboardButton(text="ℹ️ О боте", callback_data="menu:about")],
        ]
    )


def new_sticker_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎬 Новый GIF", callback_data="sg:newgif", style="success"),
                InlineKeyboardButton(text="🎨 Мои наборы", callback_data="menu:mysets", style="primary"),
            ],
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu:home")],
        ]
    )


def new_gif_keyboard(video_set: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if video_set:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎨 Мой набор анимированных стикеров",
                    url=f"https://t.me/addstickers/{video_set}",
                    style="success",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(text="✨ Новый стикер", callback_data="sg:newsticker", style="primary"),
            InlineKeyboardButton(text="🎨 Мои наборы", callback_data="menu:mysets", style="primary"),
        ]
    )
    rows.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def gif_result_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✨ Сделать стикером", callback_data="gif:tosticker", style="success")],
            [
                InlineKeyboardButton(text="🎬 Ещё GIF", callback_data="sg:newgif", style="primary"),
                InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"),
            ],
        ]
    )


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="menu:home")]
        ]
    )


def about_keyboard() -> InlineKeyboardMarkup:
    share_text = "StickerGift — стикеры из фото и настоящие GIF из видео"
    share_url = (
        "https://t.me/share/url?url="
        + quote(f"https://t.me/{BOT_USERNAME}", safe="")
        + "&text="
        + quote(share_text, safe="")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎬 Попробовать GIF", callback_data="sg:newgif", style="success")],
            [InlineKeyboardButton(text="📤 Поделиться ботом", url=share_url, style="primary")],
            [InlineKeyboardButton(text="⬅️ В меню", callback_data="menu:home")],
        ]
    )


def open_pack_keyboard(set_name: str, text: str = "🎨 Открыть набор стикеров") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, url=f"https://t.me/addstickers/{set_name}", style="primary")],
            [
                InlineKeyboardButton(text="🎬 Ещё GIF", callback_data="sg:newgif", style="success"),
                InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home"),
            ],
        ]
    )


# ==========================================
# PHOTO PROCESSING
# ==========================================

_rembg_session = None
_rembg_lock = threading.Lock()


def get_rembg_session():
    """Ленивая загрузка модели rembg (при первом использовании)."""
    global _rembg_session
    if _rembg_session is None:
        with _rembg_lock:
            if _rembg_session is None:
                from rembg import new_session

                logger.info("Загружаю модель удаления фона «%s»...", REMBG_MODEL)
                started = time.time()
                try:
                    _rembg_session = new_session(REMBG_MODEL)
                except Exception:
                    logger.exception("Не удалось загрузить модель rembg «%s»", REMBG_MODEL)
                    raise
                logger.info(
                    "Модель «%s» готова за %.1f с", REMBG_MODEL, time.time() - started
                )
    return _rembg_session


def _remove_background(image_bytes: bytes) -> bytes:
    from rembg import remove

    return remove(image_bytes, session=get_rembg_session())


def _open_rgba(image_bytes: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(image_bytes))
    image = ImageOps.exif_transpose(image)
    return image.convert("RGBA")


def _square_with_blurred_background(image: Image.Image) -> Image.Image:
    """Делает квадрат 512×512: фон — размытая заливка, фото целиком поверх."""
    width, height = image.size
    if width == height:
        return image.resize((STICKER_SIZE, STICKER_SIZE), Image.Resampling.LANCZOS)

    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2

    background = image.crop((left, top, left + side, top + side)).resize(
        (STICKER_SIZE, STICKER_SIZE), Image.Resampling.LANCZOS
    )
    background = background.filter(ImageFilter.GaussianBlur(28))
    shade = Image.new("RGBA", (STICKER_SIZE, STICKER_SIZE), (0, 0, 0, 55))
    background = Image.alpha_composite(background, shade)

    foreground = image.copy()
    foreground.thumbnail((STICKER_SIZE, STICKER_SIZE), Image.Resampling.LANCZOS)
    background.alpha_composite(
        foreground,
        ((STICKER_SIZE - foreground.width) // 2, (STICKER_SIZE - foreground.height) // 2),
    )
    return background


def make_static_sticker(image_bytes: bytes, remove_background: bool, outline: bool = True) -> bytes:
    """Создаёт статический стикер 512×512 WebP."""
    if remove_background:
        cutout = _remove_background(image_bytes)
        image = Image.open(io.BytesIO(cutout)).convert("RGBA")

        # Обрезаем прозрачные поля вокруг объекта
        alpha = image.getchannel("A")
        bbox = alpha.point(lambda value: 255 if value > 16 else 0).getbbox()
        if bbox:
            image = image.crop(bbox)

        if outline:
            max_side = STICKER_SIZE - 2 * ((OUTLINE_THICKNESS // 2) + OUTLINE_MARGIN)
        else:
            max_side = STICKER_SIZE - 28

        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

        canvas = Image.new("RGBA", (STICKER_SIZE, STICKER_SIZE), (0, 0, 0, 0))
        canvas.alpha_composite(
            image,
            ((STICKER_SIZE - image.width) // 2, (STICKER_SIZE - image.height) // 2),
        )

        if outline:
            alpha = canvas.getchannel("A")
            expanded = alpha.filter(ImageFilter.MaxFilter(OUTLINE_THICKNESS))
            outline_alpha = ImageChops.subtract(expanded, alpha)

            outline_layer = Image.new(
                "RGBA", (STICKER_SIZE, STICKER_SIZE), (255, 255, 255, 255)
            )
            outline_layer.putalpha(outline_alpha)
            canvas = Image.alpha_composite(outline_layer, canvas)
    else:
        image = _open_rgba(image_bytes)
        canvas = _square_with_blurred_background(image)

    output = io.BytesIO()
    canvas.save(output, format="WEBP", quality=95, method=6)
    return output.getvalue()


# ==========================================
# GRAPHICS (аватар бота)
# ==========================================

def _radial_glow(
    size: int,
    center: tuple[float, float],
    radius: float,
    color: tuple[int, int, int],
    max_alpha: int,
) -> Image.Image:
    small = 160
    cx, cy, r = center[0] * small, center[1] * small, radius * small
    alpha_small = Image.new("L", (small, small), 0)
    px = alpha_small.load()
    for y in range(small):
        for x in range(small):
            dist = math.hypot(x - cx, y - cy) / r
            if dist < 1.0:
                px[x, y] = int(max_alpha * (1.0 - dist) ** 2)
    alpha = alpha_small.resize((size, size), Image.Resampling.BICUBIC)
    layer = Image.new("RGBA", (size, size), (*color, 0))
    layer.putalpha(alpha)
    return layer


def _star_points(cx: float, cy: float, r: float, s: int, inner_ratio: float = 0.28):
    inner = r * inner_ratio
    pts = [
        (cx, cy - r),
        (cx + inner, cy - inner),
        (cx + r, cy),
        (cx + inner, cy + inner),
        (cx, cy + r),
        (cx - inner, cy + inner),
        (cx - r, cy),
        (cx - inner, cy - inner),
    ]
    return [(x * s, y * s) for x, y in pts]


def make_bot_avatar() -> bytes:
    """Рисует аватар бота 640×640: стикер с подарочной коробкой на градиенте."""
    s = 2
    size = 640 * s

    strip = Image.new("RGB", (1, size))
    px = strip.load()
    top, bottom = (59, 130, 246), (124, 58, 237)
    for y in range(size):
        t = y / (size - 1)
        px[0, y] = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    canvas = strip.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")
    canvas = Image.alpha_composite(canvas, _radial_glow(size, (0.25, 0.15), 0.8, (255, 255, 255), 58))
    canvas = Image.alpha_composite(canvas, _radial_glow(size, (0.85, 0.95), 0.72, (0, 0, 40), 55))

    def b(x0, y0, x1, y1):
        return (x0 * s, y0 * s, x1 * s, y1 * s)

    layer = Image.new("RGBA", (440 * s, 440 * s), (0, 0, 0, 0))

    # Тень стикера
    shadow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(b(66, 80, 386, 400), radius=72 * s, fill=(10, 15, 60, 95))
    shadow = shadow.filter(ImageFilter.GaussianBlur(14 * s))
    layer = Image.alpha_composite(layer, shadow)

    d = ImageDraw.Draw(layer)
    # Белый стикер
    d.rounded_rectangle(b(60, 52, 380, 372), radius=72 * s, fill=(255, 255, 255, 255))
    # Загнутый уголок
    d.polygon([(380 * s, 296 * s), (380 * s, 372 * s), (304 * s, 372 * s)], fill=(0, 0, 0, 0))
    d.polygon([(304 * s, 372 * s), (380 * s, 296 * s), (322 * s, 322 * s)], fill=(216, 212, 255, 255))
    d.line([(304 * s, 372 * s), (380 * s, 296 * s)], fill=(198, 192, 246, 255), width=3 * s)

    # Подарочная коробка
    gold = (255, 209, 102, 255)
    d.rounded_rectangle(b(126, 215, 314, 330), radius=18 * s, fill=(239, 62, 91, 255))
    d.rounded_rectangle(b(112, 180, 328, 232), radius=14 * s, fill=(255, 92, 119, 255))
    d.rectangle(b(204, 180, 236, 330), fill=gold)
    d.rectangle(b(112, 196, 328, 216), fill=gold)
    d.ellipse(b(150, 146, 212, 190), fill=gold)
    d.ellipse(b(228, 146, 290, 190), fill=gold)
    d.ellipse(b(202, 158, 238, 194), fill=(255, 181, 60, 255))

    rotated = layer.rotate(-6, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(
        rotated,
        (int(320 * s - rotated.width / 2), int(324 * s - rotated.height / 2)),
    )

    # Искры
    sparkle = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sparkle)
    for cx, cy, r, color in (
        (512, 146, 40, (255, 232, 130)),
        (126, 500, 26, (255, 255, 255)),
        (540, 488, 18, (255, 232, 130)),
    ):
        sd.polygon(_star_points(cx, cy, r, s, 0.26), fill=(*color, 255))
    canvas = Image.alpha_composite(canvas, sparkle)

    output = io.BytesIO()
    canvas.convert("RGB").resize((640, 640), Image.Resampling.LANCZOS).save(
        output, format="PNG", optimize=True
    )
    return output.getvalue()


# ==========================================
# VIDEO / GIF CONVERSION
# ==========================================

def find_ffmpeg() -> str:
    """Ищет ffmpeg: .env → PATH → встроенный в imageio-ffmpeg."""
    candidates: list[str] = []
    if FFMPEG_PATH:
        candidates.append(FFMPEG_PATH)

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        candidates.append(system_ffmpeg)

    try:
        import imageio_ffmpeg

        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass

    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate

    raise UserFacingError(
        "FFmpeg не найден. Установи его командой:\n"
        "<code>pip install imageio-ffmpeg</code>\n"
        "или укажи путь к ffmpeg.exe в переменной FFMPEG_PATH в .env"
    )


def convert_video_to_sticker(video_bytes: bytes) -> bytes:
    """
    Конвертирует видео/GIF/кружок в Telegram video-стикер (WebM, VP9, альфа-канал).
    Берёт первые 3 секунды и подбирает битрейт так, чтобы уложиться в 256 КБ.
    """
    ffmpeg = find_ffmpeg()
    last_error = "неизвестная ошибка"
    produced_any = False

    # (fps, bitrate, maxrate, bufsize, cpu-used)
    attempts = [
        (30, "260k", "340k", "560k", "4"),
        (24, "160k", "210k", "340k", "4"),
        (18, "110k", "150k", "240k", "4"),
        (14, "80k", "110k", "180k", "5"),
        (12, "60k", "80k", "130k", "5"),
    ]

    with tempfile.TemporaryDirectory() as temp_dir:
        input_path = Path(temp_dir) / "input_video"
        output_path = Path(temp_dir) / "sticker.webm"
        input_path.write_bytes(video_bytes)

        for fps, bitrate, maxrate, bufsize, cpu_used in attempts:
            if output_path.exists():
                output_path.unlink()

            video_filter = (
                f"fps={fps},"
                "scale=512:512:force_original_aspect_ratio=decrease:flags=lanczos,"
                "format=rgba,"
                "pad=512:512:(ow-iw)/2:(oh-ih)/2:color=0x00000000,"
                "format=yuva420p"
            )
            command = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", str(input_path),
                "-t", str(VIDEO_STICKER_SECONDS),
                "-an",
                "-vf", video_filter,
                "-c:v", "libvpx-vp9",
                "-deadline", "good",
                "-cpu-used", cpu_used,
                "-b:v", bitrate,
                "-maxrate", maxrate,
                "-bufsize", bufsize,
                "-auto-alt-ref", "0",
                "-metadata:s:v:0", "alpha_mode=1",
                "-f", "webm",
                str(output_path),
            ]

            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                )
            except subprocess.TimeoutExpired:
                last_error = "FFmpeg слишком долго обрабатывал видео"
                continue
            except OSError as error:
                raise RuntimeError(f"Не удалось запустить FFmpeg: {error}") from error

            if result.returncode != 0 or not output_path.exists():
                last_error = (result.stderr or "FFmpeg не создал файл").strip()[-800:]
                continue

            produced_any = True
            sticker_bytes = output_path.read_bytes()
            if len(sticker_bytes) <= MAX_VIDEO_STICKER_BYTES:
                return sticker_bytes

            last_error = (
                f"получилось {len(sticker_bytes) // 1024} КБ "
                f"при {fps} fps / {bitrate}"
            )

    if produced_any:
        raise UserFacingError(
            "Видео не помещается в лимит Telegram (256 КБ) даже после сжатия. "
            "Попробуй видео покороче или с меньшим количеством деталей/движения."
        )

    raise RuntimeError(f"FFmpeg не смог обработать видео: {last_error[:300]}")


def convert_video_to_gif(video_bytes: bytes) -> bytes:
    """
    Конвертирует видео/GIF/кружок в настоящий анимированный GIF (image/gif).
    Берёт первые 3 секунды и подбирает FPS/размер так, чтобы файл был не слишком тяжёлым.
    """
    ffmpeg = find_ffmpeg()
    last_error = "неизвестная ошибка"
    produced_any = False

    # (fps, сторона квадрата в пикселях, цветов в палитре)
    attempts = [
        (15, 480, 256),
        (12, 400, 256),
        (10, 340, 192),
        (8, 280, 128),
    ]

    with tempfile.TemporaryDirectory() as temp_dir:
        input_path = Path(temp_dir) / "input_media"
        output_path = Path(temp_dir) / "animation.gif"
        input_path.write_bytes(video_bytes)

        for fps, size, colors in attempts:
            if output_path.exists():
                output_path.unlink()

            graph = (
                f"trim=duration={VIDEO_STICKER_SECONDS},setpts=PTS-STARTPTS,"
                f"fps={fps},"
                f"scale={size}:{size}:force_original_aspect_ratio=decrease:flags=lanczos,"
                "split[s0][s1];"
                f"[s0]palettegen=max_colors={colors}:stats_mode=diff[p];"
                "[s1][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle"
            )
            command = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", str(input_path),
                "-t", str(VIDEO_STICKER_SECONDS),
                "-an",
                "-filter_complex", graph,
                "-loop", "0",
                "-f", "gif",
                str(output_path),
            ]

            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                )
            except subprocess.TimeoutExpired:
                last_error = "FFmpeg слишком долго обрабатывал видео"
                continue
            except OSError as error:
                raise RuntimeError(f"Не удалось запустить FFmpeg: {error}") from error

            if result.returncode != 0 or not output_path.exists():
                last_error = (result.stderr or "FFmpeg не создал файл").strip()[-800:]
                continue

            produced_any = True
            gif_bytes = output_path.read_bytes()
            if gif_bytes[:6] in (b"GIF87a", b"GIF89a") and len(gif_bytes) <= MAX_GIF_BYTES:
                return gif_bytes

            last_error = (
                f"получилось {len(gif_bytes) // 1024} КБ "
                f"при {fps} fps / {size}px"
            )

    if produced_any:
        raise UserFacingError(
            "GIF получился слишком большим. Попробуй видео покороче "
            "или с меньшим количеством деталей/движения."
        )

    raise RuntimeError(f"FFmpeg не смог обработать видео: {last_error[:300]}")


# ==========================================
# TELEGRAM HELPERS
# ==========================================

async def download_file_bytes(file_id: str, file_size: int | None = None) -> bytes:
    if file_size and file_size > MAX_TELEGRAM_DOWNLOAD:
        raise UserFacingError(
            "Файл больше 20 МБ — Telegram не даёт ботам скачивать такие файлы.\n"
            "Отправь фото как обычное изображение, а видео — покороче или в меньшем качестве."
        )

    buffer = io.BytesIO()
    await bot.download(file_id, destination=buffer)
    data = buffer.getvalue()
    if not data:
        raise RuntimeError("Telegram вернул пустой файл")
    return data


async def render_view(
    chat_id: int,
    text: str,
    keyboard: InlineKeyboardMarkup | None,
    edit_message: Message | None = None,
) -> None:
    """Редактирует сообщение (текст или подпись к фото), а если нельзя — отправляет новое."""
    if edit_message is not None:
        try:
            if edit_message.text:
                await edit_message.edit_text(text, reply_markup=keyboard)
            elif edit_message.caption is not None:
                await edit_message.edit_caption(caption=text, reply_markup=keyboard)
            else:
                await bot.send_message(chat_id, text, reply_markup=keyboard)
            return
        except TelegramBadRequest as error:
            message = (error.message or "").lower()
            if "message is not modified" in message:
                return
            # иначе просто отправим новое сообщение
    await bot.send_message(chat_id, text, reply_markup=keyboard)


async def add_sticker_to_pack(
    user_id: int,
    sticker_bytes: bytes,
    pack_type: str,
    emoji: str = DEFAULT_EMOJI,
) -> str:
    """Добавляет стикер в личный набор пользователя, создавая новый при необходимости."""
    me = await bot.me()
    username = me.username

    column = "static_set" if pack_type == "static" else "video_set"
    letter = "s" if pack_type == "static" else "v"
    title = (
        "StickerGift ✨"
        if pack_type == "static"
        else "StickerGift Animated 🎬"
    )
    sticker_format = "static" if pack_type == "static" else "video"
    filename = "sticker.webp" if pack_type == "static" else "sticker.webm"

    def make_sticker() -> InputSticker:
        return InputSticker(
            sticker=BufferedInputFile(sticker_bytes, filename=filename),
            emoji_list=[emoji],
            format=sticker_format,
        )

    candidates: list[str] = []
    saved_name = db.get_pack_name(user_id, column)
    if saved_name:
        candidates.append(saved_name)
    for index in range(1, 8):
        suffix = "" if index == 1 else str(index)
        candidate = f"sg{user_id}{letter}{suffix}_by_{username}"
        if candidate not in candidates:
            candidates.append(candidate)

    last_error: Exception | None = None

    for name in candidates:
        # 1. Пытаемся добавить стикер в существующий набор
        try:
            await bot.add_sticker_to_set(user_id=user_id, name=name, sticker=make_sticker())
            db.set_pack_name(user_id, column, name)
            return name
        except TelegramBadRequest as error:
            last_error = error
            description = (error.message or "").upper()
            if "STICKERS_TOO_MUCH" in description or "TOO MANY" in description:
                # Набор заполнен (120 стикеров) — пробуем следующий
                continue
            # Набора нет / он не наш / другая проблема — пробуем создать

        # 2. Создаём новый набор с этим именем
        try:
            await bot.create_new_sticker_set(
                user_id=user_id,
                name=name,
                title=title,
                stickers=[make_sticker()],
                sticker_type="regular",
            )
            db.set_pack_name(user_id, column, name)
            return name
        except TelegramBadRequest as error:
            last_error = error
            continue

    raise last_error or RuntimeError("Не удалось добавить стикер ни в один набор")


def _is_rembg_error(error: Exception) -> bool:
    module = type(error).__module__.split(".")[0]
    text = str(error).lower()
    return module in {"rembg", "onnxruntime", "pooch"} or "rembg" in text or "u2net" in text


# ==========================================
# MIDDLEWARE (учёт пользователей)
# ==========================================

class UserTrackingMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is not None and not user.is_bot:
            try:
                db.upsert_user(user.id, user.first_name or "", user.username)
            except Exception:
                logger.exception("Не удалось сохранить пользователя %s в БД", user.id)
        return await handler(event, data)


dp.message.outer_middleware(UserTrackingMiddleware())
dp.callback_query.outer_middleware(UserTrackingMiddleware())


# ==========================================
# VIEWS
# ==========================================

def build_sets_view(user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    user = db.get_user(user_id)
    static_set = user["static_set"] if user else None
    video_set = user["video_set"] if user else None

    if not static_set and not video_set:
        return (
            "🎨 <b>Мои наборы</b>\n\n"
            "У тебя пока нет наборов стикеров.\n"
            "Отправь мне фото, GIF или видео — и первый набор появится автоматически! 📸",
            None,
        )

    lines = ["🎨 <b>Твои наборы StickerGift</b>", ""]
    buttons = []
    if static_set:
        lines.append(f"📸 Обычные стикеры: <b>{user['static_count']}</b> шт.")
        buttons.append(
            [
                InlineKeyboardButton(
                    text="📸 Открыть набор обычных стикеров",
                    url=f"https://t.me/addstickers/{static_set}",
                    style="primary",
                )
            ]
        )
    if video_set:
        lines.append(f"🎬 Анимированные стикеры (из GIF): <b>{user['video_count']}</b> шт.")
        buttons.append(
            [
                InlineKeyboardButton(
                    text="🎬 Открыть набор анимированных стикеров",
                    url=f"https://t.me/addstickers/{video_set}",
                    style="success",
                )
            ]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def show_new_sticker(chat_id: int, user_id: int, edit_message: Message | None = None) -> None:
    pending_photos.pop(user_id, None)
    await render_view(chat_id, NEW_STICKER_TEXT, new_sticker_keyboard(), edit_message)


async def show_new_gif(chat_id: int, user_id: int, edit_message: Message | None = None) -> None:
    pending_photos.pop(user_id, None)
    video_set = db.get_pack_name(user_id, "video_set")
    await render_view(chat_id, NEW_GIF_TEXT, new_gif_keyboard(video_set), edit_message)


def send_photo_prompt(message: Message, image_bytes: bytes) -> None:
    _cleanup_caches()
    user_id = message.from_user.id
    state = {
        "bytes": image_bytes,
        "outline": True,
        "emoji": DEFAULT_EMOJI,
        "ts": time.time(),
        "busy": False,
    }
    pending_photos[user_id] = state
    return message.answer(PHOTO_PROMPT_TEXT, reply_markup=photo_keyboard(state))


# ==========================================
# COMMANDS
# ==========================================

@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer(START_TEXT, reply_markup=main_menu_keyboard())


@dp.message(Command("newsticker", ignore_case=True))
async def cmd_new_sticker(message: Message) -> None:
    await show_new_sticker(message.chat.id, message.from_user.id)


@dp.message(Command("newgif", "newgift", ignore_case=True))
async def cmd_new_gif(message: Message) -> None:
    # /newGIF — основной вариант; /newGift оставлен как псевдоним на случай привычки
    await show_new_gif(message.chat.id, message.from_user.id)


@dp.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=main_menu_keyboard())


@dp.message(Command("mysets"))
async def my_sets(message: Message) -> None:
    text, keyboard = build_sets_view(message.from_user.id)
    await message.answer(text, reply_markup=keyboard)


@dp.message(Command("cancel"))
async def cancel(message: Message) -> None:
    user_id = message.from_user.id
    pending_photos.pop(user_id, None)
    last_gifs.pop(user_id, None)
    await message.answer(
        "❌ Действие отменено. Отправь фото, GIF или видео, когда будешь готов.",
        reply_markup=main_menu_keyboard(),
    )


@dp.message(Command("stats"))
async def stats_command(message: Message) -> None:
    if not ADMIN_IDS:
        await message.answer(
            "⚙️ Админ-команды не настроены. Добавь свой ID в <code>ADMIN_IDS</code> в .env."
        )
        return
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Команда доступна только администратору бота.")
        return

    stats = db.stats()
    await message.answer(
        "📊 <b>Статистика StickerGift</b>\n\n"
        f"👥 Пользователей: <b>{stats['users']}</b>\n"
        f"📸 Обычных стикеров: <b>{stats['static_stickers']}</b>\n"
        f"🎬 Анимированных стикеров (из GIF): <b>{stats['video_stickers']}</b>\n\n"
        f"🎨 Обычных наборов: <b>{stats['static_packs']}</b>\n"
        f"🎞 Наборов анимированных стикеров: <b>{stats['video_packs']}</b>"
    )


@dp.message(Command("syncprofile"))
async def sync_profile_command(message: Message) -> None:
    """Админ-команда: заново применяет имя и описание бота из настроек."""
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Команда доступна только администратору бота.")
        return
    ok = await setup_profile(force=True)
    if ok:
        await message.answer(
            f"✅ Профиль бота обновлён: {BOT_NAME}, описание и аватар."
        )
    else:
        await message.answer(
            "⚠️ Не все поля профиля удалось обновить — подробности в логе бота."
        )


# ==========================================
# MENU CALLBACKS
# ==========================================

@dp.callback_query(F.data.startswith("menu:"))
async def menu_callback(query: CallbackQuery) -> None:
    action = (query.data or "").split(":", 1)[1]
    user_id = query.from_user.id
    chat_id = query.message.chat.id if query.message else user_id

    if action == "home":
        text, keyboard = START_TEXT, main_menu_keyboard()
    elif action == "help":
        text, keyboard = HELP_TEXT, back_keyboard()
    elif action == "about":
        text, keyboard = ABOUT_TEXT, about_keyboard()
    elif action == "mysets":
        text, extra = build_sets_view(user_id)
        rows = list(extra.inline_keyboard) if extra else []
        rows.append([InlineKeyboardButton(text="⬅️ Назад в меню", callback_data="menu:home")])
        keyboard = InlineKeyboardMarkup(inline_keyboard=rows)
    else:
        await query.answer()
        return

    await query.answer()
    await render_view(chat_id, text, keyboard, query.message)


@dp.callback_query(F.data.startswith("sg:"))
async def flow_callback(query: CallbackQuery) -> None:
    action = (query.data or "").split(":", 1)[1]
    user_id = query.from_user.id
    chat_id = query.message.chat.id if query.message else user_id

    if action == "newsticker":
        await query.answer("✨ Новый стикер")
        await show_new_sticker(chat_id, user_id, edit_message=query.message)
    elif action in ("newgif", "newgift"):
        await query.answer("🎬 Новый GIF")
        # старые сообщения с кнопкой «открытка» тоже ведут в GIF-режим
        await show_new_gif(chat_id, user_id, edit_message=query.message)
    else:
        await query.answer()


@dp.callback_query(F.data == "gif:tosticker")
async def gif_to_sticker_callback(query: CallbackQuery) -> None:
    """Превращает последний созданный GIF в анимированный стикер."""
    user_id = query.from_user.id
    chat_id = query.message.chat.id if query.message else user_id
    gif = last_gifs.get(user_id)

    if not gif or time.time() - gif["ts"] > GIF_TTL:
        last_gifs.pop(user_id, None)
        await query.answer("GIF устарел — отправь GIF или видео заново 🎬", show_alert=True)
        return
    if gif.get("busy"):
        await query.answer("⏳ Уже делаю стикер из этого GIF")
        return

    gif["busy"] = True
    await query.answer("✨ Делаю стикер...")
    try:
        sticker_bytes = await asyncio.to_thread(convert_video_to_sticker, gif["gif"])
        set_name = await add_sticker_to_pack(user_id, sticker_bytes, "video", DEFAULT_EMOJI)
        db.increment_stickers(user_id, "video")
        gif["ts"] = time.time()

        await bot.send_sticker(
            chat_id=chat_id,
            sticker=BufferedInputFile(sticker_bytes, filename="sticker.webm"),
        )
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "✅ <b>Стикер из GIF готов!</b>\n\n"
                "Он добавлен в твой набор анимированных стикеров."
            ),
            reply_markup=open_pack_keyboard(set_name, "🎬 Открыть набор стикеров"),
        )
    except Exception as error:
        logger.exception("Не удалось сделать стикер из GIF (user_id=%s)", user_id)
        if isinstance(error, UserFacingError):
            text = f"❌ {error}"
        else:
            text = "❌ Не удалось сделать стикер из GIF. Попробуй ещё раз."
        with suppress(TelegramBadRequest):
            await bot.send_message(chat_id, text)
    finally:
        gif["busy"] = False


@dp.callback_query(F.data.startswith("gift:"))
async def legacy_gift_callback(query: CallbackQuery) -> None:
    """Кнопки из старых сообщений с открытками ведут в GIF-режим."""
    user_id = query.from_user.id
    chat_id = query.message.chat.id if query.message else user_id
    await query.answer("Открытки заменены на GIF 🎬")
    await show_new_gif(chat_id, user_id, edit_message=query.message)


# ==========================================
# PHOTO RECEIVING
# ==========================================

async def handle_image_bytes(message: Message, image_bytes: bytes) -> None:
    """Фото всегда превращается в статический стикер."""
    await send_photo_prompt(message, image_bytes)


@dp.message(F.photo)
async def handle_photo(message: Message) -> None:
    photo = message.photo[-1]
    try:
        image_bytes = await download_file_bytes(photo.file_id, photo.file_size)
    except UserFacingError as error:
        await message.answer(f"❌ {error}")
        return
    except Exception:
        logger.exception("Не удалось скачать фото (user_id=%s)", message.from_user.id)
        await message.answer("❌ Не удалось скачать фото. Попробуй отправить его ещё раз.")
        return

    await handle_image_bytes(message, image_bytes)


# ==========================================
# PHOTO CALLBACKS
# ==========================================

@dp.callback_query(F.data.startswith("photo:"))
async def photo_callback(query: CallbackQuery) -> None:
    user_id = query.from_user.id
    action = (query.data or "").split(":", 1)[1]
    message = query.message

    state = pending_photos.get(user_id)
    if state and time.time() - state["ts"] > PENDING_TTL:
        pending_photos.pop(user_id, None)
        state = None

    if action == "cancel":
        pending_photos.pop(user_id, None)
        await query.answer("Отменено")
        if message:
            with suppress(TelegramBadRequest):
                await message.edit_text(
                    "❌ Создание стикера отменено.\n"
                    "Отправь новое фото или видео, когда будешь готов."
                )
        return

    if state is None:
        await query.answer("Фото устарело. Отправь его заново.", show_alert=True)
        if message:
            with suppress(TelegramBadRequest):
                await message.edit_text("⌛ Это фото уже неактуально. Отправь новое фото.")
        return

    if action == "toggle_outline":
        state["outline"] = not state["outline"]
        if message:
            with suppress(TelegramBadRequest):
                await message.edit_reply_markup(reply_markup=photo_keyboard(state))
        await query.answer(
            "Обводка включена ⚪" if state["outline"] else "Обводка выключена ⚫"
        )
        return

    if action.startswith("emoji:"):
        try:
            index = int(action.split(":", 1)[1])
        except ValueError:
            index = -1
        if 0 <= index < len(EMOJIS):
            state["emoji"] = EMOJIS[index]
            if message:
                with suppress(TelegramBadRequest):
                    await message.edit_reply_markup(reply_markup=photo_keyboard(state))
            await query.answer(f"Эмодзи стикера: {state['emoji']}")
        else:
            await query.answer()
        return

    if action in ("cut", "keep"):
        if state.get("busy"):
            await query.answer("⏳ Это фото уже обрабатывается")
            return
        state["busy"] = True
        await process_photo(query, state, remove_background=(action == "cut"))
        return

    await query.answer()


async def process_photo(query: CallbackQuery, state: dict, remove_background: bool) -> None:
    user_id = query.from_user.id
    message = query.message
    chat_id = message.chat.id if message else user_id

    await query.answer("✂️ Удаляю фон..." if remove_background else "🖼 Готовлю стикер...")

    if message:
        with suppress(TelegramBadRequest):
            await message.edit_text(
                "⏳ Удаляю фон и рисую обводку..."
                if remove_background
                else "⏳ Обрабатываю фотографию...",
                reply_markup=None,
            )

    try:
        sticker_bytes = await asyncio.to_thread(
            make_static_sticker,
            state["bytes"],
            remove_background,
            state["outline"],
        )

        set_name = await add_sticker_to_pack(
            user_id,
            sticker_bytes,
            "static",
            state["emoji"],
        )
        db.increment_stickers(user_id, "static")

        if pending_photos.get(user_id) is state:
            pending_photos.pop(user_id, None)

        if message:
            with suppress(TelegramBadRequest):
                await message.delete()

        await bot.send_sticker(
            chat_id=chat_id,
            sticker=BufferedInputFile(sticker_bytes, filename="sticker.webp"),
        )
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "✅ <b>Стикер готов!</b>\n\n"
                "Отправь следующее фото — или сделай GIF командой /newGIF 🎬"
            ),
            reply_markup=open_pack_keyboard(set_name),
        )

    except Exception as error:
        logger.exception("Не удалось создать стикер (user_id=%s)", user_id)
        state["busy"] = False

        if remove_background and _is_rembg_error(error):
            text = (
                "❌ Не удалось удалить фон: модель ещё загружается или недоступна.\n\n"
                "Попробуй ещё раз через минуту или нажми «🖼 Оставить фон»."
            )
        elif isinstance(error, UserFacingError):
            text = f"❌ {error}"
        elif isinstance(error, TelegramUnauthorizedError):
            text = "❌ Ошибка авторизации бота. Проверь BOT_TOKEN в .env."
        else:
            text = (
                "❌ Не удалось создать стикер.\n"
                "Попробуй другое фото или нажми «🖼 Оставить фон»."
            )

        if message:
            with suppress(TelegramBadRequest):
                await message.edit_text(text, reply_markup=photo_keyboard(state))


# ==========================================
# GIF / VIDEO / VIDEO NOTE RECEIVING
# ==========================================

def _is_gif_message(message: Message) -> bool:
    """GIF в Telegram приходит как animation или как документ image/gif."""
    if message.animation is not None:
        return True
    document = message.document
    if document is None:
        return False
    mime = (document.mime_type or "").lower()
    filename = (document.file_name or "").lower()
    return mime == "image/gif" or filename.endswith(".gif")


@dp.message(F.video | F.animation | F.video_note)
async def handle_video(message: Message) -> None:
    media = message.video or message.animation or message.video_note
    await process_video_message(message, media)


async def process_video_message(message: Message, media) -> None:
    user_id = message.from_user.id
    chat_id = message.chat.id
    kind = "GIF" if _is_gif_message(message) else "Видео"
    status = await message.answer(
        f"🎬 <b>{kind} получен!</b>\n\n"
        "⏳ Создаю настоящий анимированный GIF (первые 3 секунды)..."
    )

    try:
        video_bytes = await download_file_bytes(media.file_id, getattr(media, "file_size", None))

        gif_bytes = await asyncio.to_thread(convert_video_to_gif, video_bytes)

        _cleanup_caches()
        last_gifs[user_id] = {"gif": gif_bytes, "ts": time.time(), "busy": False}

        with suppress(TelegramBadRequest):
            await status.delete()

        await bot.send_animation(
            chat_id=chat_id,
            animation=BufferedInputFile(gif_bytes, filename="sticker_gift.gif"),
            caption=(
                "🎉 <b>GIF готов!</b>\n\n"
                "Отправь ещё GIF или видео — или сделай из него стикер кнопкой ниже ✨"
            ),
            reply_markup=gif_result_keyboard(),
        )

    except Exception as error:
        logger.exception("Не удалось создать GIF (user_id=%s)", user_id)

        if isinstance(error, UserFacingError):
            text = f"❌ {error}"
        elif isinstance(error, TelegramUnauthorizedError):
            text = "❌ Ошибка авторизации бота. Проверь BOT_TOKEN в .env."
        elif "FFmpeg" in str(error):
            text = (
                "❌ Не удалось обработать файл: он повреждён или формат не поддерживается.\n"
                "Попробуй другой GIF или видео (MP4, MOV, WebM, GIF)."
            )
        else:
            text = (
                "❌ Не удалось создать GIF.\n\n"
                "Проверь, что GIF или видео не повреждены, и попробуй ещё раз."
            )

        with suppress(TelegramBadRequest):
            await status.edit_text(text)


# ==========================================
# DOCUMENTS (фото/видео, отправленные файлом)
# ==========================================

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi", ".gif")


@dp.message(F.document)
async def handle_document(message: Message) -> None:
    document = message.document
    mime = (document.mime_type or "").lower()
    filename = (document.file_name or "").lower()

    if mime == "image/gif" or filename.endswith(".gif") or mime.startswith("video/") or filename.endswith(VIDEO_EXTENSIONS):
        await process_video_message(message, document)
        return

    if mime.startswith("image/") or filename.endswith(IMAGE_EXTENSIONS):
        try:
            image_bytes = await download_file_bytes(document.file_id, document.file_size)
        except UserFacingError as error:
            await message.answer(f"❌ {error}")
            return
        except Exception:
            logger.exception("Не удалось скачать фото-документ (user_id=%s)", message.from_user.id)
            await message.answer("❌ Не удалось скачать файл. Попробуй отправить его ещё раз.")
            return

        await handle_image_bytes(message, image_bytes)
        return

    await message.answer(
        "🤔 Этот файл я обработать не могу.\n"
        "Отправь фото (JPG/PNG/WebP), GIF или видео (MP4/MOV/WebM)."
    )


# ==========================================
# FALLBACK / ERRORS
# ==========================================

@dp.message()
async def fallback_message(message: Message) -> None:
    if message.sticker:
        await message.answer(
            "😎 Это уже стикер! А я делаю такие из фото, GIF и видео — "
            "просто отправь мне фото или GIF / видео."
        )
    elif message.text:
        await message.answer(
            "🤔 Я понимаю только фото, GIF и видео.\n\n"
            "📸 Отправь фото — сделаю обычный стикер\n"
            "🎬 Отправь GIF или видео — сделаю настоящий анимированный GIF\n\n"
            "Команды: /newSticker, /newGIF, /start, /help, /mysets",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="✨ Новый стикер", callback_data="sg:newsticker", style="primary"),
                        InlineKeyboardButton(text="🎬 Новый GIF", callback_data="sg:newgif", style="success"),
                    ],
                    [InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home")],
                ]
            ),
        )
    else:
        await message.answer(
            "🤔 Не могу обработать такой тип файла. Отправь фото, GIF или видео!"
        )


@dp.errors()
async def on_error(event: ErrorEvent) -> bool:
    logger.exception("Необработанная ошибка: %s", event.exception)
    return True


# ==========================================
# RUN
# ==========================================

async def setup_profile(force: bool = False) -> bool:
    """Обновляет описание и аватар бота в Telegram.

    По умолчанию выполняется один раз (флаг profile_v3 в БД): ручные изменения
    профиля, сделанные владельцем в приложении Telegram, не перезаписываются
    при каждом запуске бота. Имя бота без force не трогается — его владелец
    меняет сам. Принудительно применить брендинг заново — /syncprofile.
    Лимиты Telegram: короткое описание — 120 символов, полное — 512.
    """
    if not force and db.get_meta("profile_v3"):
        return True

    def avatar_photo() -> InputProfilePhotoStatic:
        return InputProfilePhotoStatic(
            photo=BufferedInputFile(make_bot_avatar(), filename="avatar.png")
        )

    updates = []
    if force:
        updates.append(("имя бота", lambda: bot.set_my_name(name=BOT_NAME)))
    updates += [
        ("короткое описание", lambda: bot.set_my_short_description(short_description=SHORT_DESCRIPTION)),
        ("описание", lambda: bot.set_my_description(description=BOT_DESCRIPTION)),
        ("аватар", lambda: bot.set_my_profile_photo(photo=avatar_photo())),
    ]
    all_ok = True
    for label, make_call in updates:
        try:
            await make_call()
        except Exception as error:
            all_ok = False
            logger.warning("Не удалось обновить %s: %s", label, error)

    if all_ok:
        db.set_meta("profile_v3", "1")
    return all_ok


async def sync_pack_titles() -> None:
    """Один раз переименовывает старые наборы в стиле StickerGift."""
    if db.get_meta("titles_v2"):
        return
    for column, title in (
        ("static_set", "StickerGift ✨"),
        ("video_set", "StickerGift Animated 🎬"),
    ):
        for name in db.all_pack_names(column):
            try:
                await bot.set_sticker_set_title(name=name, title=title)
            except TelegramBadRequest as error:
                logger.info("Не удалось переименовать набор %s: %s", name, error.message)
    db.set_meta("titles_v2", "1")


async def _warmup_rembg() -> None:
    """Заранее загружает модель, чтобы первое фото обрабатывалось быстрее."""
    try:
        await asyncio.to_thread(get_rembg_session)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.warning(
            "⚠️ Модель удаления фона не загрузилась заранее. "
            "Она попробует загрузиться при первом фото."
        )


async def main() -> None:
    global _warmup_task, BOT_USERNAME

    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        logger.error(
            "❌ Telegram отклонил BOT_TOKEN. Проверь токен в .env "
            "(новый токен можно получить у @BotFather)."
        )
        await bot.session.close()
        return
    except TelegramNetworkError as error:
        logger.error(
            "❌ Нет связи с Telegram: %s\nПроверь интернет (или VPN/прокси) и запусти бота снова.",
            error,
        )
        await bot.session.close()
        return

    BOT_USERNAME = me.username
    logger.info("Бот @%s (%s) запущен!", me.username, me.full_name)

    await setup_profile()
    await sync_pack_titles()

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="🏠 Главное меню"),
            BotCommand(command="newsticker", description="✨ Создать стикер"),
            BotCommand(command="newgif", description="🎬 Создать GIF"),
            BotCommand(command="mysets", description="🎨 Мои наборы"),
            BotCommand(command="cancel", description="❌ Отменить действие"),
            BotCommand(command="help", description="❓ Помощь"),
        ]
    )

    _warmup_task = asyncio.create_task(_warmup_rembg())
    try:
        logger.info("FFmpeg: %s", find_ffmpeg())
    except UserFacingError:
        logger.warning("⚠️ FFmpeg не найден — видео и GIF обрабатываться не будут.")

    try:
        await dp.start_polling(
            bot,
            drop_pending_updates=True,
            close_bot_session=False,
        )
    finally:
        if _warmup_task and not _warmup_task.done():
            _warmup_task.cancel()
            with suppress(asyncio.CancelledError):
                await _warmup_task
        await bot.session.close()
        db.close()
        logger.info("Бот остановлен. До встречи!")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
