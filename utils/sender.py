# utils/sender.py

import html
import re
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineKeyboardMarkup,
    InputMediaAnimation,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    LinkPreviewOptions,
    Message,
    MessageEntity,
)
from aiogram.client.default import Default
from utils.logger import get_logger

logger = get_logger("sender")
logger.info("[SENDER] sender.py загружен")

MAX_CAPTION = 1024
MAX_TEXT = 4096

def split_text(text: str, limit: int) -> list[str]:
    """Разбивает текст на части по limit символов."""
    return [text[i:i+limit] for i in range(0, len(text), limit)]

def utf16_len(s: str) -> int:
    """Возвращает длину строки в единицах UTF-16 (как ожидает Telegram API)."""
    return len(s.encode('utf-16-le')) // 2


def visible_html_utf16_len(html_text: str) -> int:
    """Returns UTF-16 length of visible text rendered from HTML (excluding tags and decoding entities)."""
    if not html_text:
        return 0
    return utf16_len(html.unescape(re.sub(r"<[^>]+>", "", html_text)))


def truncate_utf16(text: str, max_units: int) -> str:
    """Truncates plain text to at most max_units UTF-16 code units without splitting surrogate pairs."""
    if max_units <= 0 or not text:
        return ""
    if utf16_len(text) <= max_units:
        return text
    units = 0
    chars: list[str] = []
    for ch in text:
        ch_units = 2 if ord(ch) > 0xFFFF else 1
        if units + ch_units > max_units:
            break
        chars.append(ch)
        units += ch_units
    return "".join(chars)


def truncate_html_safe(html_text: str, plain_fallback: str, max_units: int) -> str:
    """Returns html_text if visible UTF-16 length fits; otherwise safely truncates plain text and escapes."""
    if visible_html_utf16_len(html_text) <= max_units:
        return html_text
    if max_units <= 0:
        return ""
    available = max(0, max_units - 1)
    source = plain_fallback if plain_fallback else html.unescape(re.sub(r"<[^>]+>", "", html_text or ""))
    return html.escape(truncate_utf16(source, available)) + "…"


