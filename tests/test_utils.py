import pytest
from aiogram.types import MessageEntity
from utils.sender import utf16_len, shift_entities

def test_utf16_len():
    # Regular text
    assert utf16_len("hello") == 5
    # Emoji (usually 2 units in UTF-16)
    assert utf16_len("📨") == 2
    # Combined
    assert utf16_len("📨 hello") == 2 + 1 + 5 # emoji + space + hello

def test_shift_entities():
    original_entities = [
        MessageEntity(type="bold", offset=0, length=5),
        MessageEntity(type="text_link", offset=6, length=5, url="https://example.com")
    ]
    
    # Shift by 10
    shifted = shift_entities(original_entities, 10)
    
    assert len(shifted) == 2
    assert shifted[0].offset == 10
    assert shifted[0].length == 5
    assert shifted[1].offset == 16
    assert shifted[1].length == 5
    assert shifted[1].url == "https://example.com"

def test_shift_entities_none():
    assert shift_entities(None, 10) == []
    assert shift_entities([], 10) == []

def test_shift_entities_zero_offset():
    original = [MessageEntity(type="bold", offset=0, length=5)]
    shifted = shift_entities(original, 0)
    assert shifted == original


@pytest.mark.asyncio
async def test_album_middleware():
    from middlewares.album import AlbumMiddleware
    from unittest.mock import MagicMock, AsyncMock
    from aiogram.types import Message, Chat
    import asyncio

    middleware = AlbumMiddleware(wait_time=0.05, max_wait=0.5)
    handler = AsyncMock(return_value="handled")

    chat = Chat(id=100, type="private")
    msg1 = MagicMock(spec=Message, chat=chat, media_group_id="group_1", message_id=1)
    msg2 = MagicMock(spec=Message, chat=chat, media_group_id="group_1", message_id=2)

    task1 = asyncio.create_task(middleware(handler, msg1, {}))
    await asyncio.sleep(0.01)
    task2 = asyncio.create_task(middleware(handler, msg2, {}))

    res1, res2 = await asyncio.gather(task1, task2)

    assert res1 == "handled"
    assert res2 is None
    handler.assert_called_once()
    _, call_data = handler.call_args[0]
    assert len(call_data["album"]) == 2
    assert call_data["album"][0] == msg1
    assert call_data["album"][1] == msg2


def test_format_user_log_and_html():
    from aiogram.types import User
    from utils.logger import format_user_log, format_user_html

    u_with = User(id=123, is_bot=False, first_name="Ivan", last_name="<A&B>", username="ivan_test")
    u_without = User(id=456, is_bot=False, first_name="NoNick")

    assert format_user_log(u_with) == "Ivan <A&B> (@ivan_test, ID: 123)"
    assert format_user_log(u_without) == "NoNick (ID: 456)"
    assert format_user_log(None) == "Unknown"

    html_with = format_user_html(u_with)
    assert '<a href="tg://user?id=123">Ivan &lt;A&amp;B&gt;</a>' in html_with
    assert "(@ivan_test)" in html_with
    assert "<code>123</code>" in html_with

    html_without = format_user_html(u_without)
    assert '<a href="tg://user?id=456">NoNick</a>' in html_without
    assert "@" not in html_without
    assert "<code>456</code>" in html_without
    assert format_user_html(None) == "Unknown"


def test_format_log_entry_html_links_and_escaping():
    from utils.telegram_logger import format_log_entry_html

    entry = (
        "2026-12-29 23:45:00 [INFO] mod: [MOD] user_id=456, by=789, "
        "Ivan <A&B> (@ivan_test, ID: 123), chat_id=-100123, msg_id=55, "
        "thread_id=24852, user_msg_id=77, admin_msg_id=88, original_user_id=99, <Message id=1>"
    )
    out = format_log_entry_html(entry)

    assert "<pre>" not in out
    assert "🔹 <code>23:45:00</code> <b>mod</b>:" in out
    assert '<a href="tg://user?id=123">ID: 123</a>' in out
    assert '<a href="tg://user?id=456">user_id=456</a>' in out
    assert 'by=<a href="tg://user?id=789">789</a>' in out
    assert "@ivan_test" in out
    assert "Ivan &lt;A&amp;B&gt;" in out
    assert "&lt;Message id=1&gt;" in out
    # Non-user IDs must NOT be linkified
    assert "tg://user?id=100123" not in out
    assert "tg://user?id=55" not in out
    assert "tg://user?id=24852" not in out
    assert "tg://user?id=77" not in out
    assert "tg://user?id=88" not in out
    assert "tg://user?id=99" not in out

    # Oversized line with heavy HTML escaping stays bounded
    huge = "2026-12-29 23:45:01 [ERROR] bot: " + ("<tag>&" * 1000)
    huge_out = format_log_entry_html(huge)
    assert len(huge_out) < 3800
    assert huge_out.endswith("…")


