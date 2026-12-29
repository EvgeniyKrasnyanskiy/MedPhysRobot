# medphysbot.py

import asyncio
import html
import logging
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import LinkPreviewOptions

# Core utilities (loaded at module level — lightweight, no handler code)
from utils.db import cleanup_old_mappings, init_db
from utils.logger import flush_telegram_loggers, init_all_loggers, start_telegram_loggers
from utils.config import BOT_TOKEN, DEBUG_MODE, LOG_CHANNEL_ID
from utils.telegram_connect import TELEGRAM_BACKOFF, run_with_network_retry, wait_for_bot_connection
from utils.ttl_storage import TTLMemoryStorage

# ---------------------------------------------------------------------------
# Module-level handle for the periodic cleanup task.
# Kept here (not inside main()) so it survives multiple asyncio.run() calls
# and can be inspected / cancelled explicitly before spawning a replacement.
# ---------------------------------------------------------------------------
_cleanup_task: asyncio.Task | None = None


def get_git_revision(base_dir: Path | None = None) -> str:
    """Reads the current git commit SHA and branch directly from .git without spawning subprocesses."""
    git_dir = (base_dir or Path(__file__).resolve().parent) / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = head[5:].strip()
            branch = ref.removeprefix("refs/heads/")
            ref_file = git_dir / ref
            sha = ""
            if ref_file.is_file():
                sha = ref_file.read_text(encoding="utf-8").strip()
            else:
                packed_refs = git_dir / "packed-refs"
                if packed_refs.is_file():
                    for line in packed_refs.read_text(encoding="utf-8").splitlines():
                        if line.startswith(("#", "^")):
                            continue
                        parts = line.split(maxsplit=1)
                        if len(parts) == 2 and parts[1].strip() == ref:
                            sha = parts[0].strip()
                            break
            return f"{sha[:7]} ({branch})" if sha else branch
        return head[:7] if head else "unknown"
    except OSError:
        return "unknown"


