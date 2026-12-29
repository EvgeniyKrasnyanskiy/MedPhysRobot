import pytest
import html
from aiogram.types import User, Message
from handlers.relay import format_header

def test_format_header_basic():
    user = User(id=123, is_bot=False, first_name="Ivan", username="ivan_test")
    html_text = format_header(user)
    
    assert "Ivan" in html_text
    assert "@ivan_test" in html_text
    assert "123" in html_text
    assert "<b>" in html_text
    assert "tg://user?id=123" in html_text
    assert "<code>" in html_text

def test_format_header_no_username():
    user = User(id=456, is_bot=False, first_name="NoName")
    html_text = format_header(user)
    
    assert "NoName" in html_text
    assert "@" not in html_text
    assert "456" in html_text

def test_album_caption_logic():
    user = User(id=1, is_bot=False, first_name="User")
    header_html = format_header(user)
    
    user_html = "<i>Photo 1</i>"
    caption = header_html + user_html
    
    assert caption.startswith("📨")
    assert "<i>Photo 1</i>" in caption
    assert "<b>" in caption


@pytest.mark.asyncio
async def test_handle_group_reply_ignored_when_not_bot_reply():
    from handlers.relay import handle_group_reply
    from unittest.mock import AsyncMock, MagicMock
    from aiogram import Bot
    
    bot = AsyncMock(spec=Bot)
    bot.id = 99999
    
    # Сообщение, на которое отвечают (отправлено другим админом, не ботом)
    reply_to_message = MagicMock(spec=Message)
    reply_to_message.message_id = 555
    reply_to_message.from_user = User(id=11111, is_bot=False, first_name="OtherAdmin")
    
    # Наш ответ
    message = MagicMock(spec=Message)
    message.reply_to_message = reply_to_message
    message.reply = AsyncMock()
    
    await handle_group_reply(message=message, bot=bot)
    message.reply.assert_not_called()


@pytest.mark.asyncio
async def test_handle_admin_edit_ignored_when_not_bot_reply():
    from handlers.relay import handle_admin_edit
    from unittest.mock import AsyncMock, MagicMock
    from aiogram import Bot
    
    bot = AsyncMock(spec=Bot)
    bot.id = 99999
    
    # 1. Сообщение, не являющееся ответом вообще
    message_no_reply = MagicMock(spec=Message)
    message_no_reply.reply_to_message = None
    message_no_reply.reply = AsyncMock()
    
    await handle_admin_edit(message=message_no_reply, bot=bot)
    message_no_reply.reply.assert_not_called()
    
    # 2. Сообщение, являющееся ответом на сообщение другого админа (не бота)
    reply_to_message = MagicMock(spec=Message)
    reply_to_message.from_user = User(id=11111, is_bot=False, first_name="OtherAdmin")
    
    message_admin_reply = MagicMock(spec=Message)
    message_admin_reply.reply_to_message = reply_to_message
    message_admin_reply.reply = AsyncMock()
    
    await handle_admin_edit(message=message_admin_reply, bot=bot)
    message_admin_reply.reply.assert_not_called()


def test_partition_media_album():
    from handlers.relay import partition_media_album
    from aiogram.types import Document, PhotoSize, Audio
    from unittest.mock import MagicMock

    def mock_msg(doc=False, photo=False, audio=False):
        m = MagicMock(spec=Message)
        m.document = MagicMock(spec=Document) if doc else None
        m.photo = [MagicMock(spec=PhotoSize)] if photo else None
        m.video = None
        m.audio = MagicMock(spec=Audio) if audio else None
        return m

    # 3 documents
    album_docs = [mock_msg(doc=True) for _ in range(3)]
    groups = partition_media_album(album_docs)
    assert len(groups) == 1
    assert len(groups[0]) == 3

    # 2 photos and 2 docs (mixed) -> separated into 2 groups
    mixed_album = [mock_msg(photo=True), mock_msg(photo=True), mock_msg(doc=True), mock_msg(doc=True)]
    groups = partition_media_album(mixed_album)
    assert len(groups) == 2
    assert len(groups[0]) == 2
    assert len(groups[1]) == 2


