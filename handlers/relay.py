# handlers/relay.py

import html
import re
from datetime import datetime, timedelta, timezone
from typing import List

from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    LinkPreviewOptions,
    Message,
    MessageEntity,
    User,
)

from handlers.moderation import (
    format_dt_human,
    log_moderation_action,
    make_channel_post_link,
    make_group_post_link,
)
from utils.config import (
    ADMIN_GROUP_ID,
    LOG_CHANNEL_ID,
    MEDPHYSPRO_CHANNEL_ID,
    MEDPHYSPRO_CHANNEL_USERNAME,
    MEDPHYSPRO_GROUP_ID,
    MEDPHYSPRO_GROUP_TOPIC_ID,
)
from utils.db import (
    ban_user,
    get_admin_msg_id,
    get_relay_text,
    get_user_by_forwarded,
    get_user_reply_msg,
    is_banned,
    is_muted,
    mute_user,
    save_mapping,
    save_relay_text,
    save_reply_mapping,
)
from utils.logger import format_user_html, format_user_log, get_logger
from utils.sender import (
    extract_relay_author_name,
    send_content_to_group,
    shift_entities,
    strip_relay_header_html,
    truncate_html_safe,
    truncate_utf16,
    utf16_len,
    visible_html_utf16_len,
)
from utils.topics import resolve_topic_id_by_text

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


_USERNAME_IN_HEADER_RE = re.compile(r"\(@([A-Za-z0-9_]{3,})\)")


def build_profile_url(user_id: int, username: str | None = None) -> str:
    """Builds a 1-click Telegram profile URL (prefers @username when available)."""
    if username:
        return f"https://t.me/{username.lstrip('@')}"
    return f"tg://user?id={user_id}"


def extract_username_from_header(msg: Message) -> str | None:
    """Extracts @username from the first line of a relayed message header if present."""
    raw = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    if not raw:
        return None
    first_line = raw.splitlines()[0]
    match = _USERNAME_IN_HEADER_RE.search(first_line)
    return match.group(1) if match else None


def build_admin_keyboard(
    user_id: int,
    username: str | None = None,
    *,
    include_profile: bool = True,
    include_publish: bool = True,
) -> InlineKeyboardMarkup:
    """Builds inline action buttons for relayed messages in the admin group."""
    rows: list[list[InlineKeyboardButton]] = []
    if include_publish:
        rows.append([
            InlineKeyboardButton(text="📢 В канал", callback_data=f"adm:ch:{user_id}"),
            InlineKeyboardButton(text="👥 В PRO", callback_data=f"adm:pro:{user_id}"),
        ])
    second_row: list[InlineKeyboardButton] = []
    if include_profile:
        second_row.append(
            InlineKeyboardButton(text="👤 Профиль", url=build_profile_url(user_id, username))
        )
    second_row.extend([
        InlineKeyboardButton(text="🔇 Мьют 2ч", callback_data=f"adm:mute:{user_id}"),
        InlineKeyboardButton(text="🚫 Бан", callback_data=f"adm:ban:{user_id}"),
    ])
    rows.append(second_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_confirm_keyboard(action: str, user_id: int) -> InlineKeyboardMarkup:
    """Builds confirmation keyboard; publish actions offer anonymous vs author-name choice."""
    if action in ("ch", "pro"):
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Анонимно", callback_data=f"adm_ok:{action}_anon:{user_id}"),
                    InlineKeyboardButton(text="👤 С именем", callback_data=f"adm_ok:{action}_named:{user_id}"),
                ],
                [
                    InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm_no:{user_id}"),
                ],
            ]
        )
    label = "✅ Мьют 2ч" if action == "mute" else "✅ Забанить"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label, callback_data=f"adm_ok:{action}:{user_id}"),
                InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm_no:{user_id}"),
            ]
        ]
    )


