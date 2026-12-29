# handlers/moderation.py

import html
import re
from aiogram import Router, F, Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import LinkPreviewOptions, Message, User
from aiogram.filters import Command

from utils.db import (
    mute_user,
    unmute_user,
    ban_user,
    unban_user,
    get_user_by_forwarded,
    get_user_status
)
from utils.config import (
    ADMIN_GROUP_ID,
    LOG_CHANNEL_ID,
    MEDPHYSPRO_CHANNEL_ID,
    MEDPHYSPRO_CHANNEL_USERNAME,
    MEDPHYSPRO_GROUP_ID,
    MEDPHYSPRO_GROUP_TOPIC_ID,
)
from utils.logger import format_user_html, format_user_log, get_logger
from datetime import datetime, timedelta, timezone
import asyncio

from utils.sender import send_content_to_group, strip_relay_header_html
from utils.topics import resolve_topic_id_by_keywords

router = Router()
logger = get_logger("moderation")
logger.info("[MOD] moderation.py загружен")

MSK_TZ = timezone(timedelta(hours=3))


def format_dt_human(iso_str: str | None) -> str:
    """Formats an ISO timestamp into readable DD.MM.YYYY HH:MM МСК."""
    if not iso_str:
        return "неизвестно"
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(MSK_TZ).strftime("%d.%m.%Y %H:%M МСК")
    except ValueError:
        return iso_str


def format_user_id_link(user_id: int) -> str:
    """Returns a clickable HTML link for a numeric Telegram user ID."""
    return f'<a href="tg://user?id={user_id}">{user_id}</a>'

def extract_user_id_from_reply(message: Message) -> int | None:
    if not message.reply_to_message:
        return None

    # Пробуем получить ID через карту пересылки
    mapped_id = get_user_by_forwarded(message.reply_to_message.message_id)
    if mapped_id:
        return mapped_id

    # Никогда не возвращаем ID самого бота (защита от бана/мьюта бота)
    reply_user = message.reply_to_message.from_user
    if reply_user and message.bot and reply_user.id == message.bot.id:
        return None

    # Если пересылка не найдена — fallback на from_user.id
    return reply_user.id if reply_user else None


async def reply_required(message: Message, command: str):
    info = await message.reply(f"❗ Используйте {command} в ответ на сообщение.")
    await asyncio.sleep(3)
    try:
        await message.delete()
        await info.delete()
    except Exception as e:
        logger.warning(f"[MOD] Не удалось удалить сообщения: {e}")


def parse_mute_duration(text: str) -> timedelta | None:
    """Парсит аргумент времени из текста сообщения команды.
    Примеры:
      /mute -> дефолт 2 часа
      /mute 30m -> 30 минут
      /mute 5h -> 5 часов
      /mute 5 -> 5 часов (дефолтная единица при отсутствии суффикса)
      /mute 2d -> 2 дня
      /mute 1w -> 1 неделя
    Если формат неверный, возвращает None.
    """
    if not text:
        return timedelta(hours=2)
        
    parts = text.split(maxsplit=1)
    if len(parts) < 2:
        return timedelta(hours=2)
        
    arg = parts[1].strip().lower()
    if not arg:
        return timedelta(hours=2)

    match = re.match(r"^(\d+)([mhdw])?$", arg)
    if not match:
        return None
        
    value = int(match.group(1))
    unit = match.group(2)
    
    if not unit:
        return timedelta(hours=value)
    elif unit == 'm':
        return timedelta(minutes=value)
    elif unit == 'h':
        return timedelta(hours=value)
    elif unit == 'd':
        return timedelta(days=value)
    elif unit == 'w':
        return timedelta(weeks=value)
        
    return None


def parse_mute_args(text: str | None) -> tuple[timedelta | None, str | None, str]:
    """Parses '/mute [duration] [reason]'. Returns (duration, reason, duration_str)."""
    if not text:
        return timedelta(hours=2), None, "2h"

    parts = text.split(maxsplit=2)
    if len(parts) < 2 or not parts[1].strip():
        return timedelta(hours=2), None, "2h"

    duration_token = parts[1].strip()
    duration = parse_mute_duration(f"/mute {duration_token}")
    if duration is None:
        return None, None, ""

    reason = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else None
    return duration, reason, duration_token


