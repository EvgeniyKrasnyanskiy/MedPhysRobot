# handlers/thanks.py

import asyncio
import html
import re

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message

from utils.config import MEDPHYSPRO_GROUP_ID
from utils.thanks_db import increment_thanks, get_top_thanked
from utils.thanks_words import load_thanks_words
from utils.logger import format_user_log, get_logger

router = Router()
logger = get_logger("thanks")
logger.info("[THANKS] thanks.py загружен")

THANKS_WORDS = load_thanks_words()
EMOJI_TRIGGERS = {"🙏", "🤝", "❤️", "💐"}
_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
_bg_tasks: set[asyncio.Task] = set()


async def _delete_later(msg: Message, delay: float, label: str) -> None:
    """Deletes a message after a delay without blocking the handler."""
    await asyncio.sleep(delay)
    try:
        await msg.delete()
        logger.info(f"[THANKS] {label} удалено")
    except Exception as e:
        logger.warning(f"[THANKS] Не удалось удалить {label}: {e}")

@router.message(F.chat.id == MEDPHYSPRO_GROUP_ID, F.reply_to_message)
async def detect_thanks(message: Message):
    text = (message.text or "").lower()
    words = re.findall(r"\b\w+\b", text)

    fuzzy_hits = [
        word for word in words
        if any(word.startswith(thx) for thx in THANKS_WORDS)
    ]

    emoji_hits = any(emoji in (message.text or "") for emoji in EMOJI_TRIGGERS)

    if fuzzy_hits or emoji_hits:
        target_user = message.reply_to_message.from_user
        if target_user and not target_user.is_bot and target_user.id != message.from_user.id:
            increment_thanks(target_user.id, target_user.full_name)
            logger.info(
                f"[THANKS] +1 для {format_user_log(target_user)} от {format_user_log(message.from_user)} — "
                f"слова: {fuzzy_hits}, эмодзи: {emoji_hits}"
            )

@router.message(F.chat.id == MEDPHYSPRO_GROUP_ID, Command("top10", ignore_mention=True, ignore_case=True))
async def show_top_thanked(message: Message):
    logger.info(f"[THANKS] Команда /top10 вызвана: {format_user_log(message.from_user)}")

    top = get_top_thanked(limit=10)
    if not top:
        reply = await message.answer("Пока никто не получил благодарностей.")
        logger.info("[THANKS] Список благодарностей пуст")
    else:
        lines = ["🏆 <b>ТОП-10 по благодарностям:</b>"]
        for i, (name, count) in enumerate(top, 1):
            rank = _MEDALS.get(i, f"{i}.")
            safe_name = html.escape(str(name))
            lines.append(f"{rank} {safe_name} — <b>{count}</b>")
        reply = await message.answer("\n".join(lines), parse_mode="HTML")
        logger.info(f"[THANKS] Список ТОП-10 отправлен ({len(top)} записей)")

    # Планируем автоудаление в фоне, не блокируя обработчик
    cmd_task = asyncio.create_task(_delete_later(message, 3, "Команда /top10"))
    reply_task = asyncio.create_task(_delete_later(reply, 60, "Ответ по /top10"))
    for task in (cmd_task, reply_task):
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)
