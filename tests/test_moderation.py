import pytest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock
from aiogram import Bot
from aiogram.types import Message, User, PhotoSize
from aiogram.exceptions import TelegramBadRequest
from handlers.moderation import (
    parse_mute_duration,
    extract_message_id_from_link,
    make_channel_post_link,
    send_to_channel
)

def test_parse_mute_duration_default():
    assert parse_mute_duration("/mute") == timedelta(hours=2)
    assert parse_mute_duration("/mute   ") == timedelta(hours=2)
    assert parse_mute_duration("/mute ") == timedelta(hours=2)

def test_parse_mute_duration_valid():
    assert parse_mute_duration("/mute 30m") == timedelta(minutes=30)
    assert parse_mute_duration("/mute 2h") == timedelta(hours=2)
    assert parse_mute_duration("/mute 5") == timedelta(hours=5)
    assert parse_mute_duration("/mute 3d") == timedelta(days=3)
    assert parse_mute_duration("/mute 1w") == timedelta(weeks=1)

def test_parse_mute_duration_invalid():
    assert parse_mute_duration("/mute abc") is None
    assert parse_mute_duration("/mute -5") is None
    assert parse_mute_duration("/mute 5x") is None


def test_extract_message_id_from_link():
    # Просто число
    assert extract_message_id_from_link("12345") == 12345
    assert extract_message_id_from_link("  67890  ") == 67890
    
    # Публичная ссылка
    assert extract_message_id_from_link("https://t.me/MedPhysProChannel/123") == 123
    assert extract_message_id_from_link("t.me/MedPhysProChannel/456") == 456
    
    # Приватная ссылка
    assert extract_message_id_from_link("https://t.me/c/1234567890/789") == 789
    assert extract_message_id_from_link("https://t.me/c/987654321/111?thread=222") == 111
    
    # Невалидные варианты
    assert extract_message_id_from_link("https://t.me/MedPhysProChannel") is None
    assert extract_message_id_from_link("abc") is None
    assert extract_message_id_from_link("") is None


def test_make_channel_post_link():
    # С юзернеймом
    assert make_channel_post_link(-10012345, 999, "MedPhysProChannel") == "https://t.me/MedPhysProChannel/999"
    assert make_channel_post_link(-10012345, 999, "@MedPhysProChannel") == "https://t.me/MedPhysProChannel/999"
    
    # Без юзернейма (приватный)
    assert make_channel_post_link(-100123456789, 777) == "https://t.me/c/123456789/777"
    assert make_channel_post_link(-123456789, 777) == "https://t.me/c/123456789/777"


@pytest.mark.asyncio
async def test_send_to_channel_edit_text_success():
    bot = AsyncMock(spec=Bot)
    
    # Сообщение-ответ (текстовое)
    reply_message = MagicMock(spec=Message)
    reply_message.photo = None
    reply_message.video = None
    reply_message.document = None
    reply_message.audio = None
    reply_message.animation = None
    reply_message.html_text = "<b>New Text</b>"
    reply_message.message_id = 100
    
    # Наша команда /send_to_channel 456
    message = MagicMock(spec=Message)
    message.reply_to_message = reply_message
    message.bot = bot
    message.from_user = User(id=123, is_bot=False, first_name="Admin", full_name="Super Admin")
    message.reply = AsyncMock()
    
    # Вызываем редактирование
    await send_to_channel(message, "456")
    
    # Проверяем, что вызвана правильная функция API
    bot.edit_message_text.assert_called_once()
    kwargs = bot.edit_message_text.call_args[1]
    assert kwargs["message_id"] == 456
    assert kwargs["text"] == "<b>New Text</b>"
    assert kwargs["parse_mode"] == "HTML"
    
    # Проверяем отправку лога
    bot.send_message.assert_called_once()
    
    # Проверяем ответ администратору
    message.reply.assert_called_once_with("✅ Сообщение в канале успешно отредактировано")


@pytest.mark.asyncio
async def test_send_to_channel_edit_caption_success():
    bot = AsyncMock(spec=Bot)
    
    # Сообщение-ответ (с фото)
    reply_message = MagicMock(spec=Message)
    reply_message.photo = [MagicMock(spec=PhotoSize)]
    reply_message.video = None
    reply_message.document = None
    reply_message.audio = None
    reply_message.animation = None
    reply_message.html_text = "<i>New Caption</i>"
    reply_message.message_id = 100
    
    # Наша команда /send_to_channel https://t.me/c/123/789
    message = MagicMock(spec=Message)
    message.reply_to_message = reply_message
    message.bot = bot
    message.from_user = User(id=123, is_bot=False, first_name="Admin", full_name="Super Admin")
    message.reply = AsyncMock()
    
    # Вызываем редактирование
    await send_to_channel(message, "https://t.me/c/123/789")
    
    # Проверяем, что вызвана правильная функция API для медиа (caption)
    bot.edit_message_caption.assert_called_once()
    kwargs = bot.edit_message_caption.call_args[1]
    assert kwargs["message_id"] == 789
    assert kwargs["caption"] == "<i>New Caption</i>"
    assert kwargs["parse_mode"] == "HTML"
    
    # Проверяем лог и ответ
    bot.send_message.assert_called_once()
    message.reply.assert_called_once_with("✅ Сообщение в канале успешно отредактировано")