@pytest.mark.asyncio
async def test_handle_private_message_document_album(monkeypatch):
    from handlers.relay import handle_private_message
    from unittest.mock import AsyncMock, MagicMock
    from aiogram.types import Document, InputMediaDocument

    # Mock DB functions
    saved_mappings = []
    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.save_mapping", lambda fwd_id, uid, orig_id: saved_mappings.append((fwd_id, uid, orig_id)))

    user = User(id=777, is_bot=False, first_name="DocSender")
    bot = AsyncMock()

    # Simulate 2 sent messages returned by bot.send_media_group
    sent_msg1 = MagicMock(spec=Message, message_id=1001)
    sent_msg2 = MagicMock(spec=Message, message_id=1002)
    bot.send_media_group = AsyncMock(return_value=[sent_msg1, sent_msg2])

    doc1 = MagicMock(spec=Document, file_id="doc_fid_1")
    doc2 = MagicMock(spec=Document, file_id="doc_fid_2")

    msg1 = MagicMock(spec=Message, message_id=501, from_user=user, photo=None, video=None, audio=None, document=doc1, html_text="Report 1")
    msg1.answer = AsyncMock()
    msg2 = MagicMock(spec=Message, message_id=502, from_user=user, photo=None, video=None, audio=None, document=doc2, html_text="Report 2")
    msg2.answer = AsyncMock()

    album = [msg1, msg2]

    await handle_private_message(message=msg1, bot=bot, album=album)

    # Verify send_media_group was called with InputMediaDocument
    bot.send_media_group.assert_called_once()
    call_args = bot.send_media_group.call_args[1]
    media_list = call_args["media"]
    assert len(media_list) == 2
    assert isinstance(media_list[0], InputMediaDocument)
    assert isinstance(media_list[1], InputMediaDocument)
    assert media_list[0].media == "doc_fid_1"
    assert media_list[1].media == "doc_fid_2"

    # Verify mappings saved for BOTH files
    assert len(saved_mappings) == 2
    assert saved_mappings[0] == (1001, 777, 501)
    assert saved_mappings[1] == (1002, 777, 502)

    msg1.answer.assert_called_once_with("✅ Ваше сообщение получено!")


@pytest.mark.asyncio
async def test_handle_private_message_album_long_caption(monkeypatch):
    from handlers.relay import handle_private_message
    from unittest.mock import AsyncMock, MagicMock
    from aiogram.types import Document

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.save_mapping", lambda *args: None)

    user = User(id=888, is_bot=False, first_name="LongDescUser")
    bot = AsyncMock()

    sent_msg1 = MagicMock(spec=Message, message_id=2001)
    sent_msg2 = MagicMock(spec=Message, message_id=2002)
    bot.send_media_group = AsyncMock(return_value=[sent_msg1, sent_msg2])
    bot.send_message = AsyncMock()

    doc1 = MagicMock(spec=Document, file_id="doc_fid_1")
    doc2 = MagicMock(spec=Document, file_id="doc_fid_2")

    # Caption that exceeds 1024 chars
    long_text = "A" * 1050
    msg1 = MagicMock(spec=Message, message_id=601, from_user=user, photo=None, video=None, audio=None, document=doc1, html_text=long_text)
    msg1.answer = AsyncMock()
    msg2 = MagicMock(spec=Message, message_id=602, from_user=user, photo=None, video=None, audio=None, document=doc2, html_text="")

    await handle_private_message(message=msg1, bot=bot, album=[msg1, msg2])

    # Header was sent separately as send_message
    bot.send_message.assert_called()
    bot.send_media_group.assert_called_once()