def _split_plain_utf16(text: str, limit: int) -> list[str]:
    """Splits plain text into chunks of at most limit UTF-16 code units, preferring line/word boundaries."""
    if not text:
        return [""]
    chunks: list[str] = []
    remaining = text
    while remaining:
        if utf16_len(remaining) <= limit:
            chunks.append(remaining)
            break
        units = 0
        end = 0
        for idx, ch in enumerate(remaining):
            ch_units = 2 if ord(ch) > 0xFFFF else 1
            if units + ch_units > limit:
                break
            units += ch_units
            end = idx + 1
        if end == 0:
            end = 1
        split_at = end
        min_break = max(1, end // 2)
        nl = remaining.rfind("\n", min_break, end)
        sp = remaining.rfind(" ", min_break, end)
        if nl != -1:
            split_at = nl + 1
        elif sp != -1:
            split_at = sp + 1
        chunks.append(remaining[:split_at].rstrip(" "))
        remaining = remaining[split_at:]
    return chunks


def split_text_safe(text: str, limit: int, is_html: bool = False) -> list[str]:
    """Splits text respecting Telegram UTF-16 limits without tearing HTML tags."""
    if not is_html:
        return split_text(text, limit)
    if not text:
        return [""]
    if visible_html_utf16_len(text) <= limit:
        return [text]
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    return [html.escape(part) for part in _split_plain_utf16(plain, limit)]


_RELAY_HEADER_RE = re.compile(
    r"^(?:📨|✏️)\s+.*?\nID:\s*\n?<code>\d+</code>(?:\n{1,3}|$)",
    re.DOTALL,
)
_RELAY_AUTHOR_HTML_RE = re.compile(
    r'^(?:📨|✏️)\s+(?:<b>)?<a href="tg://user\?id=\d+">([^<]+)</a>',
    re.DOTALL,
)
_RELAY_AUTHOR_PLAIN_RE = re.compile(
    r"^(?:📨|✏️)\s+(?:Сообщение от\s+)?([^\n@]+?)(?:\s+\(@[A-Za-z0-9_]+\))?(?:\s+\(отредактировано\))?$"
)


def strip_relay_header_html(html_text: str) -> str:
    """Strips the admin-group relay header so relayed content can be published without sender metadata."""
    if not html_text:
        return ""
    return _RELAY_HEADER_RE.sub("", html_text, count=1)


def extract_relay_author_name(html_text: str, plain_text: str = "") -> str | None:
    """Extracts the author's display name (without ID or @username) from the relay header."""
    if html_text:
        match = _RELAY_AUTHOR_HTML_RE.match(html_text)
        if match:
            name = html.unescape(match.group(1)).strip()
            if name:
                return name
    if plain_text:
        first_line = plain_text.splitlines()[0].strip()
        match = _RELAY_AUTHOR_PLAIN_RE.match(first_line)
        if match:
            name = match.group(1).strip()
            if name:
                return name
    return None

def slice_entities(entities: list[MessageEntity] | None, start: int, end: int) -> list[MessageEntity]:
    """Пересчитывает entities для куска текста [start, end)."""
    new_entities = []
    for ent in entities or []:
        ent_start = ent.offset
        ent_end = ent.offset + ent.length

        # полностью внутри куска
        if ent_start >= start and ent_end <= end:
            new_entities.append(
                MessageEntity(
                    type=ent.type,
                    offset=ent_start - start,
                    length=ent.length,
                    url=ent.url,
                    user=ent.user,
                    language=ent.language
                )
            )
        # пересекает границу — обрезаем
        elif ent_start < end and ent_end > start:
            clipped_start = max(ent_start, start)
            clipped_end = min(ent_end, end)
            new_entities.append(
                MessageEntity(
                    type=ent.type,
                    offset=clipped_start - start,
                    length=clipped_end - clipped_start,
                    url=ent.url,
                    user=ent.user,
                    language=ent.language
                )
            )
    return new_entities

def shift_entities(entities: list[MessageEntity] | None, offset: int) -> list[MessageEntity]:
    """Смещает все entities на заданный offset."""
    if not entities or offset == 0:
        return entities or []
    
    new_entities = []
    for ent in entities:
        new_entities.append(
            MessageEntity(
                type=ent.type,
                offset=ent.offset + offset,
                length=ent.length,
                url=ent.url,
                user=ent.user,
                language=ent.language
            )
        )
    return new_entities

async def send_content_to_group(
    message: Message,
    bot: Bot,
    chat_id: int,
    prefix: str = "",
    prefix_entities: list[MessageEntity] | None = None,
    suffix: str = "",
    thread_id: int | None = None,
    parse_mode: str | None = "HTML",
    disable_web_page_preview: bool = False,
    override_html: str | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> list[Message]:
    """
    Универсальная пересылка сообщений в группу.
    Длинные подписи (>1024) и тексты (>4096) автоматически режутся.
    Сохраняет entities/caption_entities для форматирования и скрытых ссылок.
    Возвращает список всех отправленных сообщений.
    """
    logger.info(f"[SENDER] send_content_to_group: type={message.content_type}, chat_id={chat_id}, thread_id={thread_id}, suffix_len={len(suffix)}")

    def add_thread(kwargs: dict):
        if thread_id is not None:
            kwargs["message_thread_id"] = int(thread_id)
        return kwargs

    def add_text_kwargs(kwargs: dict):
        add_thread(kwargs)
        if disable_web_page_preview:
            kwargs["link_preview_options"] = LinkPreviewOptions(is_disabled=True)
        return kwargs

    def add_markup(kwargs: dict, include: bool = True):
        if include and reply_markup is not None:
            kwargs["reply_markup"] = reply_markup
        return kwargs

    raw_content = ""
    if override_html is not None:
        raw_content = override_html
    elif parse_mode == "HTML":
        # Используем встроенный метод aiogram для получения HTML-разметки
        # Он корректно обрабатывает и text, и caption.
        raw_content = message.html_text or ""
    else:
        raw_content = message.caption or message.text or ""

    base_text = prefix + raw_content + (suffix or "")
    
    # Если мы НЕ в режиме HTML, используем ручное смещение entities
    if parse_mode != "HTML":
        entities = prefix_entities or []
        original_entities = message.caption_entities or message.entities or []
        if original_entities:
            offset = utf16_len(prefix)
            entities.extend(shift_entities(original_entities, offset))
        
        if not entities:
            entities = None
    else:
        # В режиме HTML сущности уже "зашиты" в текст
        entities = None

    sent_messages: list[Message] = []
    has_media = bool(message.photo or message.video or message.document or message.audio or message.voice or message.animation or message.sticker or message.video_note)

    base_text_len = visible_html_utf16_len(base_text) if parse_mode == "HTML" else utf16_len(base_text)
    # Privacy guard: copy_message with empty caption keeps the source caption (which may contain the relay header).
    skip_copy_for_empty_override = override_html is not None and has_media and not base_text

    try:
        # Добавлено: Проверка на альбом (media group)
        if message.media_group_id and not skip_copy_for_empty_override:
            logger.info(f"[SENDER] Обнаружен альбом: media_group_id={message.media_group_id}")
            need_extra = bool(suffix and (base_text_len > MAX_CAPTION or not base_text.endswith(suffix)))
            # Используем copy_message для чистой отправки без плашки Forwarded
            sent = await bot.copy_message(
                chat_id=chat_id,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
                caption=base_text if base_text_len <= MAX_CAPTION else None,
                caption_entities=entities if base_text_len <= MAX_CAPTION and not parse_mode else None,
                parse_mode=parse_mode if base_text_len <= MAX_CAPTION else None,
                **add_markup(add_thread({}), include=not need_extra),
            )
            sent_messages.append(sent)
            if need_extra:
                extra = await bot.send_message(
                    chat_id=chat_id,
                    text=suffix,
                    **add_markup(add_text_kwargs({})),
                )
                sent_messages.append(extra)
            return sent_messages

        # Оптимизированная отправка для коротких сообщений
        # ВАЖНО: используем видимую длину в UTF-16 для проверки лимитов Telegram
        limit = MAX_CAPTION if has_media else MAX_TEXT

        if base_text_len <= limit and not message.poll and not message.media_group_id and not skip_copy_for_empty_override:
            # Для медиа: используем copy_message с caption_entities
            if has_media:
                sent = await bot.copy_message(
                    chat_id=chat_id,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                    caption=base_text,
                    caption_entities=entities,
                    parse_mode=parse_mode, # Здесь должен быть None, чтобы работали entities
                    **add_markup(add_thread({})),
                )
                sent_messages.append(sent)
                logger.info("[SENDER] Использован copy_message (media)")
                return sent_messages

            # Для текста: copy_message не может менять текст, используем send_message
            elif message.text:
                sent = await bot.send_message(
                    chat_id=chat_id,
                    text=base_text,
                    entities=entities,
                    parse_mode=parse_mode,
                    **add_markup(add_text_kwargs({})),
                )
                sent_messages.append(sent)
                logger.info("[SENDER] Использован send_message (text)")
                return sent_messages

    except TelegramBadRequest as e:
        if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
            raise
        logger.warning(f"[SENDER] copy_message failed: {e}, fallback на manual")

    # Manual для длинных или специальных
    try:
        if has_media:
            parts = split_text_safe(base_text, MAX_CAPTION, is_html=(parse_mode == "HTML"))
            for idx, chunk in enumerate(parts):
                is_last = idx == len(parts) - 1
                chunk_entities = slice_entities(entities, idx * MAX_CAPTION, (idx + 1) * MAX_CAPTION)
                kwargs = add_thread({
                    "caption": chunk if chunk else None,
                    "caption_entities": (chunk_entities if not parse_mode else None) if chunk else None,
                    "parse_mode": parse_mode if chunk else None,
                })

                if idx == 0:
                    if message.photo:
                        sent = await bot.send_photo(chat_id=chat_id, photo=message.photo[-1].file_id, **add_markup(kwargs, include=is_last))
                    elif message.video:
                        sent = await bot.send_video(chat_id=chat_id, video=message.video.file_id, **add_markup(kwargs, include=is_last))
                    elif message.document:
                        sent = await bot.send_document(chat_id=chat_id, document=message.document.file_id, **add_markup(kwargs, include=is_last))
                    elif message.audio:
                        sent = await bot.send_audio(chat_id=chat_id, audio=message.audio.file_id, **add_markup(kwargs, include=is_last))
                    elif message.voice:
                        sent = await bot.send_voice(chat_id=chat_id, voice=message.voice.file_id, **add_markup(kwargs, include=is_last))
                    elif message.animation:
                        sent = await bot.send_animation(chat_id=chat_id, animation=message.animation.file_id, **add_markup(kwargs, include=is_last))
                    elif message.sticker:
                        sent = await bot.send_sticker(chat_id=chat_id, sticker=message.sticker.file_id, **add_markup(add_thread({}), include=(is_last and not chunk)))
                        if chunk:  # Suffix/text отдельно, если есть
                            extra = await bot.send_message(
                                chat_id=chat_id,
                                text=chunk,
                                entities=chunk_entities,
                                parse_mode=parse_mode,
                                **add_markup(add_text_kwargs({}), include=is_last),
                            )
                            sent_messages.append(extra)
                    elif message.video_note:
                        sent = await bot.send_video_note(chat_id=chat_id, video_note=message.video_note.file_id, **add_markup(add_thread({}), include=(is_last and not chunk)))
                        if chunk:
                            extra = await bot.send_message(
                                chat_id=chat_id,
                                text=chunk,
                                entities=chunk_entities,
                                parse_mode=parse_mode,
                                **add_markup(add_text_kwargs({}), include=is_last),
                            )
                            sent_messages.append(extra)
                    else:
                        sent = None
                else:
                    sent = await bot.send_message(
                        chat_id=chat_id,
                        text=chunk,
                        entities=chunk_entities,
                        parse_mode=parse_mode,
                        **add_markup(add_text_kwargs({}), include=is_last),
                    )

                if sent:
                    sent_messages.append(sent)

        elif message.text:
            parts = split_text_safe(base_text, MAX_TEXT, is_html=(parse_mode == "HTML"))
            for idx, chunk in enumerate(parts):
                is_last = idx == len(parts) - 1
                chunk_entities = slice_entities(entities, idx * MAX_TEXT, (idx + 1) * MAX_TEXT)
                sent = await bot.send_message(
                    chat_id=chat_id,
                    text=chunk,
                    entities=chunk_entities if not parse_mode else None,
                    parse_mode=parse_mode,
                    **add_markup(add_text_kwargs({}), include=is_last),
                )
                sent_messages.append(sent)

        elif message.poll:
            question = message.poll.question + (suffix or "")
            sent = await bot.send_poll(
                chat_id=chat_id,
                question=question[:300],  # Лимит
                options=[opt.text for opt in message.poll.options],
                is_anonymous=message.poll.is_anonymous,
                type=message.poll.type,
                allows_multiple_answers=message.poll.allows_multiple_answers,
                **add_markup(add_thread({})),
            )
            sent_messages.append(sent)

        else:  # Fallback для других (location, contact, etc.)
            need_extra = bool(suffix and not base_text.endswith(suffix))
            sent = await bot.copy_message(
                chat_id=chat_id,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
                caption=base_text,
                caption_entities=entities if not parse_mode else None,
                parse_mode=parse_mode,
                **add_markup(add_thread({}), include=not need_extra),
            )
            sent_messages.append(sent)
            if need_extra: # Если суффикс еще не там
                extra = await bot.send_message(
                    chat_id=chat_id,
                    text=suffix,
                    **add_markup(add_text_kwargs({})),
                )
                sent_messages.append(extra)

    except TelegramBadRequest as e:
        if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
            raise
        logger.error(f"[SENDER] Manual send failed: {e}")
    except Exception as e:
        logger.error(f"[SENDER] Manual send failed: {e}")

    if not sent_messages:
        logger.warning("[SENDER] Нет отправленных сообщений")

    return sent_messages