@pytest.mark.asyncio
async def test_send_to_channel_edit_error():
    bot = AsyncMock(spec=Bot)
    # Симулируем ошибку при вызове edit_message_text
    bot.edit_message_text.side_effect = TelegramBadRequest(
        message="Bad Request: message can't be edited",
        method=MagicMock()
    )
    
    reply_message = MagicMock(spec=Message)
    reply_message.photo = None
    reply_message.video = None
    reply_message.document = None
    reply_message.audio = None
    reply_message.animation = None
    reply_message.html_text = "<b>Some Text</b>"
    
    message = MagicMock(spec=Message)
    message.reply_to_message = reply_message
    message.bot = bot
    message.from_user = User(id=123, is_bot=False, first_name="Admin", full_name="Super Admin")
    message.reply = AsyncMock()
    
    await send_to_channel(message, "999")
    
    # Проверяем, что бот ответил сообщением об ошибке
    message.reply.assert_called_once()
    error_reply = message.reply.call_args[0][0]
    assert "❌ Не удалось отредактировать сообщение в канале" in error_reply


def test_extract_user_id_from_reply_bot_protection(monkeypatch):
    from handlers.moderation import extract_user_id_from_reply
    
    bot = MagicMock(spec=Bot)
    bot.id = 999
    
    reply_msg = MagicMock(spec=Message, message_id=1234)
    reply_msg.from_user = User(id=999, is_bot=True, first_name="Bot")
    
    msg = MagicMock(spec=Message)
    msg.bot = bot
    msg.reply_to_message = reply_msg
    
    monkeypatch.setattr("handlers.moderation.get_user_by_forwarded", lambda msg_id: None)
    
    # Must NOT return bot.id
    assert extract_user_id_from_reply(msg) is None


@pytest.mark.asyncio
async def test_cmd_send_to_pro_group_without_reply(monkeypatch):
    from handlers.moderation import cmd_send_to_pro_group
    from utils.config import ADMIN_GROUP_ID

    msg = MagicMock(spec=Message, chat=MagicMock(id=ADMIN_GROUP_ID), reply_to_message=None)
    reply_mock = AsyncMock()
    msg.reply = reply_mock
    msg.delete = AsyncMock()

    info_mock = MagicMock()
    info_mock.delete = AsyncMock()
    reply_mock.return_value = info_mock

    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    await cmd_send_to_pro_group(msg)
    msg.reply.assert_called_once()
    assert "/pro" in msg.reply.call_args[0][0]


@pytest.mark.asyncio
async def test_cmd_send_to_channel_without_reply(monkeypatch):
    from handlers.moderation import cmd_send_to_channel
    from utils.config import ADMIN_GROUP_ID

    msg = MagicMock(spec=Message, chat=MagicMock(id=ADMIN_GROUP_ID), reply_to_message=None)
    reply_mock = AsyncMock()
    msg.reply = reply_mock
    msg.delete = AsyncMock()

    info_mock = MagicMock()
    info_mock.delete = AsyncMock()
    reply_mock.return_value = info_mock

    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    await cmd_send_to_channel(msg)
    msg.reply.assert_called_once()
    assert "/channel" in msg.reply.call_args[0][0]


@pytest.mark.asyncio
async def test_send_to_pro_group_edit_text_success():
    from handlers.moderation import send_to_pro_group
    
    bot = AsyncMock(spec=Bot)
    
    reply_message = MagicMock(spec=Message, message_id=555)
    reply_message.photo = None
    reply_message.video = None
    reply_message.document = None
    reply_message.audio = None
    reply_message.animation = None
    reply_message.html_text = "<b>Updated Group Text</b>"
    
    message = MagicMock(spec=Message)
    message.reply_to_message = reply_message
    message.bot = bot
    message.from_user = User(id=123, is_bot=False, first_name="Admin", full_name="Super Admin")
    message.reply = AsyncMock()
    
    await send_to_pro_group(message, "https://t.me/c/1234567890/40322")
    
    bot.edit_message_text.assert_called_once()
    kwargs = bot.edit_message_text.call_args[1]
    assert kwargs["message_id"] == 40322
    assert kwargs["text"] == "<b>Updated Group Text</b>"
    assert kwargs["parse_mode"] == "HTML"
    
    message.reply.assert_called_once()
    assert "✅ Сообщение в PRO-группе успешно отредактировано" in message.reply.call_args[0][0]