def test_format_header_edited_and_escaping():
    user = User(id=123, is_bot=False, first_name="Ivan <A&B>", username="ivan_test")
    html_text = format_header(user, edited=True)

    assert html_text.startswith("✏️ ")
    assert "(отредактировано)" in html_text
    assert "Ivan &lt;A&amp;B&gt;" in html_text
    assert 'href="tg://user?id=123"' in html_text
    assert "(@ivan_test)" in html_text
    assert "<code>123</code>" in html_text
    # Compact 2-line layout before trailing blank line separator
    assert html_text.rstrip("\n").count("\n") == 1


@pytest.mark.asyncio
async def test_handle_edited_private_message_preserves_header_text(monkeypatch):
    from handlers.relay import handle_edited_private_message
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.get_admin_msg_id", lambda uid, mid: 500)

    user = User(id=123, is_bot=False, first_name="Ivan", username="ivan_test")
    bot = AsyncMock()
    msg = MagicMock(
        spec=Message,
        message_id=10,
        from_user=user,
        photo=None,
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        text="Updated text",
        caption=None,
        html_text="<b>Updated</b> text",
    )

    await handle_edited_private_message(message=msg, bot=bot)

    bot.edit_message_text.assert_called_once()
    kwargs = bot.edit_message_text.call_args[1]
    assert kwargs["message_id"] == 500
    assert kwargs["parse_mode"] == "HTML"
    assert 'href="tg://user?id=123"' in kwargs["text"]
    assert "(@ivan_test)" in kwargs["text"]
    assert "<code>123</code>" in kwargs["text"]
    assert "(отредактировано)" in kwargs["text"]
    assert "<b>Updated</b> text" in kwargs["text"]


@pytest.mark.asyncio
async def test_handle_edited_private_message_no_username(monkeypatch):
    from handlers.relay import handle_edited_private_message
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.get_admin_msg_id", lambda uid, mid: 501)

    user = User(id=456, is_bot=False, first_name="NoUserName")
    bot = AsyncMock()
    msg = MagicMock(
        spec=Message,
        message_id=11,
        from_user=user,
        photo=None,
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        text="Fixed typo",
        caption=None,
        html_text="Fixed typo",
    )

    await handle_edited_private_message(message=msg, bot=bot)

    bot.edit_message_text.assert_called_once()
    text = bot.edit_message_text.call_args[1]["text"]
    assert 'href="tg://user?id=456"' in text
    assert "<code>456</code>" in text
    assert "@" not in text
    assert "(отредактировано)" in text
    assert "Fixed typo" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("media_attr", ["photo", "video", "document", "audio", "voice", "animation"])
async def test_handle_edited_private_message_media_captions(monkeypatch, media_attr):
    from handlers.relay import handle_edited_private_message
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.get_admin_msg_id", lambda uid, mid: 600)

    user = User(id=777, is_bot=False, first_name="MediaUser", username="media_u")
    bot = AsyncMock()
    media_kwargs = {k: None for k in ("photo", "video", "document", "audio", "voice", "animation")}
    media_kwargs[media_attr] = [MagicMock()] if media_attr == "photo" else MagicMock()

    msg = MagicMock(
        spec=Message,
        message_id=20,
        from_user=user,
        text=None,
        caption="New caption",
        html_text="<i>New caption</i>",
        **media_kwargs,
    )

    await handle_edited_private_message(message=msg, bot=bot)

    bot.edit_message_caption.assert_called_once()
    kwargs = bot.edit_message_caption.call_args[1]
    assert kwargs["message_id"] == 600
    assert kwargs["parse_mode"] == "HTML"
    assert 'href="tg://user?id=777"' in kwargs["caption"]
    assert "(@media_u)" in kwargs["caption"]
    assert "<code>777</code>" in kwargs["caption"]
    assert "(отредактировано)" in kwargs["caption"]
    assert "<i>New caption</i>" in kwargs["caption"]


