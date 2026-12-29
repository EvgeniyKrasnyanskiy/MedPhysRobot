# План реализации: 5 ближайших задач из ROADMAP.md (v1.1.0)

## Статус: [Completed]

## Этапы
- [x] **Этап 1** (`f4c6fdc`): фикс `forwarded_news.group_msg_id` + миграция и `thanks` в `init_db()`, удаление import-time инициализации БД, фикс `+2h` в `/ban`, `<code>` в `/mute`, `html.escape()` + медали 🥇🥈🥉 + фоновое удаление в `/top10`, безопасные `visible_html_utf16_len` / `truncate_html_safe` / `split_text_safe`, читаемые даты МСК и кликабельные ID.
- [x] **Этап 2** (`58c7383`): причины модерации (`mute_reason`, `ban_reason`), `parse_mute_args`, `parse_ban_reason`, карточки `log_moderation_action` в `LOG_CHANNEL_ID`, обновление `/help`, антифлуд `ThrottlingMiddleware` (>5 сообщ. за 5 сек → авто-мут 10 мин).
- [x] **Этап 3**: инлайн-кнопки в админ-чате (`[📢 В канал]`, `[👥 В PRO]`, `[👤 Профиль]`, `[🔇 Мьют 2ч]`, `[🚫 Бан]`) с подтверждением и выбором `✅ Анонимно` / `👤 С именем` (вариант 1), удаление шапки/ID в `relay.py` и `moderation.py`, privacy-fallback при `BUTTON_USER_PRIVACY_RESTRICTED`, обновление `ROADMAP.md` и юнит-тесты.

---

## Предыдущий этап: [Completed] Кликабельные ссылки и юзернеймы в Telegram-логах

## Проблема
В канале логов бот выводил только числовой ID пользователя без `@username` и кликабельной ссылки на профиль, а вывод логов был обёрнут в `<pre>` без `html.escape()` (из-за чего символы `<`/`>` ломали отправку пачки, а ссылки не нажимались). В `/pro` и `/channel` отсутствовала проверка `LOG_CHANNEL_ID != -1` и кликабельные ссылки на опубликованные сообщения.

## Этапы
- [x] `utils/logger.py`: добавлены `format_user_log` и `format_user_html`.
- [x] `utils/telegram_logger.py`: безопасный HTML без `<pre>`, экранирование, `_linkify_user_ids` для `ID:`, `user_id=`, `by=`, нарезка чанков по строкам `chunk_html_lines`, `LinkPreviewOptions(is_disabled=True)`.
- [x] `handlers/start.py`, `handlers/relay.py`, `handlers/thanks.py`, `handlers/moderation.py`: обогащены логи пользователей, добавлены ссылки на посты в `/pro` и `/channel` и проверка `LOG_CHANNEL_ID != -1`.
- [x] `ROADMAP.md`, `tests/test_utils.py`, `tests/test_moderation.py`: обновление статусов и юнит-тесты (`pytest -v`, 53/53 passed).

---

## Предыдущий этап: [Completed] Точечные исправления релея правок, предпросмотра ссылок и roadmap

## Проблема
1. При редактировании пользователем отправленного сообщения бот перезаписывал текст/подпись строкой `(отредактировано)\n...`, полностью стирая имя, ссылку на профиль, `@username` и ID отправителя.
2. При пересылке и редактировании постов из канала в PRO-группу Telegram автоматически включал предпросмотр первой ссылки.
3. Результаты полного аудита (скрытые баги, визуальные улучшения и оптимизации под 250 МБ ОЗУ) нужно сохранить в `ROADMAP.md`.

## Этапы
- [x] `handlers/relay.py`: компактная 2-строчная шапка `format_header(user, edited=False)` с кликабельной ссылкой `tg://user?id=...`, сохранение шапки при редактировании с безопасной UTF-16 обрезкой, проверка `is_banned`/`is_muted`, поддержка `audio`/`voice`/`animation`, игнорирование `message is not modified`, маппинг `intro` для `forward_origin` и всех частей многочастных сообщений.
- [x] `utils/sender.py` и `handlers/news_monitor.py`: добавлен параметр `disable_web_page_preview` (передача `LinkPreviewOptions(is_disabled=True)` только в `send_message` и `edit_message_text`).
- [x] `ROADMAP.md`: добавлены пункты аудита, кнопка `[👤 Профиль]`, оптимизации под 250 МБ ОЗУ и визуальные улучшения.
- [x] `tests/test_relay.py` и `tests/test_sender.py`: юнит-тесты новых сценариев и проверка `pytest -v` (47/47 passed).

---

## Предыдущий этап: [Completed] Улучшение UX, алиасы команд и расширенная справка

## Проблема
Команды пересылки были слишком длинными (`/send_to_pro_group`, `/send_to_channel`), что неудобно со смартфона. Справка `/help` для администраторов была поверхностной и не описывала сценарии работы. Приветствие `/start` содержало тревожный текст о сбоях в Telegram.

## Завершённые этапы

### [Completed] Этап 1: Короткие алиасы команд (/pro, /channel)
- [x] `handlers/moderation.py`: добавлена поддержка алиасов `/pro` и `/channel`, исправлена валидация `reply_required`.
- [x] `utils/commands.py`: добавлены описания `/pro` и `/channel` в меню команд Telegram.

### [Completed] Этап 2: Подробная справка и дружелюбный /start
- [x] `handlers/help.py`: детальная справка для администраторов с описанием сценариев ответов, модерации, авто-синхронизации правок и публикации.
- [x] `handlers/start.py`: дружелюбное приветствие для пользователей с описанием возможностей и инлайн-кнопкой канала.

### [Completed] Этап 3: Тесты и верификация
- [x] `tests/test_moderation.py`: добавлены тесты на валидацию и работу команд `/pro` и `/channel`.
- [x] Запуск pytest: все 28 тестов успешно пройдены.