async def safe_edit_reply_markup(
    msg: Message,
    user_id: int,
    include_publish: bool = True,
) -> None:
    """Restores admin inline buttons on a message with privacy-restricted URL fallback."""
    username = extract_username_from_header(msg)
    try:
        await msg.edit_reply_markup(
            reply_markup=build_admin_keyboard(user_id, username, include_publish=include_publish)
        )
    except TelegramBadRequest as e:
        if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
            try:
                await msg.edit_reply_markup(
                    reply_markup=build_admin_keyboard(
                        user_id, username, include_profile=False, include_publish=include_publish
                    )
                )
            except TelegramBadRequest as inner_e:
                if "message is not modified" not in str(inner_e).lower():
                    logger.warning(f"[RELAY] Не удалось восстановить кнопки: {inner_e}")
        elif "message is not modified" not in str(e).lower():
            logger.warning(f"[RELAY] Не удалось восстановить кнопки: {e}")


def _format_diff_block(text: str | None, empty_label: str, limit: int = 1200) -> str:
    """Formats a before/after text block safely as an HTML blockquote capped at limit UTF-16 units."""
    if text is None:
        return "<i>(исходный текст не сохранён)</i>"
    if text == "":
        return f"<i>({empty_label})</i>"
    if utf16_len(text) > limit:
        display = truncate_utf16(text, max(0, limit - 1)) + "…"
    else:
        display = text
    return f"<blockquote>{html.escape(display)}</blockquote>"


