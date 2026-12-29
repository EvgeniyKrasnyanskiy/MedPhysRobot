import pytest
from unittest.mock import AsyncMock, MagicMock
from aiogram import Bot
from aiogram.types import Message, Chat
from utils.sender import send_content_to_group

@pytest.mark.asyncio
async def test_send_content_to_group_html():
    bot = AsyncMock(spec=Bot)
    chat = Chat(id=1, type="private")
    
    # Simulate a message with hidden link in HTML
    html_content = "Hello <a href=\"https://world.com\">world</a>"
    
    message = MagicMock(spec=Message)
    message.html_text = html_content
    message.text = "Hello world"
    message.caption = None
    message.chat = chat
    message.message_id = 123
    # Media types
    message.photo = None
    message.video = None
    message.document = None
    message.audio = None
    message.voice = None
    message.animation = None
    message.sticker = None
    message.video_note = None
    message.poll = None
    message.media_group_id = None
    
    prefix_html = "<b>HEADER</b> "
    
    await send_content_to_group(
        message=message,
        bot=bot,
        chat_id=999,
        prefix=prefix_html,
        parse_mode="HTML"
    )
    
    bot.send_message.assert_called_once()
    args, kwargs = bot.send_message.call_args
    
    assert kwargs["text"] == "<b>HEADER</b> Hello <a href=\"https://world.com\">world</a>"
    assert kwargs["parse_mode"] == "HTML"
    assert "link_preview_options" not in kwargs


@pytest.mark.asyncio
async def test_send_content_to_group_disable_preview():
    from aiogram.types import LinkPreviewOptions

    bot = AsyncMock(spec=Bot)
    chat = Chat(id=1, type="channel")

    message = MagicMock(spec=Message)
    message.html_text = 'Check <a href="https://example.com">link</a>'
    message.text = "Check link"
    message.caption = None
    message.chat = chat
    message.message_id = 124
    message.photo = None
    message.video = None
    message.document = None
    message.audio = None
    message.voice = None
    message.animation = None
    message.sticker = None
    message.video_note = None
    message.poll = None
    message.media_group_id = None

    await send_content_to_group(
        message=message,
        bot=bot,
        chat_id=999,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

    bot.send_message.assert_called_once()
    kwargs = bot.send_message.call_args[1]
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)


@pytest.mark.asyncio
async def test_forward_news_disables_link_preview(monkeypatch):
    from aiogram.types import LinkPreviewOptions
    from handlers import news_monitor

    monkeypatch.setattr(news_monitor, "is_hash_already_forwarded", lambda h: False)
    monkeypatch.setattr(news_monitor, "save_forwarded_news", lambda *a, **kw: None)
    monkeypatch.setattr(news_monitor, "resolve_topic_id_by_keywords", lambda m: None)

    bot = AsyncMock(spec=Bot)
    bot.send_message = AsyncMock(return_value=MagicMock(spec=Message, message_id=777))

    msg = MagicMock(spec=Message)
    msg.chat = Chat(id=news_monitor.MEDPHYSPRO_CHANNEL_ID, type="channel")
    msg.message_id = 42
    msg.content_type = "text"
    msg.text = "News https://example.com"
    msg.caption = None
    msg.html_text = "News https://example.com"
    msg.photo = None
    msg.video = None
    msg.document = None
    msg.audio = None
    msg.voice = None
    msg.animation = None
    msg.sticker = None
    msg.video_note = None
    msg.poll = None
    msg.media_group_id = None

    await news_monitor.forward_news(message=msg, bot=bot)

    bot.send_message.assert_called_once()
    kwargs = bot.send_message.call_args[1]
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)


@pytest.mark.asyncio
async def test_handle_edited_news_disables_link_preview(monkeypatch):
    from aiogram.types import LinkPreviewOptions
    from handlers import news_monitor

    monkeypatch.setattr(news_monitor, "get_group_msg_id", lambda mid: 777)

    bot = AsyncMock(spec=Bot)
    msg = MagicMock(spec=Message)
    msg.message_id = 42
    msg.text = "Updated news https://example.com"
    msg.caption = None
    msg.html_text = "Updated news https://example.com"

    await news_monitor.handle_edited_news(message=msg, bot=bot)

    bot.edit_message_text.assert_called_once()
    kwargs = bot.edit_message_text.call_args[1]
    assert kwargs["message_id"] == 777
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)


def test_strip_relay_header_and_extract_author_name():
    from utils.sender import extract_relay_author_name, strip_relay_header_html

    new_html = '📨 <b><a href="tg://user?id=123">Иван &amp; Ко</a></b> (@ivan_u)\nID: <code>123</code>\n\nТекст <b>поста</b> #дозиметрия'
    assert strip_relay_header_html(new_html) == "Текст <b>поста</b> #дозиметрия"
    assert extract_relay_author_name(new_html) == "Иван & Ко"

    edited_html = '✏️ <b><a href="tg://user?id=456">Мария</a></b> <i>(отредактировано)</i>\nID: <code>456</code>\n\nОбновлено'
    assert strip_relay_header_html(edited_html) == "Обновлено"
    assert extract_relay_author_name(edited_html) == "Мария"

    empty_after = '📨 <b><a href="tg://user?id=123">Анна</a></b>\nID: <code>123</code>'
    assert strip_relay_header_html(empty_after) == ""
    assert extract_relay_author_name(empty_after) == "Анна"

    plain_post = "Обычный пост без шапки"
    assert strip_relay_header_html(plain_post) == plain_post
    assert extract_relay_author_name(plain_post, "📨 Сообщение от Пётр (@petr)") == "Пётр"


@pytest.mark.asyncio
async def test_send_content_empty_override_skips_copy_message():
    from aiogram.types import PhotoSize

    bot = AsyncMock(spec=Bot)
    bot.send_photo = AsyncMock(return_value=MagicMock(spec=Message, message_id=999))

    msg = MagicMock(
        spec=Message,
        chat=Chat(id=-1001, type="supergroup"),
        message_id=50,
        content_type="photo",
        photo=[MagicMock(spec=PhotoSize, file_id="fid_photo")],
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        sticker=None,
        video_note=None,
        poll=None,
        media_group_id=None,
        html_text='📨 <b><a href="tg://user?id=1">Автор</a></b>\nID: <code>1</code>',
    )

    sent = await send_content_to_group(
        message=msg,
        bot=bot,
        chat_id=-1002,
        override_html="",
    )

    # Must NOT use copy_message (which would keep the relay header caption!)
    bot.copy_message.assert_not_called()
    bot.send_photo.assert_called_once()
    kwargs = bot.send_photo.call_args[1]
    assert kwargs["caption"] is None
    assert "reply_markup" not in kwargs
    assert len(sent) == 1
