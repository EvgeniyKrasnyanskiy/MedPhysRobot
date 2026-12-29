# utils/db.py

import sqlite3
import os
from datetime import datetime, timedelta, timezone
from utils.logger import get_logger
from utils.config import DB_PATH

logger = get_logger("db")
logger.info("[DB] db.py загружен")

def init_db():
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()

        # Таблица пересылок
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS relay_map (
                forwarded_id INTEGER PRIMARY KEY,
                original_user_id INTEGER NOT NULL,
                original_message_id INTEGER NOT NULL,
                last_text TEXT DEFAULT NULL,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("PRAGMA table_info(relay_map)")
        relay_cols = {row[1] for row in cursor.fetchall()}
        if "last_text" not in relay_cols:
            cursor.execute("ALTER TABLE relay_map ADD COLUMN last_text TEXT DEFAULT NULL")

        # Таблица пользователей
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                has_sent INTEGER DEFAULT 0
            )
        """)

        # Таблица пользователей с ограничениями
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS moderation (
                user_id INTEGER PRIMARY KEY,
                banned INTEGER DEFAULT 0,
                banned_at TEXT DEFAULT NULL,
                muted_until TEXT DEFAULT NULL,
                mute_reason TEXT DEFAULT NULL,
                ban_reason TEXT DEFAULT NULL
            )
        """)
        cursor.execute("PRAGMA table_info(moderation)")
        mod_cols = {row[1] for row in cursor.fetchall()}
        if "mute_reason" not in mod_cols:
            cursor.execute("ALTER TABLE moderation ADD COLUMN mute_reason TEXT DEFAULT NULL")
        if "ban_reason" not in mod_cols:
            cursor.execute("ALTER TABLE moderation ADD COLUMN ban_reason TEXT DEFAULT NULL")

        # Таблица пересланных новостей
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS forwarded_news (
                message_id INTEGER PRIMARY KEY,
                content_hash TEXT NOT NULL,
                group_msg_id INTEGER,
                forwarded_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("PRAGMA table_info(forwarded_news)")
        news_cols = {row[1] for row in cursor.fetchall()}
        if "group_msg_id" not in news_cols:
            cursor.execute("ALTER TABLE forwarded_news ADD COLUMN group_msg_id INTEGER")

        # Таблица благодарностей
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS thanks (
                user_id INTEGER PRIMARY KEY,
                name TEXT,
                count INTEGER DEFAULT 0
            )
        """)

        # Таблица ответов админов
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reply_map (
                admin_msg_id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                user_msg_id INTEGER NOT NULL,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

def save_mapping(forwarded_id: int, user_id: int, original_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO relay_map (forwarded_id, original_user_id, original_message_id)
            VALUES (?, ?, ?)
        """, (forwarded_id, user_id, original_id))
        conn.commit()

MAX_STORED_RELAY_TEXT = 1500


def save_relay_text(forwarded_id: int, text: str | None) -> None:
    """Stores the latest plain text/caption for a relayed message to support edit diff logs."""
    stored = text
    if stored is not None and len(stored) > MAX_STORED_RELAY_TEXT:
        stored = stored[:MAX_STORED_RELAY_TEXT] + "…"
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE relay_map SET last_text = ? WHERE forwarded_id = ?",
                (stored, forwarded_id),
            )
            conn.commit()
    except sqlite3.OperationalError as e:
        logger.debug(f"[DB] save_relay_text skipped: {e}")


def get_relay_text(forwarded_id: int) -> str | None:
    """Retrieves the previously stored plain text/caption for a relayed message."""
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT last_text FROM relay_map WHERE forwarded_id = ?",
                (forwarded_id,),
            )
            result = cursor.fetchone()
            return result[0] if result else None
    except sqlite3.OperationalError as e:
        logger.debug(f"[DB] get_relay_text skipped: {e}")
        return None


def get_user_by_forwarded(forwarded_id: int) -> int | None:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT original_user_id FROM relay_map WHERE forwarded_id = ?", (forwarded_id,))
        result = cursor.fetchone()
        return result[0] if result else None

