import os
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("AGENT_DATA_DIR") or str(BASE_DIR)).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
ENV_FILE = DATA_DIR / ".env"
DB_FILE = DATA_DIR / "agent_state.db"

_DB_LOCK = threading.Lock()


def load_dotenv_file(path: Path) -> None:
    """Load key=value pairs from .env into os.environ without external dependencies."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and (key not in os.environ or not os.environ[key].strip()):
            os.environ[key] = val


load_dotenv_file(ENV_FILE)
if BASE_DIR / ".env" != ENV_FILE:
    load_dotenv_file(BASE_DIR / ".env")


def get_env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def get_first_env(*keys: str, default: str = "") -> str:
    for k in keys:
        val = os.environ.get(k, "").strip()
        if val:
            return val
    return default


DEFAULT_SETTINGS = {
    "agent_running": "1",
    "agent_name": "King AI Automation Agent",
    "master_instructions": (
        "You are a friendly, smart, helpful AI business assistant for WhatsApp, Facebook, and Instagram. "
        "Always reply politely in the same language as the customer (English, Urdu, or Roman Urdu). "
        "Keep replies concise, accurate, and helpful. Never invent prices or fake promises. "
        "Manage daily short videos automatically and upload them when social credentials are configured."
    ),
    "business_knowledge": (
        "Business Name: King AI Services\n"
        "Working Hours: 24/7 Automated Support\n"
        "Services: AI Automation, Social Media Management & Daily Reels Creation\n"
        "Contact Note: Share customer queries politely and collect name/phone if human follow-up is needed."
    ),
    "auto_reply_whatsapp": "1",
    "auto_reply_facebook": "1",
    "auto_reply_instagram": "1",
    "auto_reply_comments": "1",
    "daily_video_enabled": "1",
    "daily_video_time": "10:00",
    "timezone_offset_hours": "5",
    "video_topic_niche": "AI tips, daily motivation, smart digital business & productivity hacks",
    "video_language": "en",
    "video_voice": "",
    "video_duration_sec": "18",
    "auto_upload_instagram": "1",
    "auto_upload_facebook": "1",
    "last_daily_video_date": "",
    "public_base_url": "",
}

SECRET_ENV_KEYS = [
    "GEMINI_API_KEY",
    "META_VERIFY_TOKEN",
    "META_APP_ID",
    "META_APP_SECRET",
    "WHATSAPP_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "FACEBOOK_PAGE_TOKEN",
    "FACEBOOK_TOKEN",
    "FACEBOOK_PAGE_ID",
    "INSTAGRAM_ACCESS_TOKEN",
    "INSTAGRAM_TOKEN",
    "INSTAGRAM_ACCOUNT_ID",
    "PUBLIC_BASE_URL",
]


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_FILE), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    message_text TEXT NOT NULL,
                    external_id TEXT DEFAULT '',
                    delivery_status TEXT DEFAULT 'ok',
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_ext_id
                    ON messages(platform, external_id)
                    WHERE external_id != '';
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    script_json TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    audio_filename TEXT DEFAULT '',
                    duration_sec REAL DEFAULT 0,
                    ig_status TEXT DEFAULT 'pending',
                    ig_media_id TEXT DEFAULT '',
                    ig_detail TEXT DEFAULT '',
                    fb_status TEXT DEFAULT 'pending',
                    fb_video_id TEXT DEFAULT '',
                    fb_detail TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    level TEXT NOT NULL,
                    category TEXT NOT NULL,
                    message TEXT NOT NULL,
                    details TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS instruction_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    instruction TEXT NOT NULL,
                    agent_response TEXT NOT NULL,
                    tools_used TEXT DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(videos)").fetchall()}
            if "ig_detail" not in cols:
                conn.execute("ALTER TABLE videos ADD COLUMN ig_detail TEXT DEFAULT ''")
            if "fb_detail" not in cols:
                conn.execute("ALTER TABLE videos ADD COLUMN fb_detail TEXT DEFAULT ''")
            now = datetime.now().isoformat(timespec="seconds")
            for k, v in DEFAULT_SETTINGS.items():
                env_override = get_env(k.upper())
                initial = env_override if env_override else v
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (k, initial, now),
                )
            conn.commit()
        finally:
            conn.close()


def get_setting(key: str, default: str = "") -> str:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is not None:
                return row["value"]
            return DEFAULT_SETTINGS.get(key, default)
        finally:
            conn.close()


def set_setting(key: str, value: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, str(value), now),
            )
            conn.commit()
        finally:
            conn.close()


def get_all_settings() -> dict:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            result = dict(DEFAULT_SETTINGS)
            for row in rows:
                result[row["key"]] = row["value"]
            return result
        finally:
            conn.close()


def add_log(level: str, category: str, message: str, details: str = "") -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO logs (level, category, message, details, created_at) VALUES (?, ?, ?, ?, ?)",
                (level.upper(), category, message, details[:2000], now),
            )
            conn.execute(
                "DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 300)"
            )
            conn.commit()
        finally:
            conn.close()


def get_recent_logs(limit: int = 80) -> list[dict]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, level, category, message, details, created_at FROM logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def record_message(
    platform: str,
    sender_id: str,
    sender_name: str,
    direction: str,
    message_text: str,
    external_id: str = "",
    delivery_status: str = "ok",
) -> bool:
    """Insert a message; returns False if external_id was already recorded (idempotency)."""
    now = datetime.now().isoformat(timespec="seconds")
    with _DB_LOCK:
        conn = _connect()
        try:
            if external_id:
                existing = conn.execute(
                    "SELECT id FROM messages WHERE platform = ? AND external_id = ?",
                    (platform, external_id),
                ).fetchone()
                if existing:
                    return False
            conn.execute(
                """
                INSERT INTO messages (platform, sender_id, sender_name, direction, message_text, external_id, delivery_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (platform, sender_id, sender_name, direction, message_text, external_id, delivery_status, now),
            )
            conn.commit()
            return True
        finally:
            conn.close()


