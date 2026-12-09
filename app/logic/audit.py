"""Журнал изменений: кто и когда менял сумму, скидку, оплату, адрес, мастера, время выезда
и данные клиента. Статусы пишутся отдельно, в status_history."""
from app.timeutil import now_db

LEAD_FIELDS = ("total_cents", "discount_pct", "paid_cents", "paid_method", "address", "postal_code",
               "master_id", "scheduled_at", "duration_min", "manager_id")
CLIENT_FIELDS = ("name", "phone", "email", "address", "postal_code")
PERSONAL = ("name", "phone", "email", "address", "postal_code")   # стираются при обезличивании

LABELS = {
    "total_cents": "field.sum", "discount_pct": "field.discount", "paid_cents": "audit.paid",
    "paid_method": "field.method", "address": "field.address", "postal_code": "field.postal_code",
    "master_id": "field.master", "scheduled_at": "field.appointment", "duration_min": "field.duration",
    "manager_id": "field.manager",
    "name": "field.name", "phone": "field.phone", "email": "field.email",
}


def _norm(value):
    return None if value is None or value == "" else str(value)


def record(conn, *, user_id, old, new: dict, fields, lead_id=None, client_id=None) -> int:
    """Пишет по строке на каждое поле из fields, которое есть в new и отличается от old.
    old — строка из базы до изменения. Возвращает число записей."""
    now = now_db()
    count = 0
    for field in fields:
        if field not in new:
            continue
        before, after = _norm(old[field]), _norm(new[field])
        if before == after:
            continue
        conn.execute(
            "INSERT INTO audit_log(lead_id, client_id, user_id, field, old_value, new_value, changed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (lead_id, client_id, user_id, field, before, after, now))
        count += 1
    return count


def for_lead(conn, lead_id: int):
    return conn.execute(
        "SELECT a.*, u.name AS user_name FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
        "WHERE a.lead_id = ? ORDER BY a.id", (lead_id,)).fetchall()


def for_client(conn, client_id: int):
    return conn.execute(
        "SELECT a.*, u.name AS user_name FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
        "WHERE a.client_id = ? ORDER BY a.id DESC", (client_id,)).fetchall()


def forget_client(conn, client_id: int) -> None:
    """Обезличивание: личные значения в журнале клиента и его заявок стираются, сам факт правки остаётся."""
    marks = ", ".join("?" * len(PERSONAL))
    conn.execute(
        f"UPDATE audit_log SET old_value = NULL, new_value = NULL WHERE field IN ({marks}) "
        f"AND (client_id = ? OR lead_id IN (SELECT id FROM leads WHERE client_id = ?))",
        (*PERSONAL, client_id, client_id))


def format_value(conn, field: str, value, t, dt, eur) -> str:
    """Значение из журнала → текст для экрана."""
    if value is None:
        return "—"
    if field.endswith("_cents"):
        return eur(int(value))
    if field == "discount_pct":
        return f"{value} %"
    if field == "paid_method":
        return t("method." + value)
    if field == "scheduled_at":
        return dt(value)
    if field in ("master_id", "manager_id"):
        row = conn.execute("SELECT name FROM users WHERE id = ?", (int(value),)).fetchone()
        return row["name"] if row else f"#{value}"
    return value


def timeline(status_rows, audit_rows) -> list[dict]:
    """Смена статусов и правки полей в одной ленте по времени."""
    items = [{**dict(r), "kind": "status"} for r in status_rows]
    items += [{**dict(r), "kind": "change"} for r in audit_rows]
    items.sort(key=lambda x: (x["changed_at"], x["kind"] == "change", x["id"]))
    return items