@pytest.mark.asyncio
async def test_handle_edited_private_message_long_caption_truncated(monkeypatch):
    from handlers.relay import handle_edited_private_message
    from utils.sender import utf16_len
    from unittest.mock import AsyncMock, MagicMock
    import re

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.get_admin_msg_id", lambda uid, mid: 601)

    user = User(id=778, is_bot=False, first_name="LongCap", username="longcap")
    bot = AsyncMock()
    long_plain = "😀" * 550 + " <tag>"
    msg = MagicMock(
        spec=Message,
        message_id=21,
        from_user=user,
        photo=[MagicMock()],
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        text=None,
        caption=long_plain,
        html_text=html.escape(long_plain),
    )

    await handle_edited_private_message(message=msg, bot=bot)

    bot.edit_message_caption.assert_called_once()
    caption_html = bot.edit_message_caption.call_args[1]["caption"]
    assert 'href="tg://user?id=778"' in caption_html
    assert caption_html.endswith("…")
    plain_rendered = html.unescape(re.sub(r"<[^>]+>", "", caption_html))
    assert utf16_len(plain_rendered) <= 1024


@pytest.mark.asyncio
@pytest.mark.parametrize("banned,muted", [(True, False), (False, True)])
async def test_handle_edited_private_message_ignored_when_restricted(monkeypatch, banned, muted):
    from handlers.relay import handle_edited_private_message
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: banned)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: muted)

    user = User(id=321, is_bot=False, first_name="Blocked")
    bot = AsyncMock()
    msg = MagicMock(spec=Message, message_id=30, from_user=user, text="Edit attempt")

    await handle_edited_private_message(message=msg, bot=bot)

    bot.edit_message_text.assert_not_called()
    bot.edit_message_caption.assert_not_called()


@pytest.mark.asyncio
async def test_handle_edited_private_message_not_modified_ignored(monkeypatch):
    from handlers.relay import handle_edited_private_message
    from aiogram.exceptions import TelegramBadRequest
    from unittest.mock import AsyncMock, MagicMock

    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.get_admin_msg_id", lambda uid, mid: 602)

    user = User(id=999, is_bot=False, first_name="SameText")
    bot = AsyncMock()
    bot.edit_message_text.side_effect = TelegramBadRequest(
        message="Bad Request: message is not modified",
        method=MagicMock(),
    )
    msg = MagicMock(
        spec=Message,
        message_id=40,
        from_user=user,
        photo=None,
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        text="Same",
        caption=None,
        html_text="Same",
    )

    await handle_edited_private_message(message=msg, bot=bot)
    bot.edit_message_text.assert_called_once()


@pytest.mark.asyncio
async def test_handle_private_message_forwarded_saves_both_mappings(monkeypatch):
    from handlers.relay import handle_private_message
    from unittest.mock import AsyncMock, MagicMock

    saved = []
    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.save_mapping", lambda fwd_id, uid, orig_id: saved.append((fwd_id, uid, orig_id)))

    user = User(id=555, is_bot=False, first_name="Forwarder")
    bot = AsyncMock()
    bot.send_message = AsyncMock(return_value=MagicMock(spec=Message, message_id=9001))
    bot.forward_message = AsyncMock(return_value=MagicMock(spec=Message, message_id=9002))

    msg = MagicMock(
        spec=Message,
        message_id=70,
        from_user=user,
        chat=MagicMock(id=555),
        forward_origin=MagicMock(),
        forward_from_chat=None,
        forward_from=None,
    )
    msg.answer = AsyncMock()

    await handle_private_message(message=msg, bot=bot, album=None)

    assert saved == [(9001, 555, 70), (9002, 555, 70)]


@pytest.mark.asyncio
async def test_handle_private_message_single_saves_all_parts(monkeypatch):
    from handlers.relay import handle_private_message
    from unittest.mock import AsyncMock, MagicMock

    saved = []
    monkeypatch.setattr("handlers.relay.is_banned", lambda uid: False)
    monkeypatch.setattr("handlers.relay.is_muted", lambda uid: False)
    monkeypatch.setattr("handlers.relay.save_mapping", lambda fwd_id, uid, orig_id: saved.append((fwd_id, uid, orig_id)))
    monkeypatch.setattr(
        "handlers.relay.relay_content",
        AsyncMock(return_value=[MagicMock(message_id=8001), MagicMock(message_id=8002)]),
    )

    user = User(id=556, is_bot=False, first_name="LongSender")
    bot = AsyncMock()
    msg = MagicMock(
        spec=Message,
        message_id=71,
        from_user=user,
        forward_origin=None,
        forward_from_chat=None,
        forward_from=None,
    )
    msg.answer = AsyncMock()

    await handle_private_message(message=msg, bot=bot, album=None)

    assert saved == [(8001, 556, 71), (8002, 556, 71)]


