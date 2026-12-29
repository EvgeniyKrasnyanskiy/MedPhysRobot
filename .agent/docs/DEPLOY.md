# Памятка по деплою и управлению сервером MedPhysRobot

## Основные пути и имена

- **Локальный проект (ПК):** `H:\MedPhysBot`
- **Рабочая папка на сервере:** `/root/projects/MedPhysRobot`
- **Python окружение на сервере:** `/root/projects/shared_env/bin/python`
- **Systemd-служба:** `medphys_bot.service` (короткое имя — `medphys_bot`, **через подчёркивание**, без пробела)
- **Ограничение ресурсов сервера:** ~250 МБ ОЗУ

---

## 1. Локально на ПК (перед деплоем)

```powershell
cd H:\MedPhysBot
.\venv\Scripts\python -m pytest -v
git push origin main
```

---

## 2. Автодеплой через cron

Скрипт [deploy_medphys_bot.sh](../../scripts/deploy_medphys_bot.sh) проверяет `origin/main`, и **только при появлении новых коммитов** выполняет `git pull --ff-only origin main`, при необходимости обновляет зависимости из `requirements.txt` и перезапускает `medphys_bot`. В простое занимает 0 МБ ОЗУ и защищён блокировкой `flock` от наложения запусков.

Однократная настройка на сервере (после `git pull origin main`):

```bash
# Проверить текущие cron-задачи на сервере
crontab -l

# Сделать скрипт исполняемым и добавить запуск каждые 2 минуты
chmod +x /root/projects/MedPhysRobot/scripts/deploy_medphys_bot.sh
(crontab -l 2>/dev/null; echo "*/2 * * * * /root/projects/MedPhysRobot/scripts/deploy_medphys_bot.sh >> /var/log/medphys_deploy.log 2>&1") | crontab -
```

Расписание хранится в переменной `cron_schedule` внутри [deploy_medphys_bot.sh](../../scripts/deploy_medphys_bot.sh) — при изменении через GitHub скрипт сам синхронизирует свою строку в `crontab` на следующем запуске после `git pull`, не затрагивая остальные задачи.

После активации вручную делать `git pull` на сервере не нужно — достаточно прогнать `pytest` локально и выполнить `git push origin main` (изменения применятся в течение 2 минут).

Проверка логов автодеплоя и ручной запуск скрипта:

```bash
tail -n 30 /var/log/medphys_deploy.log
/root/projects/MedPhysRobot/scripts/deploy_medphys_bot.sh
```

---

## 3. Ручной деплой и перезапуск (если нужно сразу)

```bash
cd /root/projects/MedPhysRobot
git pull origin main
systemctl restart medphys_bot
systemctl status medphys_bot --no-pager
```

Если менялся `requirements.txt` (опционально):

```bash
/root/projects/shared_env/bin/pip install --no-cache-dir -r /root/projects/MedPhysRobot/requirements.txt
systemctl restart medphys_bot
```

---

## 4. Диагностика и управление службой

```bash
# Последние 30 строк логов
journalctl -u medphys_bot -n 30 --no-pager

# Логи в реальном времени (выход: Ctrl+C)
journalctl -u medphys_bot -f

# Логи с последнего запуска
journalctl -u medphys_bot --since "5 min ago" --no-pager

# Остановка / запуск / статус
systemctl stop medphys_bot
systemctl start medphys_bot
systemctl status medphys_bot --no-pager

# Проверка процесса и свободной памяти (~250 МБ ОЗУ)
ps aux | grep -i medphys
free -m
```
