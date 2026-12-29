# handlers/news_monitor.py

import html
import sqlite3
import hashlib
from datetime import timedelta, datetime, timezone

from aiogram import Router, Bot
from aiogram.types import Message, LinkPreviewOptions
from aiogram.exceptions import TelegramBadRequest
from utils.config import MEDPHYSPRO_CHANNEL_ID, MEDPHYSPRO_GROUP_ID, DB_PATH, MEDPHYSPRO_CHANNEL_USERNAME
from utils.logger import get_logger
from utils.sender import send_content_to_group
from utils.topics import resolve_topic_id_by_keywords

router = Router()
logger = get_logger("news")  # ← вместо "news_monitor"
logger.info("[NEWS_MONITOR] news_monitor.py загружен")

def init_forwarded_news_table():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS forwarded_news (
                message_id INTEGER PRIMARY KEY,
                content_hash TEXT NOT NULL,
                group_msg_id INTEGER,
                forwarded_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

def hash_message_content(message: Message) -> str:
    content = (message.text or "") + (message.caption or "")
    # Добавляем уникальные идентификаторы для медиа, чтобы избежать одинаковых хешей для постов без текста
    if message.photo:
        content += message.photo[-1].file_unique_id
    elif message.video:
        content += message.video.file_unique_id
    elif message.document:
        content += message.document.file_unique_id
    elif message.audio:
        content += message.audio.file_unique_id
    elif message.voice:
        content += message.voice.file_unique_id
    elif message.animation:
        content += message.animation.file_unique_id
    elif message.sticker:
        content += message.sticker.file_unique_id
    elif message.video_note:
        content += message.video_note.file_unique_id
    elif message.poll:
        content += message.poll.question + ''.join(opt.text for opt in message.poll.options)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()

def is_hash_already_forwarded(content_hash: str) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM forwarded_news WHERE content_hash = ?", (content_hash,))
        result = cursor.fetchone()
        return result is not None

def save_forwarded_news(message_id: int, content_hash: str, group_msg_id: int = None):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO forwarded_news (message_id, content_hash, group_msg_id)
            VALUES (?, ?, ?)
        """, (message_id, content_hash, group_msg_id))
        conn.commit()

def get_group_msg_id(message_id: int) -> int | None:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT group_msg_id FROM forwarded_news WHERE message_id = ?", (message_id,))
        result = cursor.fetchone()
        return result[0] if result else None

def contains_deleted_marker(text: str | None) -> bool:
    return text and "deleted" in text.lower()

init_forwarded_news_table()


@router.channel_post()
async def forward_news(message: Message, bot: Bot):
    if message.chat.id != MEDPHYSPRO_CHANNEL_ID:
        return

    content_hash = hash_message_content(message)

    if is_hash_already_forwarded(content_hash):
        logger.info(f"[NEWS] Пропущено по хешу: message_id={message.message_id}")
        return

    thread_id = resolve_topic_id_by_keywords(message)
    suffix = f"\n\nИсточник: @{html.escape(MEDPHYSPRO_CHANNEL_USERNAME)}"

    try:
        sent_messages = await send_content_to_group(  # Переименовал в sent_messages для ясности
            message=message,
            bot=bot,
            chat_id=MEDPHYSPRO_GROUP_ID,
            thread_id=thread_id,
            suffix=suffix,
            disable_web_page_preview=True,
        )

        if not sent_messages:
            logger.warning(
                f"[NEWS] Неизвестный тип сообщения: message_id={message.message_id}, content_type={message.content_type}")
            return

        # Сохраняем ID первого сообщения (или все, если save_forwarded_news поддерживает list)
        group_msg_id = sent_messages[0].message_id
        save_forwarded_news(message.message_id, content_hash, group_msg_id=group_msg_id)

        # Если частей >1, логируем все IDs
        ids_str = ", ".join(str(m.message_id) for m in sent_messages)
        logger.info(f"[NEWS] Отправлено: message_id={message.message_id}, group_msg_ids=[{ids_str}]")

    except Exception as e:
        logger.exception(f"[NEWS] Ошибка при отправке: {e}")

@router.edited_channel_post()
async def handle_edited_news(message: Message, bot: Bot):
    group_msg_id = get_group_msg_id(message.message_id)
    if not group_msg_id:
        logger.info(f"[NEWS] Нет group_msg_id для message_id={message.message_id}")
        return

    # Удаление по пустому содержимому или маркеру "deleted"
    if (
        not message.text and not message.caption
    ) or (
        contains_deleted_marker(message.text) or contains_deleted_marker(message.caption)
    ):
        try:
            await bot.delete_message(chat_id=MEDPHYSPRO_GROUP_ID, message_id=group_msg_id)
            logger.info(f"[NEWS] Удалено сообщение в группе: message_id={group_msg_id} (маркер или пустое)")
        except Exception as e:
            logger.error(f"[NEWS] Ошибка при удалении: {e}")
        return

    suffix = f"\n\nИсточник: @{html.escape(MEDPHYSPRO_CHANNEL_USERNAME)}"

    try:
        if message.text:
            text = message.html_text
            if suffix not in text:
                text += suffix

            await bot.edit_message_text(
                chat_id=MEDPHYSPRO_GROUP_ID,
                message_id=group_msg_id,
                text=text,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        elif message.caption:
            caption = message.html_text
            if suffix not in caption:
                caption += suffix

            await bot.edit_message_caption(
                chat_id=MEDPHYSPRO_GROUP_ID,
                message_id=group_msg_id,
                caption=caption,
                parse_mode="HTML"
            )
        else:
            logger.warning(f"[NEWS] Не удалось отредактировать: message_id={message.message_id} — нет текста или caption")
            return

        logger.info(f"[NEWS] Обновлено сообщение: message_id={message.message_id}")
    except TelegramBadRequest as e:
        logger.warning(f"[NEWS] Ошибка Telegram при редактировании: {e}")
    except Exception as e:
        logger.exception(f"[NEWS] Неожиданная ошибка при редактировании: {e}")

def cleanup_forwarded_news(days: int = 7):
    threshold = datetime.now(timezone.utc) - timedelta(days=days)
    db_threshold = threshold.strftime("%Y-%m-%d %H:%M:%S")

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM forwarded_news WHERE forwarded_at < ?", (db_threshold,))
        deleted = cursor.rowcount
        conn.commit()

    logger.debug(f"[DB] Очистка новостей: удалено {deleted} записей старше {db_threshold}")
