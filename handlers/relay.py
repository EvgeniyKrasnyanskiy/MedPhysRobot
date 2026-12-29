# handlers/relay.py

import html
from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, MessageEntity, InputMediaPhoto, InputMediaVideo, InputMediaDocument, InputMediaAudio, User

from typing import List
from utils.config import ADMIN_GROUP_ID
from utils.db import save_mapping, get_user_by_forwarded, is_banned, is_muted, get_admin_msg_id, get_user_reply_msg, \
    save_reply_mapping
from utils.logger import format_user_log, get_logger
from utils.sender import send_content_to_group, shift_entities, truncate_html_safe, utf16_len, visible_html_utf16_len

router = Router()
logger = get_logger("relay")
logger.info("[RELAY] relay.py загружен")

def format_header(user: User, edited: bool = False) -> str:
    """Formats the user header with a 1-click profile link in HTML for the admin group."""
    safe_name = html.escape(user.full_name)
    profile_link = f'<a href="tg://user?id={user.id}">{safe_name}</a>'
    username = f" (@{html.escape(user.username)})" if user.username else ""
    icon = "✏️" if edited else "📨"
    edited_tag = " <i>(отредактировано)</i>" if edited else ""
    return f"{icon} <b>{profile_link}</b>{username}{edited_tag}\nID: <code>{user.id}</code>\n\n"


def _header_plain_utf16_len(user: User, edited: bool = False) -> int:
    """Returns visible UTF-16 length of the rendered header (excluding HTML tags)."""
    username = f" (@{user.username})" if user.username else ""
    icon = "✏️" if edited else "📨"
    edited_tag = " (отредактировано)" if edited else ""
    plain = f"{icon} {user.full_name}{username}{edited_tag}\nID: {user.id}\n\n"
    return utf16_len(plain)


def _truncate_utf16(text: str, max_units: int) -> str:
    """Truncates plain text to at most max_units UTF-16 code units."""
    if max_units <= 0:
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


def build_edited_content(user: User, body_html: str, plain_body: str, limit: int) -> str:
    """Combines the edited relay header with message body while respecting Telegram UTF-16 limits."""
    header_html = format_header(user, edited=True)
    if not plain_body and not body_html:
        return header_html.rstrip("\n")
    header_len = _header_plain_utf16_len(user, edited=True)
    if header_len + utf16_len(plain_body) <= limit:
        return header_html + body_html
    available = max(0, limit - header_len - 1)
    truncated_plain = _truncate_utf16(plain_body, available)
    return header_html + html.escape(truncated_plain) + "…"


async def relay_content(message: Message, bot: Bot, header_html: str = "") -> List[Message]:
    """Forwards a single user message to the admin group with the relay header."""
    return await send_content_to_group(
        message=message,
        bot=bot,
        chat_id=ADMIN_GROUP_ID,
        prefix=header_html,
        parse_mode="HTML"
    )

def create_input_media(
    msg: Message,
    caption: str | None = None
) -> InputMediaPhoto | InputMediaVideo | InputMediaDocument | InputMediaAudio | None:
    """Creates an InputMedia object for Telegram send_media_group based on message media type."""
    kwargs = {"caption": caption, "parse_mode": "HTML"} if caption is not None else {}
    if msg.photo:
        return InputMediaPhoto(media=msg.photo[-1].file_id, **kwargs)
    elif msg.video:
        return InputMediaVideo(media=msg.video.file_id, **kwargs)
    elif msg.document:
        return InputMediaDocument(media=msg.document.file_id, **kwargs)
    elif msg.audio:
        return InputMediaAudio(media=msg.audio.file_id, **kwargs)
    return None


def get_media_category(msg: Message) -> str | None:
    """Returns Telegram-compatible media category for grouping into albums."""
    if msg.photo or msg.video:
        return "visual"
    elif msg.document:
        return "document"
    elif msg.audio:
        return "audio"
    return None


