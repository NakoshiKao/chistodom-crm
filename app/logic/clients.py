"""Клиенты: сохранение и обезличивание по запросу (DSGVO, право на удаление)."""
import json

from app.db import transaction
from app.domain import phones
from app.logic import audit
from app.logic.photos import delete_photos
from app.timeutil import now_db


class ClientError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def clean_fields(data: dict) -> dict:
    name = (data.get("name") or "").strip()[:120]
    if not name:
        raise ClientError("name_required")
    phone = phones.normalize(data.get("phone"))
    if not phone:
        raise ClientError("bad_phone")
    email = (data.get("email") or "").strip()[:200] or None
    if email and ("@" not in email or " " in email):
        raise ClientError("bad_email")
    out = {
        "name": name,
        "name_search": name.casefold(),
        "phone": phone,
        "email": email,
        "address": (data.get("address") or "").strip()[:300] or None,
        "postal_code": (data.get("postal_code") or "").strip()[:60] or None,
        "notes": (data.get("notes") or "").strip()[:4000] or None,
    }
    if data.get("lang") in ("de", "ru"):        # язык писем клиенту
        out["lang"] = data["lang"]
    return out


def save_client(conn, data: dict, client_id: int | None = None, user_id: int | None = None) -> int:
    fields = clean_fields(data)
    other = conn.execute("SELECT id FROM clients WHERE phone = ? AND id != ?",
                         (fields["phone"], client_id or 0)).fetchone()
    if other:
        raise ClientError("phone_taken")
    if client_id:
        cols = ", ".join(f"{k} = ?" for k in fields)
        with transaction(conn):
            old = conn.execute("SELECT * FROM clients WHERE id = ? AND anonymized_at IS NULL", (client_id,)).fetchone()
            if old is None:
                raise ClientError("not_found")
            conn.execute(f"UPDATE clients SET {cols} WHERE id = ?", (*fields.values(), client_id))
            audit.record(conn, user_id=user_id, old=old, new=fields, fields=audit.CLIENT_FIELDS, client_id=client_id)
        return client_id
    cur = conn.execute(
        f"INSERT INTO clients({', '.join(fields)}, created_at) VALUES ({', '.join('?' * len(fields))}, ?)",
        (*fields.values(), now_db()))
    return cur.lastrowid


def due_for_repeat(conn, cutoff_utc: str, limit: int = 200):
    """«Пора напомнить»: клиенты, чей последний оплаченный заказ был раньше cutoff,
    и после него новых заявок не было. Свежие по сроку — сверху."""
    return conn.execute(
        "SELECT c.id, c.name, c.phone, c.postal_code, l.id AS lead_id, l.paid_at, l.paid_cents, l.address, "
        "l.postal_code AS lead_postal_code "
        "FROM clients c JOIN leads l ON l.client_id = c.id "
        "WHERE c.anonymized_at IS NULL AND l.status = 'paid' AND l.paid_at < ? "
        "AND l.id = (SELECT l2.id FROM leads l2 WHERE l2.client_id = c.id AND l2.status = 'paid' "
        "            ORDER BY l2.paid_at DESC, l2.id DESC LIMIT 1) "
        "AND NOT EXISTS (SELECT 1 FROM leads l3 WHERE l3.client_id = c.id AND l3.created_at > l.paid_at) "
        "ORDER BY l.paid_at DESC LIMIT ?", (cutoff_utc, limit)).fetchall()


def anonymize(conn, client_id: int, upload_dir) -> None:
    """Стираем всё, что указывает на человека. Суммы и статусы заявок остаются для отчётов."""
    with transaction(conn, immediate=True):
        client = conn.execute("SELECT id FROM clients WHERE id = ?", (client_id,)).fetchone()
        if client is None:
            raise ClientError("not_found")
        photos = []
        for row in conn.execute("SELECT photos FROM leads WHERE client_id = ?", (client_id,)):
            photos.extend(json.loads(row["photos"] or "[]"))
        # фото «до/после» — тоже личные данные (квартира клиента): стираются вместе с файлами
        photos.extend(r["path"] for r in conn.execute(
            "SELECT path FROM lead_photos WHERE lead_id IN (SELECT id FROM leads WHERE client_id = ?)", (client_id,)))
        conn.execute("DELETE FROM lead_photos WHERE lead_id IN (SELECT id FROM leads WHERE client_id = ?)",
                     (client_id,))
        name = f"— #{client_id}"
        conn.execute(
            "UPDATE clients SET name = ?, name_search = '', phone = NULL, email = NULL, address = NULL, "
            "postal_code = NULL, notes = NULL, anonymized_at = ? WHERE id = ?", (name, now_db(), client_id))
        conn.execute(
            "UPDATE leads SET address = NULL, postal_code = NULL, comment = NULL, master_comment = NULL, "
            "photos = '[]', updated_at = ? WHERE client_id = ?", (now_db(), client_id))
        conn.execute(
            "UPDATE status_history SET comment = NULL WHERE lead_id IN (SELECT id FROM leads WHERE client_id = ?) "
            "AND to_status != 'rejected'", (client_id,))
        audit.forget_client(conn, client_id)
        conn.execute("UPDATE lead_contacts SET note = NULL WHERE lead_id IN (SELECT id FROM leads WHERE client_id = ?)",
                     (client_id,))
        # письма: адрес и текст стираем, неотправленные больше не уйдут
        conn.execute(
            "UPDATE email_outbox SET to_addr = '', subject = '', body = '', attachments = '[]', "
            "failed_at = CASE WHEN sent_at IS NULL AND failed_at IS NULL THEN ? ELSE failed_at END "
            "WHERE lead_id IN (SELECT id FROM leads WHERE client_id = ?)", (now_db(), client_id))
    # Отправленные сообщения Telegram worker сам стирает из outbox через 7 дней.
    delete_photos(upload_dir, photos)
