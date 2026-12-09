"""Фоновые задачи worker'а. Каждая функция получает своё соединение с базой.
Вызываются внутри app.app_context() (нужны настройки и переводы)."""
import json
import logging
from datetime import timedelta
from pathlib import Path

from app import messages, notify
from app import settings_store as S
from app.db import transaction
from app.i18n import translate
from app.telegram import TelegramError, call, edit_message, send_message
from app.timeutil import from_db, now_db, now_utc, to_db, today_local

log = logging.getLogger("worker")
MAX_ATTEMPTS = 8
CODE_TTL = timedelta(hours=1)


# ---------- отправка очереди ----------

def _resolve_chat(conn, target: str):
    if target == "group":
        return S.get(conn, "tg_group_chat_id") or None
    kind, _, value = target.partition(":")
    if kind == "user":
        row = conn.execute("SELECT telegram_chat_id FROM users WHERE id = ? AND is_active = 1", (value,)).fetchone()
        return row["telegram_chat_id"] if row and row["telegram_chat_id"] else None
    if kind == "chat":
        return value or None
    return None


def flush_outbox(conn, token: str, log_dir: Path, limit: int = 30) -> int:
    rows = conn.execute(
        "SELECT * FROM outbox WHERE sent_at IS NULL AND attempts < ? ORDER BY id LIMIT ?", (MAX_ATTEMPTS, limit)
    ).fetchall()
    sent = 0
    for r in rows:
        chat = _resolve_chat(conn, r["target"])
        if not token:
            # Бота ещё нет: пишем сообщение в лог, чтобы было видно, что ушло бы в Telegram
            log_dir.mkdir(parents=True, exist_ok=True)
            with open(log_dir / "telegram.log", "a", encoding="utf-8") as fh:
                fh.write(f"--- {now_db()} UTC -> {r['target']} (chat {chat or '-'})\n{r['text']}\n"
                         f"[{r['button_text'] or ''}] {r['button_url'] or ''}\n"
                         + (f"{r['reply_markup']}\n" if r["reply_markup"] else "") + "\n")
            conn.execute("UPDATE outbox SET sent_at = ?, last_error = 'logged: no bot token' WHERE id = ?",
                         (now_db(), r["id"]))
            sent += 1
            continue
        if not chat:
            conn.execute("UPDATE outbox SET sent_at = ?, last_error = 'no chat linked' WHERE id = ?",
                         (now_db(), r["id"]))
            continue
        try:
            send_message(token, chat, r["text"], r["button_text"], r["button_url"],
                         json.loads(r["reply_markup"]) if r["reply_markup"] else None)
            conn.execute("UPDATE outbox SET sent_at = ?, attempts = attempts + 1, last_error = NULL WHERE id = ?",
                         (now_db(), r["id"]))
            sent += 1
        except TelegramError as exc:
            log.warning("telegram send failed for outbox %s: %s", r["id"], exc)
            conn.execute("UPDATE outbox SET attempts = attempts + 1, last_error = ? WHERE id = ?",
                         (str(exc)[:300], r["id"]))
    # Отправленные сообщения содержат данные клиентов — долго их не храним
    conn.execute("DELETE FROM outbox WHERE sent_at IS NOT NULL AND sent_at < ?", (to_db(now_utc() - timedelta(days=7)),))
    conn.execute("DELETE FROM form_hits WHERE created_at < ?", (to_db(now_utc() - timedelta(days=1)),))
    conn.execute("DELETE FROM login_failures WHERE created_at < ?", (to_db(now_utc() - timedelta(days=1)),))
    return sent


# ---------- напоминание «15 минут без ответа» ----------

def check_reminders(conn, now=None) -> int:
    now = now or now_utc()
    wh = S.work_hours(conn)
    minutes = S.get_int(conn, "reminder_min")
    lang = S.get(conn, "tg_group_lang")
    count = 0
    rows = conn.execute("SELECT id, created_at FROM leads WHERE status = 'new' AND reminder_sent_at IS NULL").fetchall()
    for r in rows:
        if now >= wh.add_minutes(from_db(r["created_at"]), minutes):
            with transaction(conn):
                notify.to_group(conn, messages.reminder(conn, r["id"], minutes, lang))
                conn.execute("UPDATE leads SET reminder_sent_at = ? WHERE id = ?", (to_db(now), r["id"]))
            count += 1
    return count


# ---------- ежедневные сводки ----------

