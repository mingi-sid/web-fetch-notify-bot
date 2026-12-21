import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Optional

from loguru import logger

# Kept separate from the news/digest databases so the features don't interfere.
DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'youtube.db')


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def setup_database():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with _connect() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS videos (
                video_id TEXT PRIMARY KEY,
                channel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                duration INTEGER,
                status TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_attempt_at TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                sent_at TEXT
            )
        ''')
        conn.execute(
            "CREATE TABLE IF NOT EXISTS link_summaries ("
            "video_id TEXT PRIMARY KEY, messages TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    logger.info(f"YouTube database setup complete. Path: {DB_PATH}")


def has_channel(channel_id: str) -> bool:
    with _connect() as conn:
        return conn.execute("SELECT 1 FROM videos WHERE channel_id = ? LIMIT 1", (channel_id,)).fetchone() is not None


def add_video(video_id: str, channel_id: str, title: str, duration: Optional[int], status: str) -> bool:
    """Records a newly seen video. Returns False (and changes nothing) if it was already known."""
    with _connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO videos (video_id, channel_id, title, duration, status, first_seen_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (video_id, channel_id, title, duration, status, _now()),
        )
        return cur.rowcount == 1


def get_pending() -> List[Dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM videos WHERE status = 'pending' ORDER BY first_seen_at").fetchall()
    return [dict(r) for r in rows]


def record_attempt(video_id: str) -> int:
    with _connect() as conn:
        conn.execute("UPDATE videos SET attempts = attempts + 1, last_attempt_at = ? WHERE video_id = ?",
                     (_now(), video_id))
        return conn.execute("SELECT attempts FROM videos WHERE video_id = ?", (video_id,)).fetchone()[0]


def set_status(video_id: str, status: str):
    with _connect() as conn:
        if status == "sent":
            conn.execute("UPDATE videos SET status = ?, sent_at = ? WHERE video_id = ?", (status, _now(), video_id))
        else:
            conn.execute("UPDATE videos SET status = ? WHERE video_id = ?", (status, video_id))


def get_meta(key: str) -> Optional[str]:
    with _connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(key: str, value: Optional[str]):
    with _connect() as conn:
        if value is None:
            conn.execute("DELETE FROM meta WHERE key = ?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def get_link_summary(video_id: str) -> Optional[List[str]]:
    with _connect() as conn:
        row = conn.execute("SELECT messages FROM link_summaries WHERE video_id = ?", (video_id,)).fetchone()
    return json.loads(row[0]) if row else None


def save_link_summary(video_id: str, messages: List[str]) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO link_summaries (video_id, messages, created_at) VALUES (?, ?, ?)",
            (video_id, json.dumps(messages, ensure_ascii=False), _now()),
        )