@pytest.mark.asyncio
async def test_log_channel_cards_include_profile_and_disable_preview(monkeypatch):
    from aiogram.types import LinkPreviewOptions
    from handlers import moderation

    monkeypatch.setattr(moderation, "LOG_CHANNEL_ID", -100555)
    monkeypatch.setattr(moderation, "MEDPHYSPRO_CHANNEL_USERNAME", "MedPhysProChannel")
    monkeypatch.setattr(moderation, "resolve_topic_id_by_keywords", lambda m: 24852)
    monkeypatch.setattr(
        moderation,
        "send_content_to_group",
        AsyncMock(return_value=[MagicMock(message_id=321)]),
    )

    bot = AsyncMock(spec=Bot)
    admin = User(id=123, is_bot=False, first_name="Super", last_name="Admin", username="admin_u")
    reply_message = MagicMock(
        spec=Message,
        message_id=555,
        photo=None,
        video=None,
        document=None,
        audio=None,
        animation=None,
        html_text="<b>Post</b>",
        content_type="text",
    )
    msg = MagicMock(spec=Message, reply_to_message=reply_message, bot=bot, from_user=admin)
    msg.reply = AsyncMock()

    # 1. send_to_channel (send mode)
    await moderation.send_to_channel(msg, "")
    ch_kwargs = bot.send_message.call_args[1]
    assert ch_kwargs["chat_id"] == -100555
    assert ch_kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    assert '<a href="tg://user?id=123">Super Admin</a>' in ch_kwargs["text"]
    assert "(@admin_u)" in ch_kwargs["text"]
    assert "<code>123</code>" in ch_kwargs["text"]
    assert '<a href="https://t.me/MedPhysProChannel/321">ID 321</a>' in ch_kwargs["text"]

    # 2. send_to_pro_group (send mode)
    bot.send_message.reset_mock()
    await moderation.send_to_pro_group(msg, "")
    grp_kwargs = bot.send_message.call_args[1]
    assert grp_kwargs["chat_id"] == -100555
    assert grp_kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    assert '<a href="tg://user?id=123">Super Admin</a>' in grp_kwargs["text"]
    assert "(@admin_u)" in grp_kwargs["text"]
    assert "<code>123</code>" in grp_kwargs["text"]
    assert "/321\">ID 321</a>" in grp_kwargs["text"]

    # 3. LOG_CHANNEL_ID == -1 skips log message
    bot.send_message.reset_mock()
    monkeypatch.setattr(moderation, "LOG_CHANNEL_ID", -1)
    await moderation.send_to_channel(msg, "456")
    bot.send_message.assert_not_called()


def test_format_dt_human():
    from handlers.moderation import format_dt_human

    # 20:15 UTC -> 23:15 МСК
    assert format_dt_human("2026-12-29T20:15:33.123456+00:00") == "29.12.2026 23:15 МСК"
    assert format_dt_human(None) == "неизвестно"
    assert format_dt_human("not-a-date") == "not-a-date"


@pytest.mark.asyncio
async def test_cmd_ban_uses_current_utc_not_plus_2h(monkeypatch):
    from datetime import datetime, timezone
    from handlers import moderation

    captured = {}
    monkeypatch.setattr(moderation, "extract_user_id_from_reply", lambda m: 456)
    monkeypatch.setattr(
        moderation,
        "ban_user",
        lambda uid, banned_at, reason=None: captured.update(uid=uid, banned_at=banned_at, reason=reason),
    )

    bot = AsyncMock(spec=Bot)
    msg = MagicMock(
        spec=Message,
        chat=MagicMock(id=moderation.ADMIN_GROUP_ID),
        reply_to_message=MagicMock(spec=Message),
        from_user=User(id=123, is_bot=False, first_name="Admin"),
        text="/ban",
    )
    msg.reply = AsyncMock()

    before = datetime.now(timezone.utc)
    await moderation.cmd_ban(msg, bot)
    after = datetime.now(timezone.utc)

    parsed = datetime.fromisoformat(captured["banned_at"])
    assert before <= parsed <= after
    assert msg.reply.call_args[1]["parse_mode"] == "HTML"
    assert 'href="tg://user?id=456"' in msg.reply.call_args[0][0]
    assert "МСК" in msg.reply.call_args[0][0]


