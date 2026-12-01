"""Настройки, которые владелец меняет в интерфейсе (таблица settings)."""
from app.domain.workhours import WorkHours

DEFAULTS = {
    "work_days": "1,2,3,4,5,6",
    "work_start": "08:00",
    "work_end": "20:00",
    "travel_buffer_min": "30",
    "reminder_min": "15",
    "tg_group_chat_id": "",
    "tg_group_title": "",
    "tg_group_lang": "de",
    "tg_bot_username": "",
    "tg_update_offset": "0",
    "job_last_master_digest": "",
    "job_last_owner_summary": "",
}


def get(conn, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else DEFAULTS.get(key, "")


def get_int(conn, key: str) -> int:
    try:
        return int(get(conn, key))
    except ValueError:
        return int(DEFAULTS[key])


def set_(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def all_(conn) -> dict:
    data = dict(DEFAULTS)
    data.update({r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")})
    return data


def work_hours(conn) -> WorkHours:
    return WorkHours.from_settings(get(conn, "work_days"), get(conn, "work_start"), get(conn, "work_end"))