def user_exists(user_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT has_sent FROM users WHERE user_id = ?", (user_id,))
        result = cursor.fetchone()
        return result is not None

def mark_user_sent(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, has_sent)
            VALUES (?, 1)
            ON CONFLICT(user_id) DO UPDATE SET has_sent = 1
        """, (user_id,))
        conn.commit()

def mute_user(user_id: int, muted_until: str, reason: str | None = None):
    logger.debug(f"[DB] mute_user: user_id={user_id}, until={muted_until}, reason={reason!r}")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO moderation (user_id, muted_until, mute_reason)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET muted_until = ?, mute_reason = ?
        """, (user_id, muted_until, reason, muted_until, reason))
        conn.commit()

def unmute_user(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE moderation SET muted_until = NULL, mute_reason = NULL WHERE user_id = ?", (user_id,))
        conn.commit()

def ban_user(user_id: int, banned_at: str, reason: str | None = None):
    logger.debug(f"[DB] ban_user: user_id={user_id}, banned_at={banned_at}, reason={reason!r}")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO moderation (user_id, banned, banned_at, ban_reason)
            VALUES (?, 1, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET banned = 1, banned_at = ?, ban_reason = ?
        """, (user_id, banned_at, reason, banned_at, reason))
        conn.commit()

def unban_user(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE moderation SET banned = 0, banned_at = NULL, ban_reason = NULL WHERE user_id = ?", (user_id,))
        conn.commit()

def is_banned(user_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT banned FROM moderation WHERE user_id = ?", (user_id,))
        result = cursor.fetchone()
        return result and result[0] == 1

def is_muted(user_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT muted_until FROM moderation WHERE user_id = ?", (user_id,))
        result = cursor.fetchone()

    logger.debug(f"[DB] is_muted check: user_id={user_id}, muted_until={result}")

    if result and result[0]:
        try:
            until = datetime.fromisoformat(result[0])
            if datetime.now(timezone.utc) >= until:
                unmute_user(user_id)
                logger.info(f"[DB] mute expired — user_id={user_id} размьючен автоматически")
                return False
            return True
        except ValueError:
            return False
    return False

def get_admin_msg_id(user_id: int, user_msg_id: int) -> int | None:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT forwarded_id FROM relay_map
            WHERE original_user_id = ? AND original_message_id = ?
        """, (user_id, user_msg_id))
        result = cursor.fetchone()
        return result[0] if result else None

def save_reply_mapping(admin_msg_id: int, user_id: int, user_msg_id: int):
    logger.debug(f"[DB] save_reply_mapping: admin_msg_id={admin_msg_id}, user_id={user_id}, user_msg_id={user_msg_id}")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO reply_map (admin_msg_id, user_id, user_msg_id)
            VALUES (?, ?, ?)
        """, (admin_msg_id, user_id, user_msg_id))
        conn.commit()

def get_user_reply_msg(admin_msg_id: int) -> tuple[int, int] | None:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT user_id, user_msg_id FROM reply_map WHERE admin_msg_id = ?
        """, (admin_msg_id,))
        result = cursor.fetchone()
        return result if result else None

def get_user_status(user_id: int) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT banned, banned_at, muted_until, ban_reason, mute_reason FROM moderation WHERE user_id = ?
        """, (user_id,))
        result = cursor.fetchone()

    status = {
        "banned": False,
        "banned_at": None,
        "ban_reason": None,
        "muted": False,
        "muted_until": None,
        "mute_reason": None,
    }

    if result:
        status["banned"] = result[0] == 1
        status["banned_at"] = result[1]
        status["ban_reason"] = result[3]
        if result[2]:
            try:
                muted_until = datetime.fromisoformat(result[2])
                if muted_until.tzinfo is None:
                    muted_until = muted_until.replace(tzinfo=timezone.utc)
                status["muted"] = datetime.now(timezone.utc) < muted_until
                status["muted_until"] = result[2]
                status["mute_reason"] = result[4]
            except ValueError:
                status["muted"] = False

    return status

def cleanup_old_mappings(days: int = 2):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM relay_map WHERE timestamp < ?", (cutoff,))
        cursor.execute("DELETE FROM reply_map WHERE timestamp < ?", (cutoff,))
        conn.commit()

    logger.debug(f"[DB] Очистка связей: удалено всё старше {cutoff}")
