# utils/telegram_logger.py

import html
import logging
import asyncio
import re
from collections import deque
from aiogram import Bot
from aiogram.types import LinkPreviewOptions

from utils.config import DEBUG_MODE

logger = logging.getLogger("telegram_logger")
if DEBUG_MODE:
    logger.info("[TELEGRAM_LOGGER] telegram_logger.py загружен")

_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) \[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\] ([^:]+): (.*)$",
    re.DOTALL,
)
_USER_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:(ID:\s*)(\d+)|(user_id=)(\d+)|(by=)(\d+))"
)
_LEVEL_ICONS = {
    "DEBUG": "🐛",
    "INFO": "🔹",
    "WARNING": "⚠️",
    "ERROR": "❌",
    "CRITICAL": "🔥",
}
_MAX_RAW_LINE_LEN = 3200
_MAX_CHUNK_LEN = 3800


def _linkify_user_ids(escaped_text: str) -> str:
    """Converts user ID markers in HTML-escaped log text into clickable tg://user links."""
    def _replace(match: re.Match) -> str:
        if match.group(1) is not None:
            prefix, uid = match.group(1), match.group(2)
            return f'<a href="tg://user?id={uid}">{prefix}{uid}</a>'
        if match.group(3) is not None:
            prefix, uid = match.group(3), match.group(4)
            return f'<a href="tg://user?id={uid}">{prefix}{uid}</a>'
        prefix, uid = match.group(5), match.group(6)
        return f'{prefix}<a href="tg://user?id={uid}">{uid}</a>'

    return _USER_ID_RE.sub(_replace, escaped_text)


def format_log_entry_html(entry: str) -> str:
    """Formats a single plain-text log record into safe HTML with clickable profile links and @mentions."""
    if len(entry) > _MAX_RAW_LINE_LEN:
        entry = entry[:_MAX_RAW_LINE_LEN] + "…"

    match = _LOG_LINE_RE.match(entry)
    if match:
        _date_str, time_str, level, logger_name, msg = match.groups()
        icon = _LEVEL_ICONS.get(level, "🔹")
        safe_logger = html.escape(logger_name)
        safe_msg = _linkify_user_ids(html.escape(msg))
        formatted = f"{icon} <code>{time_str}</code> <b>{safe_logger}</b>: {safe_msg}"
    else:
        formatted = _linkify_user_ids(html.escape(entry))

    if len(formatted) > _MAX_CHUNK_LEN - 64:
        return html.escape(entry[:800]) + "…"
    return formatted


def chunk_html_lines(lines: list[str], header: str, max_len: int = _MAX_CHUNK_LEN) -> list[str]:
    """Packs formatted HTML log lines into chunks without splitting any line or HTML tag."""
    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = len(header)

    for line in lines:
        extra = len(line) + (1 if current_lines else 0)
        if current_lines and current_len + extra > max_len:
            chunks.append(header + "\n".join(current_lines))
            current_lines = [line]
            current_len = len(header) + len(line)
        else:
            current_lines.append(line)
            current_len += extra

    if current_lines:
        chunks.append(header + "\n".join(current_lines))

    return chunks


class TelegramLogHandler(logging.Handler):
    def __init__(
        self,
        bot: Bot,
        log_channel_id: int,
        batch_size: int = 200,
        flush_interval: int = 30,
        max_buffer_size: int = 500,
    ):
        super().__init__()
        self.bot = bot
        self.log_channel_id = log_channel_id
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        # deque with maxlen caps memory usage: oldest entries are auto-dropped on overflow
        self.buffer: deque[str] = deque(maxlen=max_buffer_size)
        self.buffer_lock = asyncio.Lock()
        self._started = False
        self.auto_flush_enabled = False  # автофлеш отключён до старта

    def emit(self, record):
        log_entry = self.format(record)
        if DEBUG_MODE:
            print(f"[LOGGER] emit: {log_entry}")
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._add_to_buffer(log_entry))
        except RuntimeError:
            if DEBUG_MODE:
                print("[LOGGER] emit: нет активного event loop — буферим напрямую")
            self.buffer.append(log_entry)

    async def _add_to_buffer(self, entry: str):
        async with self.buffer_lock:
            # deque auto-drops the oldest entry when maxlen is reached
            self.buffer.append(entry)
            if self.auto_flush_enabled and len(self.buffer) >= self.batch_size:
                await self._flush()

    async def _flush(self):
        if not self.buffer:
            if DEBUG_MODE:
                print("[LOGGER] flush: буфер пуст — ничего не отправляем")
            return

        # Snapshot and clear atomically; deque is mutable so we copy first
        entries = list(self.buffer)
        self.buffer.clear()
        header = "🧾 <b>[MedPhysBot] Логи:</b>\n"
        html_lines = [format_log_entry_html(entry) for entry in entries]
        chunks = chunk_html_lines(html_lines, header=header)
        if DEBUG_MODE:
            print(f"[LOGGER] flush: отправляем {len(chunks)} чанков в Telegram")

        for chunk in chunks:
            try:
                await self.bot.send_message(
                    chat_id=self.log_channel_id,
                    text=chunk,
                    parse_mode="HTML",
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                )
                if DEBUG_MODE:
                    print("[LOGGER] flush: отправка успешна")
            except Exception as e:
                if DEBUG_MODE:
                    print(f"[LOGGER] flush: ошибка отправки — {e}")
                    import traceback
                    traceback.print_exc()

    def flush(self):
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._flush())
        except RuntimeError:
            pass

    def start(self):
        if not self._started:
            self._started = True
            if DEBUG_MODE:
                print("[LOGGER] start: запускаем автофлеш")
            asyncio.create_task(self._auto_flush_loop())

    async def _auto_flush_loop(self):
        while True:
            await asyncio.sleep(self.flush_interval)
            if self.auto_flush_enabled:
                async with self.buffer_lock:
                    await self._flush()