def partition_media_album(album: List[Message]) -> List[List[Message]]:
    """Partitions album messages into Telegram-compatible groups of <= 10 items."""
    groups: List[List[Message]] = []
    for msg in album:
        cat = get_media_category(msg)
        if not groups or get_media_category(groups[-1][0]) != cat or cat is None:
            groups.append([msg])
        else:
            if len(groups[-1]) < 10:
                groups[-1].append(msg)
            else:
                groups.append([msg])
    return groups


async def send_single_reply_to_user(bot: Bot, user_id: int, message: Message) -> Message:
    """Sends a single admin reply message back to the original user."""
    if message.text:
        return await bot.send_message(
            chat_id=user_id,
            text=message.html_text,
            parse_mode="HTML"
        )
    elif message.photo:
        return await bot.send_photo(
            chat_id=user_id,
            photo=message.photo[-1].file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.video:
        return await bot.send_video(
            chat_id=user_id,
            video=message.video.file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.document:
        return await bot.send_document(
            chat_id=user_id,
            document=message.document.file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.audio:
        return await bot.send_audio(
            chat_id=user_id,
            audio=message.audio.file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.voice:
        return await bot.send_voice(
            chat_id=user_id,
            voice=message.voice.file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.animation:
        return await bot.send_animation(
            chat_id=user_id,
            animation=message.animation.file_id,
            caption=message.html_text,
            parse_mode="HTML"
        )
    elif message.sticker:
        return await bot.send_sticker(
            chat_id=user_id,
            sticker=message.sticker.file_id
        )
    elif message.video_note:
        return await bot.send_video_note(
            chat_id=user_id,
            video_note=message.video_note.file_id
        )
    else:
        return await bot.copy_message(
            chat_id=user_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id
        )


@router.message(F.chat.type == "private")
async def handle_private_message(message: Message, bot: Bot, album: List[Message] = None):
    user = message.from_user

    if is_banned(user.id):
        await message.answer("🚫 Вы заблокированы.")
        return

    if is_muted(user.id):
        await message.answer("🔇 Вы временно замьючены.")
        return

    try:
        header_html = format_header(user)

        # 🖼️ Альбом (пакет медиа/файлов)
        if album:
            groups = partition_media_album(album)
            for grp_idx, grp in enumerate(groups):
                cat = get_media_category(grp[0])
                is_first_group = (grp_idx == 0)

                if len(grp) >= 2 and cat is not None:
                    user_html = grp[0].html_text or ""
                    first_caption = ""

                    if is_first_group:
                        combined_caption = header_html + user_html
                        if visible_html_utf16_len(combined_caption) <= 1024:
                            first_caption = combined_caption
                        else:
                            await bot.send_message(chat_id=ADMIN_GROUP_ID, text=header_html, parse_mode="HTML")
                            first_caption = user_html if visible_html_utf16_len(user_html) <= 1024 else ""
                            if not first_caption and user_html:
                                await bot.send_message(chat_id=ADMIN_GROUP_ID, text=user_html, parse_mode="HTML")
                    else:
                        first_caption = user_html if visible_html_utf16_len(user_html) <= 1024 else ""

                    media = []
                    for i, msg in enumerate(grp):
                        if i == 0:
                            cap = first_caption
                        else:
                            cap = truncate_html_safe(msg.html_text or "", getattr(msg, "caption", None) or "", 1024)
                        media_item = create_input_media(msg, caption=cap if cap else None)
                        if media_item:
                            media.append(media_item)

                    if len(media) >= 2:
                        sent = await bot.send_media_group(chat_id=ADMIN_GROUP_ID, media=media)
                        for s_msg, orig_msg in zip(sent, grp):
                            save_mapping(s_msg.message_id, user.id, orig_msg.message_id)
                        logger.info(f"[RELAY] Альбом ({cat}, {len(media)} шт.) от {format_user_log(user)}")
                    else:
                        for msg in grp:
                            sent_list = await relay_content(msg, bot, header_html=header_html if is_first_group else "")
                            if sent_list:
                                save_mapping(sent_list[0].message_id, user.id, msg.message_id)
                            is_first_group = False
                else:
                    for msg in grp:
                        prefix_to_use = header_html if is_first_group else ""
                        sent_list = await relay_content(msg, bot, header_html=prefix_to_use)
                        if sent_list:
                            save_mapping(sent_list[0].message_id, user.id, msg.message_id)
                        is_first_group = False

        # 🔁 Пересланное сообщение
        elif message.forward_origin or message.forward_from_chat or message.forward_from:
            # Сначала шлем заголовок, т.к. forward не позволяет менять текст
            intro = await bot.send_message(chat_id=ADMIN_GROUP_ID, text=header_html, parse_mode="HTML")
            forwarded = await bot.forward_message(
                chat_id=ADMIN_GROUP_ID,
                from_chat_id=message.chat.id,
                message_id=message.message_id
            )
            save_mapping(intro.message_id, user.id, message.message_id)
            save_mapping(forwarded.message_id, user.id, message.message_id)
            logger.info(f"[RELAY] Пересланное сообщение от {format_user_log(user)}")

        # 📦 Всё остальное (единичные сообщения)
        else:
            sent_list = await relay_content(message, bot, header_html=header_html)
            if sent_list:
                for s_msg in sent_list:
                    save_mapping(s_msg.message_id, user.id, message.message_id)
                logger.info(f"[RELAY] Контент от {format_user_log(user)}")

        await message.answer("✅ Ваше сообщение получено!")

    except Exception as e:
        logger.error(f"[RELAY] Ошибка пересылки: {e}")
        await message.answer("⚠️ Не удалось переслать сообщение.")


@router.message(F.chat.id == ADMIN_GROUP_ID, F.reply_to_message)
async def handle_group_reply(message: Message, bot: Bot, album: list[Message] = None):
    # Ignore replies to messages not sent by the bot (e.g., admin-to-admin chat)
    if not message.reply_to_message.from_user or message.reply_to_message.from_user.id != bot.id:
        return

    forwarded_id = message.reply_to_message.message_id
    user_id = get_user_by_forwarded(forwarded_id)

    if not user_id:
        logger.warning(f"[RELAY] Не найден user_id для forwarded_id={forwarded_id}")
        await message.reply("⚠️ Не удалось найти пользователя для ответа. Возможно, сообщение слишком старое (более 14 дней).")
        return

    try:
        # --- Альбом (несколько фото/видео/доков/аудио) ---
        if album:
            groups = partition_media_album(album)
            for grp in groups:
                cat = get_media_category(grp[0])
                if len(grp) >= 2 and cat is not None:
                    media = []
                    for msg in grp:
                        cap = truncate_html_safe(msg.html_text or "", getattr(msg, "caption", None) or "", 1024)
                        media_item = create_input_media(msg, caption=cap if cap else None)
                        if media_item:
                            media.append(media_item)

                    if len(media) >= 2:
                        sent = await bot.send_media_group(chat_id=user_id, media=media)
                        for s_msg, a_msg in zip(sent, grp):
                            save_reply_mapping(admin_msg_id=a_msg.message_id,
                                               user_id=user_id,
                                               user_msg_id=s_msg.message_id)
                        logger.info(f"[RELAY] Ответ-альбом ({cat}, {len(media)} шт.) отправлен пользователю user_id={user_id}")
                    else:
                        for msg in grp:
                            sent_msg = await send_single_reply_to_user(bot, user_id, msg)
                            if sent_msg:
                                save_reply_mapping(admin_msg_id=msg.message_id,
                                                   user_id=user_id,
                                                   user_msg_id=sent_msg.message_id)
                else:
                    for msg in grp:
                        sent_msg = await send_single_reply_to_user(bot, user_id, msg)
                        if sent_msg:
                            save_reply_mapping(admin_msg_id=msg.message_id,
                                               user_id=user_id,
                                               user_msg_id=sent_msg.message_id)

        # --- Одиночное сообщение ---
        else:
            sent = await send_single_reply_to_user(bot, user_id, message)
            if sent:
                save_reply_mapping(admin_msg_id=message.message_id,
                                   user_id=user_id,
                                   user_msg_id=sent.message_id)
            logger.info(f"[RELAY] Ответ отправлен пользователю user_id={user_id}")

    except Exception as e:
        logger.error(f"[RELAY] Ошибка пересылки ответа: {e}")


@router.edited_message(F.chat.type == "private")
async def handle_edited_private_message(message: Message, bot: Bot):
    user = message.from_user
    if is_banned(user.id) or is_muted(user.id):
        return

    admin_msg_id = get_admin_msg_id(user.id, message.message_id)
    if not admin_msg_id:
        logger.warning(f"[RELAY] Нет admin_msg_id для user_id={user.id}, msg_id={message.message_id}")
        try:
            await message.reply("⚠️ К сожалению, это сообщение слишком старое (или связь была очищена), и я не могу синхронизировать правки.")
        except Exception:
            pass
        return

    has_caption_media = bool(
        message.photo or message.video or message.document
        or message.audio or message.voice or message.animation
    )

    try:
        if has_caption_media:
            new_caption = build_edited_content(
                user=user,
                body_html=message.html_text or "",
                plain_body=message.caption or "",
                limit=1024,
            )
            await bot.edit_message_caption(
                chat_id=ADMIN_GROUP_ID,
                message_id=admin_msg_id,
                caption=new_caption,
                parse_mode="HTML"
            )
        elif message.text:
            new_text = build_edited_content(
                user=user,
                body_html=message.html_text or "",
                plain_body=message.text or "",
                limit=4096,
            )
            await bot.edit_message_text(
                chat_id=ADMIN_GROUP_ID,
                message_id=admin_msg_id,
                text=new_text,
                parse_mode="HTML"
            )
        else:
            logger.warning(f"[RELAY] Не удалось обновить сообщение от {user.id}: нет text/caption")
            return
        logger.info(f"[RELAY] Обновлено сообщение от {format_user_log(user)}")
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            logger.debug(f"[RELAY] Сообщение от {user.id} не изменилось (message is not modified)")
            return
        logger.error(f"[RELAY] Ошибка Telegram при обновлении сообщения: {e}")
    except Exception as e:
        logger.error(f"[RELAY] Ошибка при обновлении сообщения: {e}")

@router.edited_message(F.chat.id == ADMIN_GROUP_ID)
async def handle_admin_edit(message: Message, bot: Bot):
    # Ignore edits if this message is not a reply to a bot message
    if not message.reply_to_message or not message.reply_to_message.from_user or message.reply_to_message.from_user.id != bot.id:
        return

    result = get_user_reply_msg(message.message_id)
    if not result:
        logger.warning(f"[RELAY] Не найдено соответствие для admin_msg_id={message.message_id}")
        await message.reply("⚠️ Не удалось найти пользователя для ответа. Возможно, сообщение слишком старое (более 14 дней).")
        return

    user_id, user_msg_id = result
    has_caption_media = bool(
        message.photo or message.video or message.document
        or message.audio or message.voice or message.animation
    )
    try:
        if message.caption is not None and has_caption_media:
            await bot.edit_message_caption(
                chat_id=user_id,
                message_id=user_msg_id,
                caption=f"(отредактировано)\n{message.html_text}",
                parse_mode="HTML"
            )
        elif message.text:
            await bot.edit_message_text(
                chat_id=user_id,
                message_id=user_msg_id,
                text=f"(отредактировано)\n{message.html_text}",
                parse_mode="HTML"
            )
        else:
            logger.warning(f"[RELAY] Не удалось обновить ответ для {user_id}: нет text/caption")
            return
        logger.info(f"[RELAY] Редактированный ответ обновлён для пользователя user_id={user_id}")
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            logger.debug(f"[RELAY] Ответ для {user_id} не изменился (message is not modified)")
            return
        logger.error(f"[RELAY] Ошибка Telegram при редактировании ответа: {e}")
    except Exception as e:
        logger.error(f"[RELAY] Ошибка редактирования ответа: {e}")

