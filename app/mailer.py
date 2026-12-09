"""Письма клиентам: очередь email_outbox и отправка по SMTP (worker, раз в минуту).

Письмо ставится в очередь, только если почта настроена (SMTP_HOST + MAIL_FROM, или MAIL_BACKEND=log)
и владелец включил письма в Настройках. Иначе ничего не копится — чтобы после подключения ящика
клиентам не ушла пачка устаревших напоминаний.
"""
import json
import logging
import re
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from pathlib import Path

from flask import current_app

from app import settings_store as S
from app.timeutil import from_db, now_db, now_utc, to_db

log = logging.getLogger("mailer")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_ATTEMPTS = 5


def valid(address) -> bool:
    return bool(address) and len(address) <= 200 and bool(EMAIL_RE.match(address.strip()))


def configured(cfg=None) -> bool:
    cfg = cfg or current_app.config
    if cfg["MAIL_BACKEND"] == "log":
        return True
    return bool(cfg["SMTP_HOST"] and cfg["MAIL_FROM"])


def ready(conn) -> bool:
    return configured() and S.get(conn, "mail_enabled") == "1"


def enqueue(conn, *, kind: str, to: str, subject: str, body: str, lead_id=None, ref: str = "",
            attachments=(), user_id=None) -> int | None:
    """Ставит письмо в очередь. Для confirm/reminder одно и то же (заявка, время) — только один раз."""
    if not valid(to):
        return None
    now = now_db()
    cur = conn.execute(
        "INSERT OR IGNORE INTO email_outbox(lead_id, kind, ref, to_addr, subject, body, attachments, created_at, "
        "created_by, next_try_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lead_id, kind, ref, to.strip(), subject, body, json.dumps(list(attachments), ensure_ascii=False), now,
         user_id, now))
    return cur.lastrowid if cur.rowcount else None


def _message(row, cfg) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = cfg["MAIL_FROM"] or "ChistoDom <noreply@localhost>"
    msg["To"] = row["to_addr"]
    msg["Subject"] = row["subject"]
    if cfg["MAIL_REPLY_TO"]:
        msg["Reply-To"] = cfg["MAIL_REPLY_TO"]
    domain = (parseaddr(msg["From"])[1].split("@") + ["localhost"])[1]
    msg["Message-ID"] = make_msgid(domain=domain)
    msg.set_content(row["body"])
    for att in json.loads(row["attachments"] or "[]"):
        maintype, subtype = att["mime"].split("/", 1)
        if "text" in att:
            params = {}
            if subtype == "calendar":
                params = {"params": {"method": "PUBLISH"}}
            msg.add_attachment(att["text"].encode("utf-8"), maintype=maintype, subtype=subtype,
                               filename=att["name"], **params)
        else:
            path = Path(cfg["UPLOAD_DIR"]) / att["path"]
            msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=att["name"])
    return msg


def _send_smtp(msg: EmailMessage, cfg) -> None:
    context = ssl.create_default_context()
    if cfg["SMTP_SECURITY"] == "ssl":
        server = smtplib.SMTP_SSL(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=30, context=context)
    else:
        server = smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=30)
    with server:
        if cfg["SMTP_SECURITY"] == "starttls":
            server.starttls(context=context)
        if cfg["SMTP_USER"]:
            server.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
        server.send_message(msg)


def _send_log(msg: EmailMessage, cfg) -> None:
    path = Path(cfg["LOG_DIR"]) / "mail.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    names = [p.get_filename() for p in msg.iter_attachments()]
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"--- {now_db()} To: {msg['To']} | {msg['Subject']} | attachments: {names}\n"
                 f"{msg.get_body(('plain',)).get_content()}\n")


def send_pending(conn, limit: int = 20, sender=None, only_id: int | None = None) -> int:
    """Отправляет очередь. Ошибка — повтор через 5, 10, 20, 40 минут; после 5 попыток письмо помечается неудачным."""
    cfg = current_app.config
    if not configured(cfg):
        return 0
    send = sender or (_send_log if cfg["MAIL_BACKEND"] == "log" else _send_smtp)
    if only_id is not None:          # тестовое письмо из Настроек — сразу, чтобы показать ошибку
        rows = conn.execute("SELECT * FROM email_outbox WHERE id = ? AND sent_at IS NULL", (only_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM email_outbox WHERE sent_at IS NULL AND failed_at IS NULL AND next_try_at <= ? "
                            "ORDER BY id LIMIT ?", (now_db(), limit)).fetchall()
    sent = 0
    for row in rows:
        try:
            send(_message(row, cfg), cfg)
        except Exception as exc:               # сеть, пароль, адрес — пробуем позже, потом сдаёмся
            attempts = row["attempts"] + 1
            nxt = to_db(now_utc() + timedelta(minutes=5 * 2 ** (attempts - 1)))
            conn.execute("UPDATE email_outbox SET attempts = ?, last_error = ?, next_try_at = ?, failed_at = ? "
                         "WHERE id = ?", (attempts, str(exc)[:500], nxt, now_db() if attempts >= MAX_ATTEMPTS else None,
                                          row["id"]))
            log.warning("mail %s to lead %s failed (%s): %s", row["id"], row["lead_id"], attempts, exc)
            continue
        conn.execute("UPDATE email_outbox SET sent_at = ?, attempts = attempts + 1, last_error = NULL WHERE id = ?",
                     (now_db(), row["id"]))
        sent += 1
    return sent


def for_lead(conn, lead_id: int):
    return conn.execute("SELECT id, kind, ref, to_addr, created_at, sent_at, failed_at, attempts, last_error "
                        "FROM email_outbox WHERE lead_id = ? ORDER BY id DESC", (lead_id,)).fetchall()


def sender_label(cfg=None) -> str:
    cfg = cfg or current_app.config
    name, addr = parseaddr(cfg["MAIL_FROM"])
    return formataddr((name, addr)) if addr else ""


def is_recent(created_at: str, hours: int) -> bool:
    return now_utc() - from_db(created_at) < timedelta(hours=hours)