@pytest.mark.asyncio
async def test_cmd_mute_invalid_format_uses_html_code(monkeypatch):
    from handlers import moderation

    monkeypatch.setattr(moderation, "extract_user_id_from_reply", lambda m: 456)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    info_mock = MagicMock()
    info_mock.delete = AsyncMock()
    msg = MagicMock(
        spec=Message,
        chat=MagicMock(id=moderation.ADMIN_GROUP_ID),
        reply_to_message=MagicMock(spec=Message),
        from_user=User(id=123, is_bot=False, first_name="Admin"),
        text="/mute abc",
    )
    msg.reply = AsyncMock(return_value=info_mock)
    msg.delete = AsyncMock()

    await moderation.cmd_mute(msg, AsyncMock(spec=Bot))

    msg.reply.assert_called_once()
    text = msg.reply.call_args[0][0]
    assert "`" not in text
    assert "<code>" in text
    assert msg.reply.call_args[1]["parse_mode"] == "HTML"


def test_parse_mute_args_and_ban_reason():
    from handlers.moderation import parse_mute_args, parse_ban_reason

    assert parse_mute_args("/mute") == (timedelta(hours=2), None, "2h")
    assert parse_mute_args("/mute 30m") == (timedelta(minutes=30), None, "30m")
    assert parse_mute_args("/mute 2h спам ссылками") == (timedelta(hours=2), "спам ссылками", "2h")
    assert parse_mute_args("/mute badarg") == (None, None, "")
    assert parse_ban_reason("/ban") is None
    assert parse_ban_reason("/ban нарушение правил") == "нарушение правил"


@pytest.mark.asyncio
async def test_cmd_mute_and_ban_with_reasons_and_log_card(monkeypatch):
    from aiogram.types import LinkPreviewOptions
    from handlers import moderation

    captured_mute = {}
    captured_ban = {}
    monkeypatch.setattr(moderation, "LOG_CHANNEL_ID", -100777)
    monkeypatch.setattr(moderation, "extract_user_id_from_reply", lambda m: 456)
    monkeypatch.setattr(
        moderation,
        "mute_user",
        lambda uid, muted_until, reason=None: captured_mute.update(uid=uid, until=muted_until, reason=reason),
    )
    monkeypatch.setattr(
        moderation,
        "ban_user",
        lambda uid, banned_at, reason=None: captured_ban.update(uid=uid, at=banned_at, reason=reason),
    )

    bot = AsyncMock(spec=Bot)
    admin = User(id=123, is_bot=False, first_name="Admin", username="adm")

    mute_msg = MagicMock(
        spec=Message,
        chat=MagicMock(id=moderation.ADMIN_GROUP_ID),
        reply_to_message=MagicMock(spec=Message),
        from_user=admin,
        text="/mute 45m <флуд>",
    )
    mute_msg.reply = AsyncMock()
    await moderation.cmd_mute(mute_msg, bot)

    assert captured_mute["uid"] == 456
    assert captured_mute["reason"] == "<флуд>"
    assert "&lt;флуд&gt;" in mute_msg.reply.call_args[0][0]
    # Last send_message call is LOG_CHANNEL_ID card
    log_call = bot.send_message.call_args[1]
    assert log_call["chat_id"] == -100777
    assert log_call["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    assert "&lt;флуд&gt;" in log_call["text"]
    assert "(@adm)" in log_call["text"]

    bot.send_message.reset_mock()
    ban_msg = MagicMock(
        spec=Message,
        chat=MagicMock(id=moderation.ADMIN_GROUP_ID),
        reply_to_message=MagicMock(spec=Message),
        from_user=admin,
        text="/ban реклама",
    )
    ban_msg.reply = AsyncMock()
    await moderation.cmd_ban(ban_msg, bot)

    assert captured_ban["uid"] == 456
    assert captured_ban["reason"] == "реклама"
    assert "реклама" in ban_msg.reply.call_args[0][0]
    log_call = bot.send_message.call_args[1]
    assert log_call["chat_id"] == -100777
    assert "реклама" in log_call["text"]


@pytest.mark.asyncio
async def test_cmd_status_shows_reasons(monkeypatch):
    from handlers import moderation

    monkeypatch.setattr(moderation, "extract_user_id_from_reply", lambda m: 456)
    monkeypatch.setattr(
        moderation,
        "get_user_status",
        lambda uid: {
            "banned": False,
            "banned_at": None,
            "ban_reason": None,
            "muted": True,
            "muted_until": "2026-12-30T10:00:00+00:00",
            "mute_reason": "частый флуд",
        },
    )

    msg = MagicMock(spec=Message, chat=MagicMock(id=moderation.ADMIN_GROUP_ID))
    msg.answer = AsyncMock()
    await moderation.cmd_status(msg)
    text = msg.answer.call_args[0][0]
    assert "частый флуд" in text
    assert "30.12.2026 13:00 МСК" in text