def get_process_rss_mb() -> float | None:
    """Returns current process RSS memory usage in MB on Linux, or None if unavailable."""
    try:
        with open("/proc/self/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    parts = line.split()
                    if len(parts) >= 2:
                        return round(int(parts[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


async def send_startup_notification(
    bot: Bot,
    logger: logging.Logger,
    reconnected: bool = False,
) -> None:
    """Sends a compact startup or reconnect card to LOG_CHANNEL_ID if configured."""
    if LOG_CHANNEL_ID == -1:
        return

    title = (
        "🔄 <b>[MedPhysBot] Бот переподключён</b>"
        if reconnected
        else "🟢 <b>[MedPhysBot] Бот запущен</b>"
    )
    revision = html.escape(get_git_revision())
    rss_mb = get_process_rss_mb()
    ram_suffix = f" · 💾 RAM: <code>{rss_mb:.1f} МБ</code>" if rss_mb is not None else ""
    text = (
        f"{title}\n"
        f"🔖 Версия: <code>{revision}</code>\n"
        f"⚙️ DEBUG: <code>{DEBUG_MODE}</code>{ram_suffix}"
    )
    try:
        await bot.send_message(
            chat_id=LOG_CHANNEL_ID,
            text=text,
            parse_mode="HTML",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception as exc:
        logger.warning(f"[STARTUP] Не удалось отправить уведомление о запуске в канал логов: {exc}")


async def main() -> None:
    # Single logger reference for the lifetime of main().
    # logging.getLogger always returns the same cached object from the registry,
    # so this line is safe to call before and after init_all_loggers().
    logger = logging.getLogger("bot")

    # 1. One-time DB initialisation — outside the retry loop to avoid
    #    re-running expensive migrations on every network hiccup.
    try:
        init_db()
        cleanup_old_mappings(days=14)

        # news_monitor import is deferred to main() below, but cleanup_forwarded_news
        # is needed here before polling starts — import it directly.
        from handlers.news_monitor import cleanup_forwarded_news
        cleanup_forwarded_news(days=7)

        logger.info("[DB] Все старые связи успешно очищены при старте")
    except Exception as e:
        logger.error(f"Ошибка при инициализации БД: {e}")
        return

    # 2. Shared FSM storage — one instance for the whole process lifetime.
    #    TTL=3600 s: abandoned dialogs are evicted after 1 h of inactivity.
    storage = TTLMemoryStorage(ttl=3600, eviction_interval=300)
    attempt = 0

    while True:
        attempt += 1
        # ------------------------------------------------------------------
        # 3. Create a fresh aiohttp session and Bot object for each attempt.
        #    A new session is required after each network failure because the
        #    previous one may be in a broken state.
        # ------------------------------------------------------------------
        session = AiohttpSession()
        bot = Bot(
            token=BOT_TOKEN,
            session=session,
            default=DefaultBotProperties(parse_mode="HTML"),
        )

        try:
            # Centralised logger init.  On the first call this creates the
            # TelegramLogHandler; on subsequent calls it only swaps the bot
            # reference so the handler always uses the live session.
            init_all_loggers(bot)

            # 4. Wait until Telegram is reachable.
            await wait_for_bot_connection(bot, logger)

            # 5. Register bot menu commands (with network retry).
            from utils.commands import setup_bot_commands
            async def _setup_commands():
                await setup_bot_commands(bot)
            await run_with_network_retry("Регистрация команд меню бота", _setup_commands, logger)

            # 6. Set up Dispatcher.
            #    Routers are imported here (lazy) so handler modules are only
            #    loaded into memory when polling is actually about to start.
            #    Python caches modules in sys.modules, so subsequent iterations
            #    of the while-loop pay only a dict-lookup cost.
            from handlers import moderation, start, help, relay, news_monitor, status, thanks
            from middlewares.album import AlbumMiddleware
            from middlewares.throttling import ThrottlingMiddleware

            dp = Dispatcher(storage=storage)
            dp.message.outer_middleware(AlbumMiddleware())
            dp.message.middleware(ThrottlingMiddleware())
            dp.include_router(moderation.router)
            dp.include_router(start.router)
            dp.include_router(help.router)
            dp.include_router(relay.router)
            dp.include_router(news_monitor.router)
            dp.include_router(status.router)
            dp.include_router(thanks.router)

            # 7. Background tasks — start only once per process.
            global _cleanup_task
            if _cleanup_task is None or _cleanup_task.done():
                async def periodic_cleanup():
                    while True:
                        try:
                            cleanup_old_mappings(days=14)
                            news_monitor.cleanup_forwarded_news(days=7)
                            logger.debug("[DB] Периодическая очистка всех старых связей успешно завершена")
                        except Exception as exc:
                            logger.error(f"[DB] Ошибка автоочисток: {exc}")
                        await asyncio.sleep(86400)

                # Also kick off the TTL eviction loop (safe to call multiple times)
                storage.start_eviction()
                _cleanup_task = asyncio.create_task(periodic_cleanup(), name="periodic_db_cleanup")
            else:
                logger.debug("[STARTUP] periodic_cleanup task already running — skip duplicate")

            logger.info(f"Бот запущен в режиме DEBUG: {DEBUG_MODE}")
            logger.info("[STARTUP] Бот полностью готов к работе")

            # 8. Final log synchronization before starting polling.
            # Log lines above are queued via create_task; sleep(0.1) lets the
            # event loop drain all pending _add_to_buffer tasks so every startup
            # log lands in the buffer before the single flush fires.
            await asyncio.sleep(0.1)
            await flush_telegram_loggers()
            start_telegram_loggers()
            await send_startup_notification(bot, logger, reconnected=(attempt > 1))

            # 9. Start polling.
            await dp.start_polling(bot, backoff_config=TELEGRAM_BACKOFF)

            # Clean graceful exit (e.g. stop_polling() was called).
            break

        except (KeyboardInterrupt, SystemExit):
            logger.info("Бот остановлен пользователем")
            break
        except Exception as e:
            logger.error(f"Критический сбой polling: {e}. Рестарт через 10 сек...")
            await asyncio.sleep(10)
        finally:
            # Flush pending buffered logs and always close the session.
            try:
                await flush_telegram_loggers()
            except Exception:
                pass
            await bot.session.close()

    # Graceful shutdown: cancel background tasks and close storage.
    if _cleanup_task and not _cleanup_task.done():
        _cleanup_task.cancel()
        try:
            await _cleanup_task
        except asyncio.CancelledError:
            pass
    await storage.close()


if __name__ == "__main__":
    asyncio.run(main())
