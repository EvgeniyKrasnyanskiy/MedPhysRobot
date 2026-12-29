# middlewares/throttling.py

import html
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message

from utils.db import is_banned, is_muted, mute_user
from utils.logger import format_user_log, get_logger

logger = get_logger("moderation")


class ThrottlingMiddleware(BaseMiddleware):
    """Anti-flood middleware for private chats: auto-mutes users exceeding rate_limit per window_seconds."""

    def __init__(
        self,
        rate_limit: int = 5,
        window_seconds: float = 5.0,
        mute_minutes: int = 10,
    ) -> None:
        self.rate_limit = rate_limit
        self.window_seconds = window_seconds
        self.mute_minutes = mute_minutes
        self._hits: Dict[int, deque[float]] = {}
        self._last_cleanup: float = time.monotonic()

    def _cleanup(self, now: float) -> None:
        """Lazily evicts stale user timestamps to keep memory bounded without background tasks."""
        cutoff = now - self.window_seconds
        stale = [uid for uid, ts_deque in self._hits.items() if not ts_deque or ts_deque[-1] < cutoff]
        for uid in stale:
            del self._hits[uid]
        self._last_cleanup = now

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if not isinstance(event, Message) or event.chat.type != "private" or event.from_user is None:
            return await handler(event, data)

        uid = event.from_user.id
        if is_banned(uid) or is_muted(uid):
            return await handler(event, data)

        now = time.monotonic()
        if len(self._hits) > 200 or now - self._last_cleanup > 60.0:
            self._cleanup(now)

        cutoff = now - self.window_seconds
        hits = self._hits.get(uid)
        if hits is None:
            hits = deque(maxlen=self.rate_limit + 2)
            self._hits[uid] = hits

        while hits and hits[0] < cutoff:
            hits.popleft()
        hits.append(now)

        if len(hits) > self.rate_limit:
            hits.clear()
            reason = f"Автоматический мут за флуд (>{self.rate_limit} сообщ. за {int(self.window_seconds)}с)"
            muted_until = (datetime.now(timezone.utc) + timedelta(minutes=self.mute_minutes)).isoformat()
            mute_user(uid, muted_until=muted_until, reason=reason)
            logger.warning(f"[THROTTLE] {reason}: {format_user_log(event.from_user)}")

            from handlers.moderation import format_dt_human, log_moderation_action

            human_until = format_dt_human(muted_until)
            try:
                await event.answer(
                    f"🔇 Слишком много сообщений подряд. Вы временно замьючены на {self.mute_minutes} мин. "
                    f"(до <b>{human_until}</b>).",
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.warning(f"[THROTTLE] Не удалось уведомить user_id={uid}: {exc}")

            bot = data.get("bot") or event.bot
            if bot is not None:
                await log_moderation_action(
                    bot,
                    "🛡️ <b>Авто-мут за флуд</b>",
                    uid,
                    actor=None,
                    details=[
                        f"⏳ До: <b>{human_until}</b> (<code>{self.mute_minutes}m</code>)",
                        f"📝 Причина: <i>{html.escape(reason)}</i>",
                    ],
                )
            return None

        return await handler(event, data)
