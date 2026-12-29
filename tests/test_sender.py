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
