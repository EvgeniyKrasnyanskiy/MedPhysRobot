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

## 2. Стандартный деплой и перезапуск на сервере

Автодеплой / cron не настроены — после `git push` обновления подтягиваются и перезапускаются вручную:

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

## 3. Диагностика и управление службой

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