def master_digest(conn, today=None) -> int:
    """18:00 — каждому мастеру его выезды на завтра."""
    today = today or today_local()
    if S.get(conn, "job_last_master_digest") == today.isoformat():
        return 0
    tomorrow = today + timedelta(days=1)
    masters = conn.execute(
        "SELECT id, lang FROM users WHERE role = 'master' AND is_active = 1 AND telegram_chat_id IS NOT NULL").fetchall()
    with transaction(conn):
        for m in masters:
            notify.to_user(conn, m["id"], messages.master_digest(conn, m["id"], tomorrow, m["lang"]))
        S.set_(conn, "job_last_master_digest", today.isoformat())
    return len(masters)


def owner_summary(conn, today=None) -> int:
    """9:00 — владельцу сводка за вчера."""
    today = today or today_local()
    if S.get(conn, "job_last_owner_summary") == today.isoformat():
        return 0
    yesterday = today - timedelta(days=1)
    admins = conn.execute(
        "SELECT id, lang FROM users WHERE role = 'admin' AND is_active = 1 AND telegram_chat_id IS NOT NULL").fetchall()
    with transaction(conn):
        for a in admins:
            notify.to_user(conn, a["id"], messages.owner_summary(conn, yesterday, a["lang"]))
        S.set_(conn, "job_last_owner_summary", today.isoformat())
    return len(admins)


# ---------- письма клиентам ----------

def flush_email(conn) -> int:
    """Раз в минуту: отправить очередь писем (если почта настроена)."""
    from app import mailer
    return mailer.send_pending(conn)


def client_reminders(conn, today=None) -> int:
    """18:00 — клиентам с выездом завтра напоминание по email (один раз на это время выезда)."""
    from app import client_mail, mailer
    from app.timeutil import range_utc
    today = today or today_local()
    if S.get(conn, "job_last_client_reminders") == today.isoformat() or not mailer.ready(conn):
        return 0
    tomorrow = today + timedelta(days=1)
    start, end = range_utc(tomorrow, tomorrow)
    rows = conn.execute("SELECT id FROM leads WHERE status = 'scheduled' AND scheduled_at >= ? AND scheduled_at < ?",
                        (start, end)).fetchall()
    count = 0
    with transaction(conn):
        for r in rows:
            if client_mail.reminder(conn, r["id"]):
                count += 1
        S.set_(conn, "job_last_client_reminders", today.isoformat())
    return count


# ---------- входящие сообщения боту: привязка мастеров и группы ----------

def _use_code(conn, code: str, purpose: str):
    row = conn.execute("SELECT * FROM tg_link_codes WHERE code = ? AND purpose = ? AND used_at IS NULL",
                       (code, purpose)).fetchone()
    if row is None or now_utc() - from_db(row["created_at"]) > CODE_TTL:
        return None
    conn.execute("UPDATE tg_link_codes SET used_at = ? WHERE code = ?", (now_db(), code))
    return row


def _active_user_by_chat(conn, chat_id):
    return conn.execute("SELECT id, role, lang FROM users WHERE telegram_chat_id = ? AND is_active = 1",
                        (str(chat_id),)).fetchone()


def _reply(conn, token, chat_id, text, markup=None) -> None:
    """Ответ на команду: сразу, если есть токен (не ждём очередь 5 с); при сбое или без токена — через outbox."""
    if token:
        try:
            send_message(token, chat_id, text, reply_markup=markup)
            return
        except TelegramError as exc:
            log.warning("direct reply failed, queued: %s", exc)
    notify.enqueue(conn, f"chat:{chat_id}", text, reply_markup=markup)