async def send_edit_diff_log(bot: Bot, user: User, old_text: str | None, new_text: str) -> None:
    """Sends a compact before/after card to LOG_CHANNEL_ID when a user edits a relayed message."""
    if LOG_CHANNEL_ID == -1:
        return

    old_block = _format_diff_block(old_text, "без текста/подписи")
    new_block = _format_diff_block(new_text, "текст/подпись удалены")
    text = (
        f"✏️ <b>Пользователь отредактировал сообщение</b>\n"
        f"👤 Автор: {format_user_html(user)}\n\n"
        f"<b>Было:</b>\n{old_block}\n\n"
        f"<b>Стало:</b>\n{new_block}"
    )
    try:
        await bot.send_message(
            chat_id=LOG_CHANNEL_ID,
            text=text,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception as exc:
        logger.warning(f"[RELAY] Не удалось отправить лог правки в LOG_CHANNEL_ID: {exc}")


async def relay_content(
    message: Message,
    bot: Bot,
    header_html: str = "",
    reply_markup: InlineKeyboardMarkup | None = None,
) -> List[Message]:
    """Forwards a single user message to the admin group with the relay header."""
    return await send_content_to_group(
        message=message,
        bot=bot,
        chat_id=ADMIN_GROUP_ID,
        prefix=header_html,
        parse_mode="HTML",
        reply_markup=reply_markup,
    )


async def send_relayed_with_keyboard(
    message: Message,
    bot: Bot,
    header_html: str,
    user: User,
) -> List[Message]:
    """Relays content with admin inline keyboard, dropping only the profile URL button on privacy restriction."""
    markup = build_admin_keyboard(user.id, user.username)
    try:
        return await relay_content(message, bot, header_html=header_html, reply_markup=markup)
    except TelegramBadRequest as e:
        if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
            logger.debug(f"[RELAY] Профиль user_id={user.id} скрыт настройками приватности — отправка без кнопки профиля")
            fallback_markup = build_admin_keyboard(user.id, user.username, include_profile=False)
            return await relay_content(message, bot, header_html=header_html, reply_markup=fallback_markup)
        raise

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
                            save_relay_text(
                                s_msg.message_id,
                                getattr(orig_msg, "caption", None) or getattr(orig_msg, "text", None) or "",
                            )
                        logger.info(f"[RELAY] Альбом ({cat}, {len(media)} шт.) от {format_user_log(user)}")
                    else:
                        for msg in grp:
                            sent_list = await relay_content(msg, bot, header_html=header_html if is_first_group else "")
                            if sent_list:
                                save_mapping(sent_list[0].message_id, user.id, msg.message_id)
                                save_relay_text(
                                    sent_list[0].message_id,
                                    getattr(msg, "caption", None) or getattr(msg, "text", None) or "",
                                )
                            is_first_group = False
                else:
                    for msg in grp:
                        prefix_to_use = header_html if is_first_group else ""
                        sent_list = await relay_content(msg, bot, header_html=prefix_to_use)
                        if sent_list:
                            save_mapping(sent_list[0].message_id, user.id, msg.message_id)
                            save_relay_text(
                                sent_list[0].message_id,
                                getattr(msg, "caption", None) or getattr(msg, "text", None) or "",
                            )
                        is_first_group = False

        # 🔁 Пересланное сообщение
        elif message.forward_origin or message.forward_from_chat or message.forward_from:
            # Сначала шлем заголовок, т.к. forward не позволяет менять текст
            intro_markup = build_admin_keyboard(user.id, user.username, include_publish=False)
            try:
                intro = await bot.send_message(
                    chat_id=ADMIN_GROUP_ID,
                    text=header_html,
                    parse_mode="HTML",
                    reply_markup=intro_markup,
                )
            except TelegramBadRequest as e:
                if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
                    intro = await bot.send_message(
                        chat_id=ADMIN_GROUP_ID,
                        text=header_html,
                        parse_mode="HTML",
                        reply_markup=build_admin_keyboard(
                            user.id, user.username, include_profile=False, include_publish=False
                        ),
                    )
                else:
                    raise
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
            sent_list = await send_relayed_with_keyboard(message, bot, header_html=header_html, user=user)
            if sent_list:
                for s_msg in sent_list:
                    save_mapping(s_msg.message_id, user.id, message.message_id)
                save_relay_text(
                    sent_list[0].message_id,
                    getattr(message, "text", None) or getattr(message, "caption", None) or "",
                )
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

    old_text = get_relay_text(admin_msg_id)
    has_caption_media = bool(
        message.photo or message.video or message.document
        or message.audio or message.voice or message.animation
    )
    new_plain = (message.caption or "") if has_caption_media else (message.text or "")

    edit_markup = build_admin_keyboard(user.id, user.username)
    try:
        if has_caption_media:
            new_caption = build_edited_content(
                user=user,
                body_html=message.html_text or "",
                plain_body=new_plain,
                limit=1024,
            )
            try:
                await bot.edit_message_caption(
                    chat_id=ADMIN_GROUP_ID,
                    message_id=admin_msg_id,
                    caption=new_caption,
                    parse_mode="HTML",
                    reply_markup=edit_markup,
                )
            except TelegramBadRequest as e:
                if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
                    await bot.edit_message_caption(
                        chat_id=ADMIN_GROUP_ID,
                        message_id=admin_msg_id,
                        caption=new_caption,
                        parse_mode="HTML",
                        reply_markup=build_admin_keyboard(user.id, user.username, include_profile=False),
                    )
                else:
                    raise
        elif message.text:
            new_text = build_edited_content(
                user=user,
                body_html=message.html_text or "",
                plain_body=new_plain,
                limit=4096,
            )
            try:
                await bot.edit_message_text(
                    chat_id=ADMIN_GROUP_ID,
                    message_id=admin_msg_id,
                    text=new_text,
                    parse_mode="HTML",
                    reply_markup=edit_markup,
                )
            except TelegramBadRequest as e:
                if "BUTTON_USER_PRIVACY_RESTRICTED" in str(e):
                    await bot.edit_message_text(
                        chat_id=ADMIN_GROUP_ID,
                        message_id=admin_msg_id,
                        text=new_text,
                        parse_mode="HTML",
                        reply_markup=build_admin_keyboard(user.id, user.username, include_profile=False),
                    )
                else:
                    raise
        else:
            logger.warning(f"[RELAY] Не удалось обновить сообщение от {user.id}: нет text/caption")
            return
        save_relay_text(admin_msg_id, new_plain)
        logger.info(f"[RELAY] Обновлено сообщение от {format_user_log(user)}")
        await send_edit_diff_log(bot, user, old_text, new_plain)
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


def _can_publish_message(msg: Message) -> bool:
    """Returns True if a relayed admin-group message contains publishable body text or media."""
    has_media = bool(
        getattr(msg, "photo", None)
        or getattr(msg, "video", None)
        or getattr(msg, "document", None)
        or getattr(msg, "audio", None)
        or getattr(msg, "voice", None)
        or getattr(msg, "animation", None)
        or getattr(msg, "sticker", None)
        or getattr(msg, "video_note", None)
    )
    return has_media or bool(strip_relay_header_html(getattr(msg, "html_text", None) or "").strip())


def _prepare_publish_html(msg: Message, *, with_author: bool) -> tuple[str, str]:
    """Strips relay header/ID metadata and optionally appends a clean 'Автор: Имя' footer."""
    raw_html = getattr(msg, "html_text", None) or ""
    raw_plain = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    clean_html = strip_relay_header_html(raw_html)
    clean_plain = html.unescape(re.sub(r"<[^>]+>", "", clean_html))

    if with_author:
        author_name = extract_relay_author_name(raw_html, raw_plain)
        if author_name:
            footer = f"Автор: {html.escape(author_name)}"
            clean_html = f"{clean_html}\n\n{footer}" if clean_html.strip() else footer

    return clean_html, clean_plain


@router.callback_query(F.message.chat.id == ADMIN_GROUP_ID, F.data.startswith("adm:"))
async def handle_admin_action_prompt(callback: CallbackQuery):
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in {"ch", "pro", "mute", "ban"}:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    try:
        user_id = int(parts[2])
    except ValueError:
        await callback.answer("Некорректный ID", show_alert=True)
        return

    action = parts[1]
    if callback.message:
        try:
            await callback.message.edit_reply_markup(
                reply_markup=build_confirm_keyboard(action, user_id)
            )
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e).lower():
                logger.warning(f"[RELAY] Ошибка показа кнопок подтверждения: {e}")
    await callback.answer("Подтвердите действие")