def test_format_log_entry_html_fallback_multiline():
    from utils.telegram_logger import format_log_entry_html

    raw = "Traceback <err>\n  line with user_id=321"
    out = format_log_entry_html(raw)
    assert "&lt;err&gt;" in out
    assert '<a href="tg://user?id=321">user_id=321</a>' in out


def test_chunk_html_lines_preserves_whole_lines():
    from utils.telegram_logger import chunk_html_lines

    header = "🧾 <b>[MedPhysBot] Логи:</b>\n"
    line1 = '🔹 <code>12:00:00</code> <b>a</b>: <a href="tg://user?id=1">ID: 1</a>'
    line2 = '🔹 <code>12:00:01</code> <b>b</b>: <a href="tg://user?id=2">ID: 2</a>'
    line3 = '🔹 <code>12:00:02</code> <b>c</b>: <a href="tg://user?id=3">ID: 3</a>'

    max_len = len(header) + len(line1) + 1 + len(line2)
    chunks = chunk_html_lines([line1, line2, line3], header=header, max_len=max_len)

    assert len(chunks) == 2
    assert chunks[0] == header + line1 + "\n" + line2
    assert chunks[1] == header + line3


@pytest.mark.asyncio
async def test_telegram_log_handler_flush_html_no_pre():
    from unittest.mock import AsyncMock
    from aiogram import Bot
    from aiogram.types import LinkPreviewOptions
    from utils.telegram_logger import TelegramLogHandler

    bot = AsyncMock(spec=Bot)
    handler = TelegramLogHandler(bot=bot, log_channel_id=-100999)
    handler.buffer.append("2026-12-29 23:45:00 [INFO] relay: Контент от Ivan (@ivan_test, ID: 123) <tag>")

    await handler._flush()

    bot.send_message.assert_called_once()
    kwargs = bot.send_message.call_args[1]
    assert kwargs["chat_id"] == -100999
    assert kwargs["parse_mode"] == "HTML"
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    text = kwargs["text"]
    assert "<pre>" not in text
    assert '<a href="tg://user?id=123">ID: 123</a>' in text
    assert "@ivan_test" in text
    assert "&lt;tag&gt;" in text


def test_get_git_revision(tmp_path):
    from medphysbot import get_git_revision

    # Missing .git
    assert get_git_revision(tmp_path) == "unknown"

    git_dir = tmp_path / ".git"
    refs_dir = git_dir / "refs" / "heads"
    refs_dir.mkdir(parents=True)

    # Normal ref file
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (refs_dir / "main").write_text("abcdef1234567890\n", encoding="utf-8")
    assert get_git_revision(tmp_path) == "abcdef1 (main)"

    # Fallback to packed-refs
    (refs_dir / "main").unlink()
    (git_dir / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        "9876543210fedcba refs/heads/main\n"
        "^0000000000000000\n",
        encoding="utf-8",
    )
    assert get_git_revision(tmp_path) == "9876543 (main)"

    # Detached HEAD
    (git_dir / "HEAD").write_text("1122334455667788\n", encoding="utf-8")
    assert get_git_revision(tmp_path) == "1122334"