def parse_ban_reason(text: str | None) -> str | None:
    """Extracts optional reason from '/ban [reason]'."""
    if not text:
        return None
    parts = text.split(maxsplit=1)
    if len(parts) < 2:
        return None
    reason = parts[1].strip()
    return reason or None


async def log_moderation_action(
    bot: Bot,
    title: str,
    target_user_id: int,
    actor: User | None,
    details: list[str] | None = None,
) -> None:
    """Sends a structured moderation card to LOG_CHANNEL_ID if configured."""
    if LOG_CHANNEL_ID == -1:
        return

    actor_str = format_user_html(actor) if actor is not None else "🤖 Система (антифлуд)"
    lines = [
        title,
        f'👤 Пользователь: <a href="tg://user?id={target_user_id}">ID {target_user_id}</a> (<code>{target_user_id}</code>)',
    ]
    if details:
        lines.extend(details)
    lines.append(f"🛡️ Инициатор: {actor_str}")

    try:
        await bot.send_message(
            chat_id=LOG_CHANNEL_ID,
            text="\n".join(lines),
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception as exc:
        logger.warning(f"[MOD] Не удалось отправить лог модерации в LOG_CHANNEL_ID: {exc}")


# 🔇 /mute
@router.message(F.chat.id == ADMIN_GROUP_ID, Command("mute", ignore_mention=True, ignore_case=True))
async def cmd_mute(message: Message, bot: Bot):
    logger.info(f"[MOD] cmd_mute вызван: text={message.text}, chat_id={message.chat.id}")
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/mute")
        return

    user_id = extract_user_id_from_reply(message)
    logger.info(f"[MOD] user_id из reply: {user_id}")
    if not user_id:
        await reply_required(message, "/mute")
        return

    duration, reason, duration_str = parse_mute_args(message.text)
    if duration is None:
        info = await message.reply(
            "❗ Неверный формат времени. Используйте: <code>/mute [время][m/h/d/w] [причина]</code>, "
            "например <code>/mute 2h спам</code> или <code>/mute 30m</code>.",
            parse_mode="HTML",
        )
        await asyncio.sleep(5)
        try:
            await message.delete()
            await info.delete()
        except Exception as e:
            logger.warning(f"[MOD] Не удалось удалить сообщения при ошибке mute: {e}")
        return

    muted_until = (datetime.now(timezone.utc) + duration).isoformat()
    human_until = format_dt_human(muted_until)
    mute_user(user_id, muted_until=muted_until, reason=reason)

    safe_duration = html.escape(duration_str)
    reason_line = f"\n📝 Причина: <i>{html.escape(reason)}</i>" if reason else ""
    logger.info(
        f"[MOD] Замьючен user_id={user_id} до {muted_until} UTC (на {duration_str}), "
        f"reason={reason!r}, by={format_user_log(message.from_user)}"
    )
    await message.reply(
        f"🔇 Пользователь {format_user_id_link(user_id)} замьючен до <b>{human_until}</b> (на <code>{safe_duration}</code>).{reason_line}",
        parse_mode="HTML",
    )

    try:
        await bot.send_message(
            user_id,
            f"🔇 Вы были временно замьючены до <b>{human_until}</b> (на <code>{safe_duration}</code>).{reason_line}",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"[MOD] Не удалось отправить уведомление user_id={user_id}: {e}")

    log_details = [f"⏳ До: <b>{human_until}</b> (<code>{safe_duration}</code>)"]
    if reason:
        log_details.append(f"📝 Причина: <i>{html.escape(reason)}</i>")
    await log_moderation_action(bot, "🔇 <b>Пользователь замьючен</b>", user_id, message.from_user, log_details)



# 🔊 /unmute
@router.message(F.chat.id == ADMIN_GROUP_ID, Command("unmute", ignore_mention=True, ignore_case=True))
async def cmd_unmute(message: Message, bot: Bot):
    logger.info(f"[MOD] cmd_unmute вызван: text={message.text}, chat_id={message.chat.id}")
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/unmute")
        return

    user_id = extract_user_id_from_reply(message)
    logger.info(f"[MOD] user_id из reply: {user_id}")
    if not user_id:
        await reply_required(message, "/unmute")
        return

    unmute_user(user_id)
    logger.info(f"[MOD] Размьючен user_id={user_id}, by={format_user_log(message.from_user)}")
    await message.reply(f"🔊 Пользователь {format_user_id_link(user_id)} размьючен.", parse_mode="HTML")

    try:
        await bot.send_message(user_id, "🔊 Вы были размьючены.")
    except Exception as e:
        logger.warning(f"[MOD] Не удалось отправить уведомление user_id={user_id}: {e}")

    await log_moderation_action(bot, "🔊 <b>Пользователь размьючен</b>", user_id, message.from_user)


# 🚫 /ban
@router.message(F.chat.id == ADMIN_GROUP_ID, Command("ban", ignore_mention=True, ignore_case=True))
async def cmd_ban(message: Message, bot: Bot):
    logger.info(f"[MOD] cmd_ban вызван: text={message.text}, chat_id={message.chat.id}")
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/ban")
        return

    user_id = extract_user_id_from_reply(message)
    logger.info(f"[MOD] user_id из reply: {user_id}")
    if not user_id:
        await reply_required(message, "/ban")
        return

    reason = parse_ban_reason(message.text)
    banned_at = datetime.now(timezone.utc).isoformat()
    human_banned_at = format_dt_human(banned_at)
    ban_user(user_id, banned_at=banned_at, reason=reason)

    reason_line = f"\n📝 Причина: <i>{html.escape(reason)}</i>" if reason else ""
    logger.info(
        f"[MOD] Забанен user_id={user_id} в {banned_at} UTC, "
        f"reason={reason!r}, by={format_user_log(message.from_user)}"
    )
    await message.reply(
        f"🚫 Пользователь {format_user_id_link(user_id)} заблокирован ({human_banned_at}).{reason_line}",
        parse_mode="HTML",
    )

    try:
        await bot.send_message(
            user_id,
            f"🚫 Вы были заблокированы ({human_banned_at}).{reason_line}",
            parse_mode="HTML",
        )
    except Exception as e:
        logger.warning(f"[MOD] Не удалось отправить уведомление user_id={user_id}: {e}")

    log_details = [f"🕒 Время: <b>{human_banned_at}</b>"]
    if reason:
        log_details.append(f"📝 Причина: <i>{html.escape(reason)}</i>")
    await log_moderation_action(bot, "🚫 <b>Пользователь заблокирован</b>", user_id, message.from_user, log_details)


# ✅ /unban
@router.message(F.chat.id == ADMIN_GROUP_ID, Command("unban", ignore_mention=True, ignore_case=True))
async def cmd_unban(message: Message, bot: Bot):
    logger.info(f"[MOD] cmd_unban вызван: text={message.text}, chat_id={message.chat.id}")
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/unban")
        return

    user_id = extract_user_id_from_reply(message)
    logger.info(f"[MOD] user_id из reply: {user_id}")
    if not user_id:
        await reply_required(message, "/unban")
        return

    unban_user(user_id)
    logger.info(f"[MOD] Разбанен user_id={user_id}, by={format_user_log(message.from_user)}")
    await message.reply(f"✅ Пользователь {format_user_id_link(user_id)} разблокирован.", parse_mode="HTML")

    try:
        await bot.send_message(user_id, "✅ Вы были разблокированы.")
    except Exception as e:
        logger.warning(f"[MOD] Не удалось отправить уведомление user_id={user_id}: {e}")

    await log_moderation_action(bot, "✅ <b>Пользователь разблокирован</b>", user_id, message.from_user)


# ❓ /status
@router.message(F.chat.id == ADMIN_GROUP_ID, Command("status", ignore_mention=True, ignore_case=True))
async def cmd_status(message: Message):
    user_id = extract_user_id_from_reply(message)
    if not user_id:
        await reply_required(message, "/status")
        return

    logger.info(f"[STATUS] Запрос статуса для user_id={user_id}")

    try:
        status = get_user_status(user_id)
    except Exception as e:
        logger.error(f"[STATUS] Ошибка при получении статуса: {e}")
        await message.answer("⚠️ Не удалось получить статус. Попробуйте позже.")
        return

    if not status:
        await message.answer("⚠️ Статус не найден.")
        return

    if status.get("banned"):
        banned_at = format_dt_human(status.get("banned_at"))
        ban_reason = status.get("ban_reason")
        reason_line = f"\n📝 Причина: <i>{html.escape(ban_reason)}</i>" if ban_reason else ""
        await message.answer(
            f"🚫 Пользователь {format_user_id_link(user_id)} заблокирован с <b>{banned_at}</b>.{reason_line}",
            parse_mode="HTML",
        )
        return

    if status.get("muted"):
        muted_until = format_dt_human(status.get("muted_until"))
        mute_reason = status.get("mute_reason")
        reason_line = f"\n📝 Причина: <i>{html.escape(mute_reason)}</i>" if mute_reason else ""
        await message.answer(
            f"🔇 Пользователь {format_user_id_link(user_id)} замьючен до <b>{muted_until}</b>.{reason_line}",
            parse_mode="HTML",
        )
        return

    await message.answer(
        f"✅ У пользователя {format_user_id_link(user_id)} нет ограничений.",
        parse_mode="HTML",
    )


# ↪️ /send_to_pro_group или /pro
@router.message(Command("send_to_pro_group", "pro", ignore_mention=True, ignore_case=True), F.chat.id == ADMIN_GROUP_ID)
async def cmd_send_to_pro_group(message: Message):
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/pro")
        return

    logger.info(f"[MOD] cmd_send_to_pro_group вызван: from_msg_id={message.reply_to_message.message_id}, by={format_user_log(message.from_user)}")

    text_or_caption = message.text or message.caption or ""
    parts = text_or_caption.split(maxsplit=1)
    args = parts[1].strip() if len(parts) > 1 else ""

    await send_to_pro_group(message, args)


async def send_to_pro_group(message: Message, args: str = ""):
    target_message_id = extract_message_id_from_link(args)

    if target_message_id is not None:
        # Режим редактирования существующего сообщения в PRO-группе
        try:
            logger.info(f"[MOD] Попытка редактирования сообщения в PRO-группе: msg_id={target_message_id}, by={format_user_log(message.from_user)}")

            reply = message.reply_to_message
            has_media = bool(
                reply.photo or
                reply.video or
                reply.document or
                reply.audio or
                reply.animation
            )

            reply_from = getattr(reply, "from_user", None)
            new_text = reply.html_text or ""
            if reply_from and message.bot and reply_from.id == message.bot.id:
                new_text = strip_relay_header_html(new_text)

            if has_media:
                await message.bot.edit_message_caption(
                    chat_id=MEDPHYSPRO_GROUP_ID,
                    message_id=target_message_id,
                    caption=new_text,
                    parse_mode="HTML"
                )
            else:
                await message.bot.edit_message_text(
                    chat_id=MEDPHYSPRO_GROUP_ID,
                    message_id=target_message_id,
                    text=new_text,
                    parse_mode="HTML"
                )

            post_link = make_group_post_link(MEDPHYSPRO_GROUP_ID, target_message_id)

            if LOG_CHANNEL_ID != -1:
                await message.bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📝 <b>Отредактировано сообщение в PRO-группе</b>\n"
                        f"↪️ Исходное msg_id (реплай): <code>{message.reply_to_message.message_id}</code>\n"
                        f"✏️ Сообщение в группе: <a href=\"{post_link}\">ID {target_message_id}</a>\n"
                        f"👤 Редактор: {format_user_html(message.from_user)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )

            await message.reply("✅ Сообщение в PRO-группе успешно отредактировано")

        except TelegramBadRequest as e:
            logger.error(f"[MOD] Ошибка редактирования в PRO-группе: {e}")
            await message.reply(
                f"❌ Не удалось отредактировать сообщение в группе: {e.message}\n"
                f"Убедитесь, что сообщение было отправлено этим ботом и оно не слишком старое."
            )
        except Exception as e:
            logger.error(f"[MOD] Неизвестная ошибка при редактировании в группе: {e}")
            await message.reply("❌ Неизвестная ошибка при редактировании сообщения.")

    else:
        # Стандартный режим отправки нового сообщения в PRO-группу
        try:
            reply = message.reply_to_message
            reply_from = getattr(reply, "from_user", None)
            override_html = None
            text_override = None
            if reply_from and message.bot and reply_from.id == message.bot.id:
                override_html = strip_relay_header_html(reply.html_text or "")
                text_override = html.unescape(re.sub(r"<[^>]+>", "", override_html))

            tid = (
                resolve_topic_id_by_keywords(reply, text_override=text_override)
                if text_override is not None
                else resolve_topic_id_by_keywords(reply)
            )
            if tid is None and MEDPHYSPRO_GROUP_TOPIC_ID and int(MEDPHYSPRO_GROUP_TOPIC_ID) > 0:
                tid = MEDPHYSPRO_GROUP_TOPIC_ID
            suffix = ""
            logger.info(f"[MOD] send_to_pro_group: tid={tid}, suffix='{suffix}', reply_type={reply.content_type}")

            sent_messages = await send_content_to_group(
                message=reply,
                bot=message.bot,
                chat_id=MEDPHYSPRO_GROUP_ID,
                thread_id=tid,
                suffix=suffix,
                override_html=override_html,
            )

            if not sent_messages:
                logger.warning("[MOD] Не удалось переслать через send_content, fallback на copy")
                copied = await message.bot.copy_message(
                    chat_id=MEDPHYSPRO_GROUP_ID,
                    from_chat_id=message.reply_to_message.chat.id,
                    message_id=message.reply_to_message.message_id,
                    message_thread_id=tid
                )
                sent_messages = [copied]

            ids_str = ", ".join(str(m.message_id) for m in sent_messages)
            post_links = ", ".join(
                f'<a href="{make_group_post_link(MEDPHYSPRO_GROUP_ID, m.message_id)}">ID {m.message_id}</a>'
                for m in sent_messages
            )
            logger.info(
                f"[MOD] Переслано в PRO-группу: from_msg_id={message.reply_to_message.message_id}, "
                f"to_msg_ids=[{ids_str}], by={format_user_log(message.from_user)}, thread_id={tid}, suffix='{suffix}'"
            )

            if LOG_CHANNEL_ID != -1:
                await message.bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📤 <b>Переслано из админской группы в PRO-группу</b>\n"
                        f"🧵 thread_id: <code>{tid}</code>\n"
                        f"↪️ Исходное msg_id: <code>{message.reply_to_message.message_id}</code>\n"
                        f"📨 Новые сообщения: {post_links}\n"
                        f"👤 Отправитель: {format_user_html(message.from_user)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )

            await message.reply("✅ Сообщение отправлено в PRO-группу")

        except TelegramBadRequest as e:
            logger.error(f"[MOD] Ошибка: {e}")
            await message.reply(f"❌ Ошибка при пересылке: {e.message}")
        except Exception as e:
            logger.error(f"[MOD] Неизвестная ошибка: {e}")
            await message.reply("❌ Неизвестная ошибка.")


# 📢 /send_to_channel или /channel
@router.message(Command("send_to_channel", "channel", ignore_mention=True, ignore_case=True), F.chat.id == ADMIN_GROUP_ID)
async def cmd_send_to_channel(message: Message):
    if message.chat.id != ADMIN_GROUP_ID:
        return

    if not message.reply_to_message:
        await reply_required(message, "/channel")
        return

    logger.info(f"[MOD] cmd_send_to_channel вызван: from_msg_id={message.reply_to_message.message_id}, by={format_user_log(message.from_user)}")

    text_or_caption = message.text or message.caption or ""
    parts = text_or_caption.split(maxsplit=1)
    args = parts[1].strip() if len(parts) > 1 else ""

    await send_to_channel(message, args)


def extract_message_id_from_link(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    match = re.search(r'(?:/|post=)(\d+)(?:\?|$)', text)
    if match:
        return int(match.group(1))
    return None


def make_group_post_link(chat_id: int, msg_id: int) -> str:
    clean_id = str(chat_id)
    if clean_id.startswith("-100"):
        clean_id = clean_id[4:]
    elif clean_id.startswith("-"):
        clean_id = clean_id[1:]
    return f"https://t.me/c/{clean_id}/{msg_id}"


def make_channel_post_link(chat_id: int, msg_id: int, username: str | None = None) -> str:
    if username:
        return f"https://t.me/{username.lstrip('@')}/{msg_id}"
    return make_group_post_link(chat_id, msg_id)


async def send_to_channel(message: Message, args: str):
    target_message_id = extract_message_id_from_link(args)

    if target_message_id is not None:
        # Режим редактирования существующего сообщения
        try:
            logger.info(f"[MOD] Попытка редактирования сообщения в канале: msg_id={target_message_id}, by={format_user_log(message.from_user)}")

            reply = message.reply_to_message
            has_media = bool(
                reply.photo or
                reply.video or
                reply.document or
                reply.audio or
                reply.animation
            )

            reply_from = getattr(reply, "from_user", None)
            new_text = reply.html_text or ""
            if reply_from and message.bot and reply_from.id == message.bot.id:
                new_text = strip_relay_header_html(new_text)

            if has_media:
                await message.bot.edit_message_caption(
                    chat_id=MEDPHYSPRO_CHANNEL_ID,
                    message_id=target_message_id,
                    caption=new_text,
                    parse_mode="HTML"
                )
            else:
                await message.bot.edit_message_text(
                    chat_id=MEDPHYSPRO_CHANNEL_ID,
                    message_id=target_message_id,
                    text=new_text,
                    parse_mode="HTML"
                )

            post_link = make_channel_post_link(MEDPHYSPRO_CHANNEL_ID, target_message_id, MEDPHYSPRO_CHANNEL_USERNAME)

            if LOG_CHANNEL_ID != -1:
                await message.bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📝 <b>Отредактировано сообщение в канале</b>\n"
                        f"↪️ Исходное msg_id (реплай): <code>{message.reply_to_message.message_id}</code>\n"
                        f"✏️ Сообщение в канале: <a href=\"{post_link}\">ID {target_message_id}</a>\n"
                        f"👤 Редактор: {format_user_html(message.from_user)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )

            await message.reply("✅ Сообщение в канале успешно отредактировано")

        except TelegramBadRequest as e:
            logger.error(f"[MOD] Ошибка редактирования в канале: {e}")
            await message.reply(
                f"❌ Не удалось отредактировать сообщение в канале: {e.message}\n"
                f"Убедитесь, что сообщение было отправлено этим ботом и оно не слишком старое."
            )
        except Exception as e:
            logger.error(f"[MOD] Неизвестная ошибка при редактировании в канале: {e}")
            await message.reply("❌ Неизвестная ошибка при редактировании сообщения.")

    else:
        # Стандартный режим отправки нового сообщения
        try:
            reply = message.reply_to_message
            reply_from = getattr(reply, "from_user", None)
            override_html = None
            if reply_from and message.bot and reply_from.id == message.bot.id:
                override_html = strip_relay_header_html(reply.html_text or "")

            sent_messages = await send_content_to_group(
                message=reply,
                bot=message.bot,
                chat_id=MEDPHYSPRO_CHANNEL_ID,
                override_html=override_html,
            )

            if not sent_messages:
                logger.warning("[MOD] Не удалось отправить через send_content, fallback на copy")
                copied = await message.bot.copy_message(
                    chat_id=MEDPHYSPRO_CHANNEL_ID,
                    from_chat_id=message.reply_to_message.chat.id,
                    message_id=message.reply_to_message.message_id,
                )
                sent_messages = [copied]

            ids_str = ", ".join(str(m.message_id) for m in sent_messages)
            post_links = ", ".join(
                f'<a href="{make_channel_post_link(MEDPHYSPRO_CHANNEL_ID, m.message_id, MEDPHYSPRO_CHANNEL_USERNAME)}">ID {m.message_id}</a>'
                for m in sent_messages
            )
            logger.info(
                f"[MOD] Переслано в канал: from_msg_id={message.reply_to_message.message_id}, "
                f"to_msg_ids=[{ids_str}], by={format_user_log(message.from_user)}"
            )

            if LOG_CHANNEL_ID != -1:
                await message.bot.send_message(
                    chat_id=LOG_CHANNEL_ID,
                    text=(
                        f"📢 <b>Переслано из админской группы в канал</b>\n"
                        f"↪️ Исходное msg_id: <code>{message.reply_to_message.message_id}</code>\n"
                        f"📨 Новые сообщения: {post_links}\n"
                        f"👤 Отправитель: {format_user_html(message.from_user)}"
                    ),
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )

            await message.reply("✅ Сообщение отправлено в канал")

        except TelegramBadRequest as e:
            logger.error(f"[MOD] Ошибка отправки в канал: {e}")
            await message.reply(f"❌ Ошибка при пересылке в канал: {e.message}")
        except Exception as e:
            logger.error(f"[MOD] Неизвестная ошибка при отправке в канал: {e}")
            await message.reply("❌ Неизвестная ошибка.")