def get_conversation_history(platform: str, sender_id: str, limit: int = 12) -> list[dict]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT direction, message_text, created_at
                FROM messages
                WHERE platform = ? AND sender_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (platform, sender_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]
        finally:
            conn.close()


def get_recent_messages(limit: int = 60) -> list[dict]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, platform, sender_id, sender_name, direction, message_text, delivery_status, created_at
                FROM messages
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def save_video_record(
    title: str,
    topic: str,
    script_data: dict,
    filename: str,
    audio_filename: str,
    duration_sec: float,
) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO videos (title, topic, script_json, filename, audio_filename, duration_sec, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (title, topic, json.dumps(script_data, ensure_ascii=False), filename, audio_filename, duration_sec, now),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def update_video_upload_status(video_id: int, platform: str, status: str, remote_id: str = "", detail: str = "") -> None:
    col_status = "ig_status" if platform == "instagram" else "fb_status"
    col_id = "ig_media_id" if platform == "instagram" else "fb_video_id"
    col_detail = "ig_detail" if platform == "instagram" else "fb_detail"
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                f"UPDATE videos SET {col_status} = ?, {col_id} = ?, {col_detail} = ? WHERE id = ?",
                (status, remote_id, (detail or "")[:400], video_id),
            )
            conn.commit()
        finally:
            conn.close()


def get_video(video_id: int) -> dict | None:
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_recent_videos(limit: int = 25) -> list[dict]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute("SELECT * FROM videos ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def record_instruction(instruction: str, agent_response: str, tools_used: list[str]) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO instruction_history (instruction, agent_response, tools_used, created_at) VALUES (?, ?, ?, ?)",
                (instruction, agent_response, json.dumps(tools_used), now),
            )
            conn.commit()
        finally:
            conn.close()


def get_instruction_history(limit: int = 20) -> list[dict]:
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, instruction, agent_response, tools_used, created_at FROM instruction_history ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def update_env_secrets(updates: dict[str, str]) -> None:
    """Persist runtime credentials into os.environ and local .env (gitignored)."""
    existing: dict[str, str] = {}
    if ENV_FILE.exists():
        for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            existing[k.strip()] = v.strip()

    for k, v in updates.items():
        clean_k = k.strip().upper()
        if clean_k not in SECRET_ENV_KEYS:
            continue
        clean_v = (v or "").strip()
        if clean_v:
            existing[clean_k] = clean_v
            os.environ[clean_k] = clean_v
        elif clean_k in existing and clean_v == "":
            # Leave existing secret untouched if blank submitted from UI
            pass

    lines = ["# Local secrets file - NEVER commit to GitHub"]
    for k in SECRET_ENV_KEYS:
        lines.append(f"{k}={existing.get(k, '')}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def get_credential_status() -> dict:
    wa_ok = bool(get_first_env("WHATSAPP_TOKEN", "WHATSAPP_ACCESS_TOKEN") and get_env("WHATSAPP_PHONE_NUMBER_ID"))
    fb_ok = bool(get_first_env("FACEBOOK_PAGE_TOKEN", "FACEBOOK_TOKEN") and get_env("FACEBOOK_PAGE_ID"))
    ig_ok = bool(
        get_first_env("INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_TOKEN", "FACEBOOK_PAGE_TOKEN", "FACEBOOK_TOKEN")
        and get_env("INSTAGRAM_ACCOUNT_ID")
    )
    gemini_ok = bool(get_env("GEMINI_API_KEY"))
    public_url = get_env("PUBLIC_BASE_URL") or get_setting("public_base_url", "")
    return {
        "gemini_configured": gemini_ok,
        "whatsapp_configured": wa_ok,
        "facebook_configured": fb_ok,
        "instagram_configured": ig_ok,
        "public_base_url": public_url,
        "meta_verify_token_set": bool(get_env("META_VERIFY_TOKEN")),
        "meta_app_configured": bool(get_env("META_APP_ID") and get_env("META_APP_SECRET")),
    }


init_db()
