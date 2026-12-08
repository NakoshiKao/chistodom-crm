"""Очередь уведомлений. Веб-часть только кладёт сообщение в таблицу outbox —
отправляет worker (так форма не ждёт Telegram, а при сбое сообщение отправится повторно)."""
import json

from app.timeutil import now_db


def enqueue(conn, target: str, text: str, button_text: str | None = None, button_url: str | None = None,
            reply_markup: dict | None = None) -> int:
    """button_text/button_url — одна кнопка; reply_markup (если есть) — несколько, он важнее."""
    cur = conn.execute(
        "INSERT INTO outbox(target, text, button_text, button_url, reply_markup, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (target, text, button_text, button_url, json.dumps(reply_markup, ensure_ascii=False) if reply_markup else None,
         now_db()),
    )
    return cur.lastrowid


def to_group(conn, message: tuple) -> int:
    return enqueue(conn, "group", *message)


def to_user(conn, user_id: int, message: tuple) -> int:
    return enqueue(conn, f"user:{user_id}", *message)