@pytest.mark.asyncio
async def test_send_startup_notification(monkeypatch):
    import logging
    from unittest.mock import AsyncMock
    from aiogram import Bot
    from aiogram.types import LinkPreviewOptions
    import medphysbot

    monkeypatch.setattr(medphysbot, "LOG_CHANNEL_ID", -100777)
    monkeypatch.setattr(medphysbot, "DEBUG_MODE", False)
    monkeypatch.setattr(medphysbot, "get_git_revision", lambda: "347f922 (main)")
    monkeypatch.setattr(medphysbot, "get_process_rss_mb", lambda: 22.8)

    bot = AsyncMock(spec=Bot)
    logger = logging.getLogger("test_startup")

    # 1. Initial startup
    await medphysbot.send_startup_notification(bot, logger, reconnected=False)
    bot.send_message.assert_called_once()
    kwargs = bot.send_message.call_args[1]
    assert kwargs["chat_id"] == -100777
    assert kwargs["parse_mode"] == "HTML"
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    assert "🟢 <b>[MedPhysBot] Бот запущен</b>" in kwargs["text"]
    assert "<code>347f922 (main)</code>" in kwargs["text"]
    assert "<code>False</code>" in kwargs["text"]
    assert "22.8 МБ" in kwargs["text"]

    # 2. Reconnect without RAM metric
    bot.send_message.reset_mock()
    monkeypatch.setattr(medphysbot, "get_process_rss_mb", lambda: None)
    await medphysbot.send_startup_notification(bot, logger, reconnected=True)
    text_reconn = bot.send_message.call_args[1]["text"]
    assert "🔄 <b>[MedPhysBot] Бот переподключён</b>" in text_reconn
    assert "RAM:" not in text_reconn

    # 3. Disabled LOG_CHANNEL_ID skips send
    bot.send_message.reset_mock()
    monkeypatch.setattr(medphysbot, "LOG_CHANNEL_ID", -1)
    await medphysbot.send_startup_notification(bot, logger)
    bot.send_message.assert_not_called()

    # 4. Telegram error is swallowed safely
    monkeypatch.setattr(medphysbot, "LOG_CHANNEL_ID", -100777)
    bot.send_message.side_effect = RuntimeError("network down")
    await medphysbot.send_startup_notification(bot, logger)


def test_init_db_schema_and_migration(tmp_path, monkeypatch):
    import sqlite3
    from utils import db

    # 1. Fresh DB gets forwarded_news.group_msg_id and thanks table
    fresh_db = str(tmp_path / "fresh" / "bot.db")
    monkeypatch.setattr(db, "DB_PATH", fresh_db)
    db.init_db()

    conn = sqlite3.connect(fresh_db)
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(forwarded_news)").fetchall()}
        assert "group_msg_id" in cols
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "thanks" in tables
    finally:
        conn.close()

    # 2. Legacy DB without group_msg_id is migrated cleanly
    legacy_db = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(legacy_db)
    try:
        conn.execute(
            "CREATE TABLE forwarded_news (message_id INTEGER PRIMARY KEY, content_hash TEXT NOT NULL, forwarded_at TEXT)"
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy_db)
    db.init_db()

    conn = sqlite3.connect(legacy_db)
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(forwarded_news)").fetchall()}
        assert "group_msg_id" in cols
    finally:
        conn.close()


def test_html_safe_length_truncate_and_split():
    from utils.sender import visible_html_utf16_len, truncate_html_safe, split_text_safe

    sample = '<a href="https://example.com/very/long/path">Hi &amp; 😀</a>'
    # Visible text is "Hi & 😀" -> 5 + 2 = 7 UTF-16 units
    assert visible_html_utf16_len(sample) == 7

    # Fits -> HTML preserved untouched
    assert truncate_html_safe(sample, "Hi & 😀", 10) == sample

    # Exceeds -> plain truncated + escaped + ellipsis, no broken tags
    truncated = truncate_html_safe('<b>A &amp; B</b> <a href="https://x.com">hello</a>', "A & B hello", 6)
    assert "<a" not in truncated
    assert "<b>" not in truncated
    assert "&amp;" in truncated
    assert truncated.endswith("…")
    assert visible_html_utf16_len(truncated) <= 6

    # split_text_safe splits long HTML without leaving torn tags
    long_html = '<b>' + ("word " * 300) + '</b>'
    parts = split_text_safe(long_html, 1024, is_html=True)
    assert len(parts) == 2
    assert "<b>" not in parts[0] and "</b>" not in parts[1]
    assert all(visible_html_utf16_len(p) <= 1024 for p in parts)