def test_admin_and_confirm_keyboards():
    from handlers.relay import build_admin_keyboard, build_confirm_keyboard

    kb = build_admin_keyboard(123, "ivan_u")
    assert len(kb.inline_keyboard) == 2
    assert kb.inline_keyboard[0][0].callback_data == "adm:ch:123"
    assert kb.inline_keyboard[0][1].callback_data == "adm:pro:123"
    assert kb.inline_keyboard[1][0].url == "https://t.me/ivan_u"
    assert kb.inline_keyboard[1][1].callback_data == "adm:mute:123"
    assert kb.inline_keyboard[1][2].callback_data == "adm:ban:123"

    kb_no_user = build_admin_keyboard(456, None)
    assert kb_no_user.inline_keyboard[1][0].url == "tg://user?id=456"

    kb_no_profile = build_admin_keyboard(456, None, include_profile=False)
    assert len(kb_no_profile.inline_keyboard[1]) == 2
    assert all(b.url is None for b in kb_no_profile.inline_keyboard[1])

    # Option 1 confirmation keyboard offers both Anonymous and With Author Name
    confirm_ch = build_confirm_keyboard("ch", 123)
    assert confirm_ch.inline_keyboard[0][0].callback_data == "adm_ok:ch_anon:123"
    assert confirm_ch.inline_keyboard[0][1].callback_data == "adm_ok:ch_named:123"
    assert confirm_ch.inline_keyboard[1][0].callback_data == "adm_no:123"

    confirm_mute = build_confirm_keyboard("mute", 123)
    assert confirm_mute.inline_keyboard[0][0].callback_data == "adm_ok:mute:123"
    assert confirm_mute.inline_keyboard[0][1].callback_data == "adm_no:123"


@pytest.mark.asyncio
async def test_send_relayed_with_keyboard_privacy_fallback(monkeypatch):
    from handlers import relay
    from aiogram.exceptions import TelegramBadRequest
    from unittest.mock import AsyncMock, MagicMock

    calls = []

    async def fake_relay(message, bot, header_html="", reply_markup=None):
        calls.append(reply_markup)
        if len(calls) == 1:
            raise TelegramBadRequest(
                message="Bad Request: BUTTON_USER_PRIVACY_RESTRICTED",
                method=MagicMock(),
            )
        return [MagicMock(message_id=101)]

    monkeypatch.setattr(relay, "relay_content", fake_relay)

    user = User(id=777, is_bot=False, first_name="PrivateUser")
    result = await relay.send_relayed_with_keyboard(MagicMock(spec=Message), AsyncMock(), "header", user)

    assert len(result) == 1
    assert len(calls) == 2
    # First attempt had profile button, retry dropped only profile button
    assert any(b.text == "👤 Профиль" for row in calls[0].inline_keyboard for b in row)
    assert all(b.text != "👤 Профиль" for row in calls[1].inline_keyboard for b in row)
    assert any(b.text == "📢 В канал" for row in calls[1].inline_keyboard for b in row)