@router.callback_query(F.message.chat.id == ADMIN_GROUP_ID, F.data.startswith("adm_no:"))
async def handle_admin_action_cancel(callback: CallbackQuery):
    parts = (callback.data or "").split(":")
    if len(parts) != 2:
        await callback.answer("Отменено")
        return
    try:
        user_id = int(parts[1])
    except ValueError:
        await callback.answer("Отменено")
        return

    if callback.message:
        await safe_edit_reply_markup(
            callback.message,
            user_id,
            include_publish=_can_publish_message(callback.message),
        )
    await callback.answer("Отменено")


@router.callback_query(F.message.chat.id == ADMIN_GROUP_ID, F.data.startswith("adm_ok:"))
async def handle_admin_action_confirm(callback: CallbackQuery, bot: Bot):
    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    action = parts[1]
    try:
        user_id = int(parts[2])
    except ValueError:
        await callback.answer("Некорректный ID", show_alert=True)
        return

    valid_actions = {"ch_anon", "ch_named", "pro_anon", "pro_named", "mute", "ban"}
    if action not in valid_actions:
        await callback.answer("Неизвестное действие", show_alert=True)
        return

    msg = callback.message
    actor = callback.from_user

    try:
        if action in {"ch_anon", "ch_named"}:
            if not msg:
                await callback.answer("Сообщение недоступно", show_alert=True)
                return
            with_author = action == "ch_named"
            clean_html, _clean_plain = _prepare_publish_html(msg, with_author=with_author)
            sent_messages = await send_content_to_group(
                message=msg,
                bot=bot,
                chat_id=MEDPHYSPRO_CHANNEL_ID,
                override_html=clean_html,
            )
            if not sent_messages:
                await callback.answer("❌ Не удалось опубликовать", show_alert=True)
                return

            post_links = ", ".join(
                f'<a href="{make_channel_post_link(MEDPHYSPRO_CHANNEL_ID, m.message_id, MEDPHYSPRO_CHANNEL_USERNAME)}">ID {m.message_id}</a>'
                for m in sent_messages
            )
            mode_label = "с именем автора" if with_author else "анонимно"
            if LOG_CHANNEL_ID != -1:
                await bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📢 <b>Опубликовано в канал по кнопке ({mode_label})</b>\n"
                        f"📨 Сообщения: {post_links}\n"
                        f"👤 Админ: {format_user_html(actor)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            await msg.reply(
                f"📢 Опубликовано в канал ({mode_label}): {post_links}\n👤 {format_user_html(actor)}",
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            await safe_edit_reply_markup(msg, user_id, include_publish=True)
            await callback.answer("✅ Опубликовано в канал!")

        elif action in {"pro_anon", "pro_named"}:
            if not msg:
                await callback.answer("Сообщение недоступно", show_alert=True)
                return
            with_author = action == "pro_named"
            clean_html, clean_plain = _prepare_publish_html(msg, with_author=with_author)
            tid = resolve_topic_id_by_text(clean_plain)
            if tid is None and MEDPHYSPRO_GROUP_TOPIC_ID and int(MEDPHYSPRO_GROUP_TOPIC_ID) > 0:
                tid = MEDPHYSPRO_GROUP_TOPIC_ID
            sent_messages = await send_content_to_group(
                message=msg,
                bot=bot,
                chat_id=MEDPHYSPRO_GROUP_ID,
                thread_id=tid,
                override_html=clean_html,
            )
            if not sent_messages:
                await callback.answer("❌ Не удалось отправить в PRO-группу", show_alert=True)
                return

            post_links = ", ".join(
                f'<a href="{make_group_post_link(MEDPHYSPRO_GROUP_ID, m.message_id)}">ID {m.message_id}</a>'
                for m in sent_messages
            )
            mode_label = "с именем автора" if with_author else "анонимно"
            if LOG_CHANNEL_ID != -1:
                await bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📤 <b>Отправлено в PRO-группу по кнопке ({mode_label})</b>\n"
                        f"🧵 thread_id: <code>{tid}</code>\n"
                        f"📨 Сообщения: {post_links}\n"
                        f"👤 Админ: {format_user_html(actor)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
            await msg.reply(
                f"📤 Отправлено в PRO-группу ({mode_label}): {post_links}\n👤 {format_user_html(actor)}",
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
            await safe_edit_reply_markup(msg, user_id, include_publish=True)
            await callback.answer("✅ Отправлено в PRO-группу!")

        elif action == "mute":
            muted_until = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            human_until = format_dt_human(muted_until)
            reason = "Быстрый мут из админ-чата"
            mute_user(user_id, muted_until=muted_until, reason=reason)
            try:
                await bot.send_message(
                    user_id,
                    f"🔇 Вы были временно замьючены до <b>{human_until}</b> (на <code>2h</code>).\n"
                    f"📝 Причина: <i>{html.escape(reason)}</i>",
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning(f"[RELAY] Не удалось уведомить о муте user_id={user_id}: {exc}")
            await log_moderation_action(
                bot,
                "🔇 <b>Пользователь замьючен (кнопка)</b>",
                user_id,
                actor,
                [
                    f"⏳ До: <b>{human_until}</b> (<code>2h</code>)",
                    f"📝 Причина: <i>{html.escape(reason)}</i>",
                ],
            )
            if msg:
                await msg.reply(
                    f'🔇 Пользователь <a href="tg://user?id={user_id}">{user_id}</a> замьючен на 2ч '
                    f"(до <b>{human_until}</b>) — {format_user_html(actor)}",
                    parse_mode="HTML",
                )
                await safe_edit_reply_markup(msg, user_id, include_publish=_can_publish_message(msg))
            await callback.answer("🔇 Замьючен на 2ч")

        elif action == "ban":
            banned_at = datetime.now(timezone.utc).isoformat()
            human_banned_at = format_dt_human(banned_at)
            reason = "Быстрый бан из админ-чата"
            ban_user(user_id, banned_at=banned_at, reason=reason)
            try:
                await bot.send_message(
                    user_id,
                    f"🚫 Вы были заблокированы ({human_banned_at}).\n"
                    f"📝 Причина: <i>{html.escape(reason)}</i>",
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning(f"[RELAY] Не удалось уведомить о бане user_id={user_id}: {exc}")
            await log_moderation_action(
                bot,
                "🚫 <b>Пользователь заблокирован (кнопка)</b>",
                user_id,
                actor,
                [
                    f"🕒 Время: <b>{human_banned_at}</b>",
                    f"📝 Причина: <i>{html.escape(reason)}</i>",
                ],
            )
            if msg:
                await msg.reply(
                    f'🚫 Пользователь <a href="tg://user?id={user_id}">{user_id}</a> заблокирован '
                    f"— {format_user_html(actor)}",
                    parse_mode="HTML",
                )
                await safe_edit_reply_markup(msg, user_id, include_publish=_can_publish_message(msg))
            await callback.answer("🚫 Заблокирован")

    except Exception as exc:
        logger.error(f"[RELAY] Ошибка обработки callback {callback.data}: {exc}")
        if msg:
            await safe_edit_reply_markup(msg, user_id, include_publish=_can_publish_message(msg))
        await callback.answer("⚠️ Произошла ошибка", show_alert=True)