def test_moderation_reasons_db_migration(tmp_path, monkeypatch):
    import sqlite3
    from utils import db

    legacy_db = str(tmp_path / "legacy_mod.db")
    conn = sqlite3.connect(legacy_db)
    try:
        conn.execute(
            "CREATE TABLE moderation (user_id INTEGER PRIMARY KEY, banned INTEGER DEFAULT 0, banned_at TEXT, muted_until TEXT)"
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy_db)
    db.init_db()

    db.mute_user(10, "2099-01-01T00:00:00+00:00", reason="флуд")
    status = db.get_user_status(10)
    assert status["muted"] is True
    assert status["mute_reason"] == "флуд"
    db.unmute_user(10)
    assert db.get_user_status(10)["mute_reason"] is None

    db.ban_user(11, "2026-12-29T20:00:00+00:00", reason="спам")
    status_ban = db.get_user_status(11)
    assert status_ban["banned"] is True
    assert status_ban["ban_reason"] == "спам"
    db.unban_user(11)
    assert db.get_user_status(11)["ban_reason"] is None


@pytest.mark.asyncio
async def test_throttling_middleware(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from aiogram import Bot
    from aiogram.types import Message, Chat, User
    from middlewares import throttling

    muted = {}
    logged = []
    monkeypatch.setattr(throttling, "is_banned", lambda uid: False)
    monkeypatch.setattr(throttling, "is_muted", lambda uid: False)
    monkeypatch.setattr(
        throttling,
        "mute_user",
        lambda uid, muted_until, reason=None: muted.update(uid=uid, until=muted_until, reason=reason),
    )

    async def fake_log(*args, **kwargs):
        logged.append((args, kwargs))

    monkeypatch.setattr("handlers.moderation.log_moderation_action", fake_log)

    mw = throttling.ThrottlingMiddleware(rate_limit=5, window_seconds=5.0, mute_minutes=10)
    handler = AsyncMock(return_value="ok")
    user = User(id=777, is_bot=False, first_name="Spammer")
    bot = AsyncMock(spec=Bot)

    def make_msg(chat_type="private"):
        m = MagicMock(spec=Message)
        m.chat = Chat(id=777 if chat_type == "private" else -1001, type=chat_type)
        m.from_user = user
        m.bot = bot
        m.answer = AsyncMock()
        return m

    # Non-private chats are never throttled
    for _ in range(7):
        assert await mw(handler, make_msg("supergroup"), {"bot": bot}) == "ok"
    assert handler.call_count == 7
    assert not muted

    # First 5 private messages pass
    handler.reset_mock()
    for _ in range(5):
        assert await mw(handler, make_msg("private"), {"bot": bot}) == "ok"
    assert handler.call_count == 5
    assert not muted

    # 6th message triggers auto-mute and blocks handler
    flood_msg = make_msg("private")
    res = await mw(handler, flood_msg, {"bot": bot})
    assert res is None
    assert handler.call_count == 5
    assert muted["uid"] == 777
    assert "флуд" in muted["reason"].lower()
    flood_msg.answer.assert_called_once()
    assert len(logged) == 1


def test_relay_text_db_migration_and_storage(tmp_path, monkeypatch):
    import sqlite3
    from utils import db

    legacy_db = str(tmp_path / "legacy_relay.db")
    conn = sqlite3.connect(legacy_db)
    try:
        conn.execute(
            "CREATE TABLE relay_map (forwarded_id INTEGER PRIMARY KEY, original_user_id INTEGER NOT NULL, original_message_id INTEGER NOT NULL, timestamp TEXT)"
        )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(db, "DB_PATH", legacy_db)
    db.init_db()

    db.save_mapping(9001, 123, 55)
    assert db.get_relay_text(9001) is None

    db.save_relay_text(9001, "Исходное сообщение")
    assert db.get_relay_text(9001) == "Исходное сообщение"

    db.save_relay_text(9001, "Изменённое сообщение")
    assert db.get_relay_text(9001) == "Изменённое сообщение"

    long_text = "x" * (db.MAX_STORED_RELAY_TEXT + 100)
    db.save_relay_text(9001, long_text)
    stored = db.get_relay_text(9001)
    assert stored.endswith("…")
    assert len(stored) == db.MAX_STORED_RELAY_TEXT + 1