@pytest.mark.asyncio
async def test_admin_callbacks_publish_anon_and_named(monkeypatch):
    from handlers import relay
    from unittest.mock import AsyncMock, MagicMock

    sent_calls = []

    async def fake_send(**kwargs):
        sent_calls.append(kwargs)
        return [MagicMock(message_id=501)]

    monkeypatch.setattr(relay, "send_content_to_group", fake_send)
    monkeypatch.setattr(relay, "LOG_CHANNEL_ID", -100999)
    monkeypatch.setattr(relay, "MEDPHYSPRO_CHANNEL_USERNAME", "MedPhysProChannel")
    monkeypatch.setattr(relay, "resolve_topic_id_by_text", lambda txt: 24870 if "#дозиметрия" in txt else None)

    admin = User(id=99, is_bot=False, first_name="Mod", username="mod_u")
    msg = MagicMock(
        spec=Message,
        message_id=44,
        text="📨 Иван (@ivan_u)\nID: 123\n\nНовый материал #дозиметрия",
        caption=None,
        html_text='📨 <b><a href="tg://user?id=123">Иван</a></b> (@ivan_u)\nID: <code>123</code>\n\nНовый материал #дозиметрия',
        photo=None,
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        sticker=None,
        video_note=None,
    )
    msg.edit_reply_markup = AsyncMock()
    msg.reply = AsyncMock()
    bot = AsyncMock()

    # 1. Prompt
    cb_prompt = MagicMock(data="adm:ch:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_prompt(cb_prompt)
    confirm_kb = msg.edit_reply_markup.call_args[1]["reply_markup"]
    assert confirm_kb.inline_keyboard[0][0].callback_data == "adm_ok:ch_anon:123"
    assert confirm_kb.inline_keyboard[0][1].callback_data == "adm_ok:ch_named:123"

    # 2. Cancel restores admin keyboard
    msg.edit_reply_markup.reset_mock()
    cb_cancel = MagicMock(data="adm_no:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_cancel(cb_cancel)
    restored = msg.edit_reply_markup.call_args[1]["reply_markup"]
    assert restored.inline_keyboard[0][0].callback_data == "adm:ch:123"
    assert restored.inline_keyboard[1][0].url == "https://t.me/ivan_u"

    # 3. Publish anonymously to channel — no author, no ID, no reply_markup
    cb_anon = MagicMock(data="adm_ok:ch_anon:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_confirm(cb_anon, bot)
    assert sent_calls[-1]["chat_id"] == relay.MEDPHYSPRO_CHANNEL_ID
    assert sent_calls[-1]["override_html"] == "Новый материал #дозиметрия"
    assert "Иван" not in sent_calls[-1]["override_html"]
    assert "123" not in sent_calls[-1]["override_html"]
    assert "reply_markup" not in sent_calls[-1]

    # 4. Publish with clean author name to PRO-group — routed by clean hashtag, no ID/@username
    cb_named = MagicMock(data="adm_ok:pro_named:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_confirm(cb_named, bot)
    assert sent_calls[-1]["chat_id"] == relay.MEDPHYSPRO_GROUP_ID
    assert sent_calls[-1]["thread_id"] == 24870
    assert sent_calls[-1]["override_html"] == "Новый материал #дозиметрия\n\nАвтор: Иван"
    assert "@ivan_u" not in sent_calls[-1]["override_html"]
    assert "123" not in sent_calls[-1]["override_html"]


@pytest.mark.asyncio
async def test_admin_callbacks_quick_mute_and_ban(monkeypatch):
    from handlers import relay
    from unittest.mock import AsyncMock, MagicMock

    muted = {}
    banned = {}
    logged = []

    monkeypatch.setattr(
        relay,
        "mute_user",
        lambda uid, muted_until, reason=None: muted.update(uid=uid, until=muted_until, reason=reason),
    )
    monkeypatch.setattr(
        relay,
        "ban_user",
        lambda uid, banned_at, reason=None: banned.update(uid=uid, at=banned_at, reason=reason),
    )

    async def fake_log(*args, **kwargs):
        logged.append((args, kwargs))

    monkeypatch.setattr(relay, "log_moderation_action", fake_log)

    admin = User(id=99, is_bot=False, first_name="Mod")
    msg = MagicMock(
        spec=Message,
        text="📨 User\nID: 123\n\nspam",
        caption=None,
        html_text='📨 <b><a href="tg://user?id=123">User</a></b>\nID: <code>123</code>\n\nspam',
        photo=None,
        video=None,
        document=None,
        audio=None,
        voice=None,
        animation=None,
        sticker=None,
        video_note=None,
    )
    msg.edit_reply_markup = AsyncMock()
    msg.reply = AsyncMock()
    bot = AsyncMock()

    cb_mute = MagicMock(data="adm_ok:mute:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_confirm(cb_mute, bot)
    assert muted["uid"] == 123
    assert "Быстрый мут" in muted["reason"]

    cb_ban = MagicMock(data="adm_ok:ban:123", message=msg, from_user=admin, answer=AsyncMock())
    await relay.handle_admin_action_confirm(cb_ban, bot)
    assert banned["uid"] == 123
    assert "Быстрый бан" in banned["reason"]
    assert len(logged) == 2


@pytest.mark.asyncio
async def test_handle_edited_private_message_logs_before_and_after(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import LinkPreviewOptions
    from handlers import relay
    from unittest.mock import AsyncMock, MagicMock

    saved_texts = []
    monkeypatch.setattr(relay, "LOG_CHANNEL_ID", -100555)
    monkeypatch.setattr(relay, "is_banned", lambda uid: False)
    monkeypatch.setattr(relay, "is_muted", lambda uid: False)
    monkeypatch.setattr(relay, "get_admin_msg_id", lambda uid, mid: 500)
    monkeypatch.setattr(relay, "get_relay_text", lambda fwd_id: "Старый <текст> & данные")
    monkeypatch.setattr(relay, "save_relay_text", lambda fwd_id, txt: saved_texts.append((fwd_id, txt)))

    user = User(id=123, is_bot=False, first_name="Ivan", username="ivan_test")
    bot = AsyncMock()

    def make_msg(text="Новый <текст>"):
        return MagicMock(
            spec=Message,
            message_id=10,
            from_user=user,
            photo=None,
            video=None,
            document=None,
            audio=None,
            voice=None,
            animation=None,
            text=text,
            caption=None,
            html_text=html.escape(text),
        )

    # 1. Normal edit sends before/after card and updates stored text
    await relay.handle_edited_private_message(message=make_msg(), bot=bot)
    assert saved_texts == [(500, "Новый <текст>")]
    bot.send_message.assert_called_once()
    kwargs = bot.send_message.call_args[1]
    assert kwargs["chat_id"] == -100555
    assert kwargs["parse_mode"] == "HTML"
    assert kwargs["link_preview_options"] == LinkPreviewOptions(is_disabled=True)
    card = kwargs["text"]
    assert "✏️ <b>Пользователь отредактировал сообщение</b>" in card
    assert 'href="tg://user?id=123"' in card
    assert "(@ivan_test)" in card
    assert "<code>123</code>" in card
    assert "<b>Было:</b>\n<blockquote>Старый &lt;текст&gt; &amp; данные</blockquote>" in card
    assert "<b>Стало:</b>\n<blockquote>Новый &lt;текст&gt;</blockquote>" in card

    # 2. Missing old_text shows explicit fallback
    bot.send_message.reset_mock()
    monkeypatch.setattr(relay, "get_relay_text", lambda fwd_id: None)
    await relay.handle_edited_private_message(message=make_msg("Правка"), bot=bot)
    assert "(исходный текст не сохранён)" in bot.send_message.call_args[1]["text"]

    # 3. LOG_CHANNEL_ID == -1 skips log card
    bot.send_message.reset_mock()
    monkeypatch.setattr(relay, "LOG_CHANNEL_ID", -1)
    await relay.handle_edited_private_message(message=make_msg("Ещё правка"), bot=bot)
    bot.send_message.assert_not_called()

    # 4. message is not modified skips log card and save_relay_text
    monkeypatch.setattr(relay, "LOG_CHANNEL_ID", -100555)
    saved_texts.clear()
    bot.edit_message_text.side_effect = TelegramBadRequest(
        message="Bad Request: message is not modified",
        method=MagicMock(),
    )
    await relay.handle_edited_private_message(message=make_msg("Без изменений"), bot=bot)
    bot.send_message.assert_not_called()
    assert saved_texts == []