def handle_update(conn, update: dict, token: str | None = None) -> str | None:
    """Возвращает, что сделано: 'user', 'group', 'my', 'my_edit', 'bad_code' или None."""
    if update.get("callback_query"):
        return handle_callback(conn, update["callback_query"], token)
    msg = update.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat = msg.get("chat") or {}
    if not text.startswith("/"):
        return None
    command, _, arg = text.partition(" ")
    command = command.split("@")[0].lower()
    arg = arg.strip()
    lang = "ru" if ((msg.get("from") or {}).get("language_code") or "").startswith("ru") else "de"
    with transaction(conn):
        if command == "/my" and chat.get("type") == "private":
            user = _active_user_by_chat(conn, chat["id"])
            if user is None:
                _reply(conn, token, chat["id"], translate("tg.hello", lang))
                return None
            if user["role"] != "master":
                _reply(conn, token, chat["id"], translate("tg.my_not_master", user["lang"]))
                return None
            period = arg.lower() if arg.lower() in messages.PERIODS else "today"
            _reply(conn, token, chat["id"], *messages.master_jobs(conn, user["id"], period, today_local(), user["lang"]))
            return "my"
        if command == "/start" and chat.get("type") == "private":
            if not arg:
                notify.enqueue(conn, f"chat:{chat['id']}", translate("tg.hello", lang))
                return None
            row = _use_code(conn, arg, "user")
            if row is None:
                notify.enqueue(conn, f"chat:{chat['id']}", translate("tg.bad_code", lang))
                return "bad_code"
            conn.execute("UPDATE users SET telegram_chat_id = NULL WHERE telegram_chat_id = ?", (str(chat["id"]),))
            conn.execute("UPDATE users SET telegram_chat_id = ? WHERE id = ?", (str(chat["id"]), row["user_id"]))
            user = conn.execute("SELECT name, lang FROM users WHERE id = ?", (row["user_id"],)).fetchone()
            notify.enqueue(conn, f"chat:{chat['id']}", translate("tg.linked_user", user["lang"], name=user["name"]))
            return "user"
        if command == "/link" and chat.get("type") in ("group", "supergroup"):
            row = _use_code(conn, arg, "group")
            if row is None:
                notify.enqueue(conn, f"chat:{chat['id']}", translate("tg.bad_code", lang))
                return "bad_code"
            S.set_(conn, "tg_group_chat_id", str(chat["id"]))
            S.set_(conn, "tg_group_title", (chat.get("title") or "")[:120])
            group_lang = S.get(conn, "tg_group_lang")
            notify.enqueue(conn, f"chat:{chat['id']}", translate("tg.linked_group", group_lang))
            return "group"
    return None


def handle_callback(conn, cq: dict, token: str | None) -> str | None:
    """Кнопки «Сегодня / Завтра / Неделя» под ответом на /my: перерисовываем то же сообщение."""
    data = cq.get("data") or ""
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    result = None
    try:
        if not token or not data.startswith("my:") or chat_id is None:
            return None
        user = _active_user_by_chat(conn, chat_id)
        if user is None or user["role"] != "master":
            return None
        text, markup = messages.master_jobs(conn, user["id"], data[3:], today_local(), user["lang"])
        edit_message(token, chat_id, msg["message_id"], text, markup)
        result = "my_edit"
    finally:
        if token and cq.get("id"):
            try:      # без ответа у кнопки в Telegram крутятся «часики»
                call(token, "answerCallbackQuery", {"callback_query_id": cq["id"]})
            except TelegramError as exc:
                log.warning("answerCallbackQuery: %s", exc)
    return result


def handle_migration(conn, update: dict) -> None:
    """Группа стала супергруппой — у неё новый chat_id."""
    msg = update.get("message") or {}
    new_id = msg.get("migrate_to_chat_id")
    if new_id and str((msg.get("chat") or {}).get("id")) == S.get(conn, "tg_group_chat_id"):
        S.set_(conn, "tg_group_chat_id", str(new_id))


def poll_updates(conn, token: str, timeout: int = 25) -> int:
    offset = S.get_int(conn, "tg_update_offset")
    updates = call(token, "getUpdates", {"offset": offset, "timeout": timeout,
                                         "allowed_updates": ["message", "callback_query"]}, timeout=timeout + 10)
    for upd in updates:
        try:
            handle_migration(conn, upd)
            handle_update(conn, upd, token)
        except Exception:      # одно плохое сообщение не должно останавливать бота
            log.exception("update %s failed", upd.get("update_id"))
        S.set_(conn, "tg_update_offset", int(upd["update_id"]) + 1)
    return len(updates)


def set_bot_commands(conn, token: str) -> bool:
    """Меню команд в личном чате с ботом (кнопка «Меню» в Telegram). Описание — на языке приложения Telegram."""
    try:
        for code in (None, "de", "ru"):
            payload = {"commands": [{"command": "my", "description": translate("tg.cmd_my", code or "de")}],
                       "scope": {"type": "all_private_chats"}}
            if code:
                payload["language_code"] = code
            call(token, "setMyCommands", payload)
        call(token, "setChatMenuButton", {"menu_button": {"type": "commands"}})
    except TelegramError as exc:
        log.error("setMyCommands failed: %s", exc)
        return False
    return True


def remember_bot_username(conn, token: str) -> str | None:
    try:
        me = call(token, "getMe")
    except TelegramError as exc:
        log.error("getMe failed: %s", exc)
        return None
    S.set_(conn, "tg_bot_username", me.get("username", ""))
    return me.get("username")


