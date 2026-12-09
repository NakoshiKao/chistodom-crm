"""Операции с заявками: создание, услуги и сумма, смена статуса, назначение выезда."""
import json
from datetime import timedelta

from app import client_mail, messages, notify, settings_store
from app.db import transaction
from app.domain import money, statuses, wish
from app.domain.schedule import conflicts as slots_conflict
from app.domain.schedule import default_duration
from app.logic import audit
from app.timeutil import from_db, local_to_utc, now_db, parse_date, parse_time, to_db

SOURCES = ("website", "phone", "whatsapp", "telegram", "referral")
METHODS = ("cash", "card", "transfer")
BLOCKING = ("scheduled", "done", "paid")          # эти выезды занимают время мастера
REJECT_PRESETS = ("too_expensive", "no_need", "unreachable", "date", "area", "competitor")


class LeadError(Exception):
    def __init__(self, code: str, **info):
        super().__init__(code)
        self.code = code
        self.info = info


# ---------- чтение ----------

# «Stammkunde»: у клиента уже есть другой оплаченный заказ
REGULAR_SQL = ("EXISTS(SELECT 1 FROM leads p WHERE p.client_id = l.client_id AND p.status = 'paid' "
               "AND p.id != l.id) AS regular")


def get_lead(conn, lead_id: int):
    return conn.execute(
        f"SELECT l.*, {REGULAR_SQL}, c.name AS client_name, c.phone AS client_phone, c.email AS client_email, "
        "c.address AS client_address, c.postal_code AS client_postal_code, c.anonymized_at, c.lang AS client_lang, "
        "u.name AS master_name, mg.name AS manager_name FROM leads l JOIN clients c ON c.id = l.client_id "
        "LEFT JOIN users u ON u.id = l.master_id LEFT JOIN users mg ON mg.id = l.manager_id "
        "WHERE l.id = ?", (lead_id,)).fetchone()


def lead_lines(conn, lead_id: int):
    return conn.execute(
        "SELECT ls.*, s.title, s.unit, s.duration_min FROM lead_services ls JOIN services s ON s.id = ls.service_id "
        "WHERE ls.lead_id = ? ORDER BY ls.id", (lead_id,)).fetchall()


def history(conn, lead_id: int):
    return conn.execute(
        "SELECT h.*, u.name AS user_name FROM status_history h LEFT JOIN users u ON u.id = h.user_id "
        "WHERE h.lead_id = ? ORDER BY h.id", (lead_id,)).fetchall()


def status_before_reject(conn, lead_id: int) -> str | None:
    row = conn.execute(
        "SELECT from_status FROM status_history WHERE lead_id = ? AND to_status = 'rejected' ORDER BY id DESC LIMIT 1",
        (lead_id,)).fetchone()
    return row["from_status"] if row else None


def suggested_duration(conn, lead_id: int) -> int:
    lines = lead_lines(conn, lead_id)
    return default_duration([(r["quantity"], r["duration_min"]) for r in lines], minimum=60)


def services_summary(conn, lead_ids) -> dict:
    """{lead_id: 'Sofa ×3, Teppich ×12'} — для карточек и таблиц одним запросом."""
    ids = list(lead_ids)
    if not ids:
        return {}
    out: dict[int, list] = {}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        rows = conn.execute(
            f"SELECT ls.lead_id, s.title, ls.quantity FROM lead_services ls JOIN services s ON s.id = ls.service_id "
            f"WHERE ls.lead_id IN ({','.join('?' * len(part))}) ORDER BY ls.id", part).fetchall()
        for r in rows:
            out.setdefault(r["lead_id"], []).append(f"{r['title']} ×{r['quantity']:g}".replace(".", ","))
    return {k: ", ".join(v) for k, v in out.items()}


# ---------- клиенты ----------

def find_or_create_client(conn, *, name, phone, email=None, address=None, postal_code=None) -> tuple[int, bool]:
    """Ищет клиента по телефону (E.164). Существующему дополняет пустые поля, имя не трогает."""
    row = conn.execute("SELECT * FROM clients WHERE phone = ?", (phone,)).fetchone()
    if row:
        conn.execute(
            "UPDATE clients SET email = COALESCE(NULLIF(email, ''), ?), address = COALESCE(NULLIF(address, ''), ?), "
            "postal_code = COALESCE(NULLIF(postal_code, ''), ?) WHERE id = ?",
            (email or None, address or None, postal_code or None, row["id"]))
        return row["id"], True
    cur = conn.execute(
        "INSERT INTO clients(name, name_search, phone, email, address, postal_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (name.strip(), name.strip().casefold(), phone, email or None, address or None, postal_code or None, now_db()))
    return cur.lastrowid, False


def _plz5(value) -> str:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    return digits[:5] if len(digits) >= 5 else ""


def possible_duplicates(conn, *, phone=None, email=None, name=None, postal_code=None) -> list[dict]:
    """Похожие клиенты для новой заявки: тот же email или то же имя с тем же индексом.
    Клиента с тем же телефоном сюда не включаем — с ним заявка связывается сама."""
    found: dict[int, dict] = {}
    skip = conn.execute("SELECT id FROM clients WHERE phone = ?", (phone,)).fetchone() if phone else None
    skip_id = skip["id"] if skip else 0
    if email and "@" in email:
        for r in conn.execute("SELECT id, name, phone, email, postal_code FROM clients "
                              "WHERE lower(email) = lower(?) AND anonymized_at IS NULL AND id != ?",
                              (email.strip(), skip_id)):
            found[r["id"]] = {**dict(r), "reason": "email"}
    plz = _plz5(postal_code)
    key = " ".join((name or "").split()).casefold()
    if key and plz:
        for r in conn.execute("SELECT id, name, phone, email, postal_code FROM clients "
                              "WHERE name_search = ? AND anonymized_at IS NULL AND id != ?", (key, skip_id)):
            if _plz5(r["postal_code"]) == plz and r["id"] not in found:
                found[r["id"]] = {**dict(r), "reason": "name_plz"}
    return list(found.values())


def fill_client_address(conn, client_id: int, address, postal_code, user_id=None, email=None) -> bool:
    """Адрес (и email) из заявки переносятся в карточку клиента, только если там пусто.
    Заполненное в карточке никогда не перезаписывается."""
    client = conn.execute("SELECT * FROM clients WHERE id = ? AND anonymized_at IS NULL", (client_id,)).fetchone()
    if client is None:
        return False
    new = {}
    if address and not client["address"]:
        new["address"] = address
        if postal_code and not client["postal_code"]:
            new["postal_code"] = postal_code
    if email and not client["email"]:
        new["email"] = email
    if not new:
        return False
    sets = ", ".join(f"{k} = ?" for k in new)
    conn.execute(f"UPDATE clients SET {sets} WHERE id = ?", (*new.values(), client_id))
    audit.record(conn, user_id=user_id, old=client, new=new, fields=("address", "postal_code", "email"),
                 client_id=client_id)
    return True


# ---------- создание и услуги ----------

def _active_services(conn) -> dict:
    return {r["id"]: r for r in conn.execute("SELECT * FROM services WHERE is_active = 1")}


def create_lead(conn, *, client_id, source, services=(), comment=None, address=None, postal_code=None,
                preferred_date=None, preferred_date_to=None, preferred_time_from=None, preferred_time_to=None,
                photos=(), user_id=None, notify_group=False, group_lang="de") -> int:
    if source not in SOURCES:
        raise LeadError("bad_source")
    now = now_db()
    manager_id = user_id if user_id and _is_staff(conn, user_id) else None
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO leads(client_id, source, status, comment, address, postal_code, preferred_date, "
            "preferred_date_to, preferred_time_from, preferred_time_to, photos, created_at, updated_at, "
            "status_changed_at, manager_id) VALUES (?, ?, 'new', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (client_id, source, comment or None, address or None, postal_code or None, preferred_date or None,
             preferred_date_to or None, preferred_time_from or None, preferred_time_to or None,
             json.dumps(list(photos)), now, now, now, manager_id))
        lead_id = cur.lastrowid
        active = _active_services(conn)
        for service_id, qty in services:
            svc = active.get(int(service_id))
            if svc and float(qty) > 0:
                conn.execute("INSERT INTO lead_services(lead_id, service_id, quantity, price_cents) VALUES (?, ?, ?, ?)",
                             (lead_id, svc["id"], float(qty), svc["price_cents"]))
        recalc_total(conn, lead_id)
        conn.execute("INSERT INTO status_history(lead_id, user_id, from_status, to_status, changed_at) "
                     "VALUES (?, ?, NULL, 'new', ?)", (lead_id, user_id, now))
        if notify_group:
            notify.to_group(conn, messages.new_lead(conn, lead_id, group_lang))
    return lead_id


def _is_staff(conn, user_id) -> bool:
    row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row) and row["role"] in statuses.STAFF


def managers(conn):
    """Кого можно сделать ответственным: активные владельцы и менеджеры."""
    return conn.execute("SELECT id, name FROM users WHERE role IN ('admin', 'manager') AND is_active = 1 "
                        "ORDER BY name").fetchall()


def recalc_total(conn, lead_id: int) -> int:
    lead = conn.execute("SELECT discount_pct FROM leads WHERE id = ?", (lead_id,)).fetchone()
    lines = [(r["quantity"], r["price_cents"]) for r in lead_lines(conn, lead_id)]
    total = money.calc_total(lines, lead["discount_pct"])["total"]
    conn.execute("UPDATE leads SET total_cents = ?, updated_at = ? WHERE id = ?", (total, now_db(), lead_id))
    return total


def set_services(conn, lead_id: int, lines, discount_pct: int, user_id: int | None = None) -> int:
    """lines: [(line_id|None, service_id, quantity)]. Цена существующей строки сохраняется,
    новая строка берёт текущую цену услуги."""
    lead = conn.execute("SELECT status, total_cents, discount_pct FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise LeadError("not_found")
    if lead["status"] == "paid":
        raise LeadError("paid_locked")
    if not 0 <= int(discount_pct) <= 100:
        raise LeadError("bad_discount")
    with transaction(conn):
        old = {r["id"]: r for r in conn.execute("SELECT * FROM lead_services WHERE lead_id = ?", (lead_id,))}
        services = {r["id"]: r for r in conn.execute("SELECT * FROM services")}
        conn.execute("DELETE FROM lead_services WHERE lead_id = ?", (lead_id,))
        for line_id, service_id, qty in lines:
            svc = services.get(int(service_id))
            qty = float(qty)
            if svc is None or qty <= 0:
                continue
            prev = old.get(int(line_id)) if line_id else None
            if prev is not None and prev["service_id"] == svc["id"]:
                price = prev["price_cents"]
            elif svc["is_active"]:
                price = svc["price_cents"]
            else:
                continue
            conn.execute("INSERT INTO lead_services(lead_id, service_id, quantity, price_cents) VALUES (?, ?, ?, ?)",
                         (lead_id, svc["id"], qty, price))
        conn.execute("UPDATE leads SET discount_pct = ? WHERE id = ?", (int(discount_pct), lead_id))
        total = recalc_total(conn, lead_id)
        audit.record(conn, user_id=user_id, old=lead, lead_id=lead_id, fields=("discount_pct", "total_cents"),
                     new={"discount_pct": int(discount_pct), "total_cents": total})
        return total


# ---------- расписание ----------

def find_conflicts(conn, master_id: int, start, duration: int, exclude_lead_id: int | None = None):
    buffer_min = settings_store.get_int(conn, "travel_buffer_min")
    lo = to_db(start - timedelta(days=1))
    hi = to_db(start + timedelta(minutes=duration) + timedelta(days=1))
    rows = conn.execute(
        f"SELECT l.id, l.scheduled_at, l.duration_min, c.name AS client_name FROM leads l "
        f"JOIN clients c ON c.id = l.client_id WHERE l.master_id = ? AND l.status IN ({','.join('?' * len(BLOCKING))}) "
        f"AND l.scheduled_at >= ? AND l.scheduled_at < ? AND l.id != ?",
        (master_id, *BLOCKING, lo, hi, exclude_lead_id or 0)).fetchall()
    return [r for r in rows
            if slots_conflict(start, duration, from_db(r["scheduled_at"]), r["duration_min"] or 0, buffer_min)]


def _parse_schedule(conn, data: dict) -> dict:
    """Из полей формы master_id/date/time/duration → значения для заявки. {} если полей нет."""
    if not any(data.get(k) for k in ("master_id", "date", "time")):
        return {}
    try:
        master_id = int(data.get("master_id") or 0)
    except ValueError:
        master_id = 0
    master = conn.execute("SELECT id FROM users WHERE id = ? AND role = 'master' AND is_active = 1",
                          (master_id,)).fetchone()
    if master is None:
        raise LeadError("bad_master")
    d, t = parse_date(data.get("date")), parse_time(data.get("time"))
    if d is None or t is None:
        raise LeadError("bad_datetime")
    try:
        duration = int(data.get("duration") or 0)
    except ValueError:
        duration = 0
    if not 15 <= duration <= 12 * 60:
        raise LeadError("bad_duration")
    return {"master_id": master_id, "scheduled_at": to_db(local_to_utc(d, t)), "duration_min": duration}


def _parse_payment(data: dict) -> dict:
    out = {}
    if data.get("amount") not in (None, ""):
        try:
            out["paid_cents"] = money.parse_eur(data["amount"])
        except ValueError as exc:
            raise LeadError("bad_amount") from exc
    if data.get("method"):
        if data["method"] not in METHODS:
            raise LeadError("bad_method")
        out["paid_method"] = data["method"]
    if data.get("master_comment") is not None and data.get("master_comment") != "":
        out["master_comment"] = data["master_comment"].strip()[:2000]
    return out


def _check_slot(conn, lead_id, updates):
    start = from_db(updates["scheduled_at"])
    clash = find_conflicts(conn, updates["master_id"], start, updates["duration_min"], exclude_lead_id=lead_id)
    if clash:
        raise LeadError("conflict", conflicts=[dict(r) for r in clash])


def _master_lang(conn, master_id) -> str:
    row = conn.execute("SELECT lang FROM users WHERE id = ?", (master_id,)).fetchone()
    return row["lang"] if row else "de"


def change_status(conn, lead_id: int, target: str, user, data: dict | None = None) -> dict:
    """Главная операция воронки. user — строка users (нужны id и role)."""
    data = data or {}
    with transaction(conn, immediate=True):
        lead = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if lead is None:
            raise LeadError("not_found")
        if user["role"] == "master" and lead["master_id"] != user["id"]:
            raise LeadError("not_found")
        try:
            steps = statuses.plan_transition(lead["status"], target, user["role"],
                                             status_before_reject(conn, lead_id))
        except statuses.TransitionError as exc:
            raise LeadError(exc.code) from exc

        updates: dict = {}
        going_back = target != "rejected" and lead["status"] != "rejected" and \
            statuses.FLOW.index(target) < statuses.FLOW.index(lead["status"])
        if target in ("scheduled", "done", "paid") and not going_back:
            if user["role"] != "master":
                updates.update(_parse_schedule(conn, data))
            updates.update(_parse_payment(data))
        merged = {**dict(lead), **updates}
        missing = statuses.missing_for(target, merged) if not going_back else []
        if missing:
            need = []
            if {"master_id", "scheduled_at", "duration_min"} & set(missing):
                need.append("schedule")
            if {"paid_cents", "paid_method"} & set(missing):
                need.append("payment")
            raise LeadError("need_data", need=need, missing=missing)
        if "scheduled_at" in updates or (target == "scheduled" and not going_back):
            _check_slot(conn, lead_id, {k: merged[k] for k in ("master_id", "scheduled_at", "duration_min")})

        reason = (data.get("reason") or "").strip()[:500]
        if target == "rejected" and not reason:
            raise LeadError("reason_required")

        now = now_db()
        passed = {to for _, to in steps}
        if "contacted" in passed and not lead["first_contact_at"]:
            updates["first_contact_at"] = now
        if "done" in passed:
            updates["completed_at"] = now
        if "paid" in passed:
            updates["paid_at"] = now
        if target == "rejected":
            updates["rejected_at"] = now
            updates["reject_reason"] = reason
        if lead["status"] == "rejected":
            updates["rejected_at"] = None
            updates["reject_reason"] = None
        if going_back and lead["status"] == "done":
            updates["completed_at"] = None
        updates["status"] = target
        updates["updated_at"] = now
        updates["status_changed_at"] = now
        if lead["manager_id"] is None and user["role"] in statuses.STAFF:
            updates["manager_id"] = user["id"]          # кто первым взял в работу — ответственный

        cols = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE leads SET {cols} WHERE id = ?", (*updates.values(), lead_id))
        audit.record(conn, user_id=user["id"], old=lead, new=updates, fields=audit.LEAD_FIELDS, lead_id=lead_id)
        comment = data.get("history_comment")
        for frm, to in steps:
            conn.execute(
                "INSERT INTO status_history(lead_id, user_id, from_status, to_status, comment, changed_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (lead_id, user["id"], frm, to, reason if to == "rejected" else comment, now))

        if "scheduled" in passed and not going_back:
            notify.to_user(conn, merged["master_id"],
                           messages.assigned(conn, lead_id, _master_lang(conn, merged["master_id"])))
        if target == "scheduled":
            client_mail.appointment(conn, lead_id, user["id"])     # клиенту — подтверждение с .ics (если почта включена)
    return {"status": target, "steps": steps}


def reschedule(conn, lead_id: int, user, data: dict) -> dict:
    """Назначить или перенести выезд. Для новой заявки это переход в «Выезд назначен»."""
    lead = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise LeadError("not_found")
    if lead["status"] in ("new", "contacted"):
        return change_status(conn, lead_id, "scheduled", user, data)
    if lead["status"] != "scheduled":
        raise LeadError("not_editable")
    with transaction(conn, immediate=True):
        updates = _parse_schedule(conn, data)
        if not updates:
            raise LeadError("bad_datetime")
        if all(lead[k] == updates[k] for k in ("master_id", "scheduled_at", "duration_min")):
            return {"status": "scheduled", "unchanged": True}     # отпустили на том же месте — мастера не дёргаем
        _check_slot(conn, lead_id, updates)
        updates["updated_at"] = now_db()
        cols = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE leads SET {cols} WHERE id = ?", (*updates.values(), lead_id))
        audit.record(conn, user_id=user["id"], old=lead, new=updates, fields=audit.LEAD_FIELDS, lead_id=lead_id)
        master_id, old_master = updates["master_id"], lead["master_id"]
        if master_id == old_master:
            notify.to_user(conn, master_id, messages.assigned(conn, lead_id, _master_lang(conn, master_id),
                                                              changed=True, before=lead))
        else:
            notify.to_user(conn, master_id, messages.assigned(conn, lead_id, _master_lang(conn, master_id)))
            if old_master:
                notify.to_user(conn, old_master, messages.unassigned(conn, lead, _master_lang(conn, old_master)))
        client_mail.appointment(conn, lead_id, user["id"])     # новое время — клиенту письмо «Termin verschoben»
    return {"status": "scheduled"}


def update_details(conn, lead_id: int, data: dict, user_id: int | None = None) -> None:
    lead = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise LeadError("not_found")
    source = data.get("source")
    if source not in SOURCES:
        raise LeadError("bad_source")
    try:
        w = wish.parse(data)           # менеджер может оставить и прошедшие даты
    except wish.WishError as exc:
        raise LeadError(exc.code) from None
    place = {"address": (data.get("address") or "").strip()[:300] or None,
             "postal_code": (data.get("postal_code") or "").strip()[:60] or None}
    if "manager_id" in data:
        raw = data.get("manager_id") or ""
        if raw and not (raw.isdigit() and _is_staff(conn, int(raw))):
            raise LeadError("bad_manager")
        place["manager_id"] = int(raw) if raw else None
    with transaction(conn):
        conn.execute(
            "UPDATE leads SET source = ?, address = ?, postal_code = ?, preferred_date = ?, preferred_date_to = ?, "
            "preferred_time_from = ?, preferred_time_to = ?, comment = ?, updated_at = ? WHERE id = ?",
            (source, place["address"], place["postal_code"],
             w["preferred_date"], w["preferred_date_to"], w["preferred_time_from"], w["preferred_time_to"],
             (data.get("comment") or "").strip()[:4000] or None, now_db(), lead_id))
        if "manager_id" in place:
            conn.execute("UPDATE leads SET manager_id = ? WHERE id = ?", (place["manager_id"], lead_id))
        fill_client_address(conn, lead["client_id"], place["address"], place["postal_code"], user_id)
        audit.record(conn, user_id=user_id, old=lead, new=place, fields=audit.LEAD_FIELDS, lead_id=lead_id)


def set_payment(conn, lead_id: int, data: dict, user_id: int | None = None) -> None:
    """Менеджер правит фактическую сумму и способ оплаты (до статуса «Оплачена»)."""
    lead = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise LeadError("not_found")
    if lead["status"] == "paid":
        raise LeadError("paid_locked")
    updates = _parse_payment(data)
    if not updates:
        return
    updates["updated_at"] = now_db()
    cols = ", ".join(f"{k} = ?" for k in updates)
    with transaction(conn):
        conn.execute(f"UPDATE leads SET {cols} WHERE id = ?", (*updates.values(), lead_id))
        audit.record(conn, user_id=user_id, old=lead, new=updates, fields=audit.LEAD_FIELDS, lead_id=lead_id)


# ---------- журнал контактов ----------

CONTACT_CHANNELS = ("phone", "whatsapp", "email", "telegram", "visit", "other")


def contacts(conn, lead_id: int):
    return conn.execute(
        "SELECT k.*, u.name AS user_name FROM lead_contacts k LEFT JOIN users u ON u.id = k.user_id "
        "WHERE k.lead_id = ? ORDER BY k.id DESC", (lead_id,)).fetchall()


def add_contact(conn, lead_id: int, user, data: dict) -> None:
    """Записать контакт с клиентом. Для новой заявки по желанию сразу ставит «Связались».
    Дата «связаться снова» становится напоминанием на доске (пустая — убирает напоминание)."""
    lead = conn.execute("SELECT status, manager_id FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise LeadError("not_found")
    channel = data.get("channel") or "phone"
    if channel not in CONTACT_CHANNELS:
        raise LeadError("bad_channel")
    note = (data.get("note") or "").strip()[:2000] or None
    next_on = None
    if data.get("next_contact_on"):
        d = parse_date(data["next_contact_on"])
        if d is None:
            raise LeadError("bad_datetime")
        next_on = d.isoformat()
    now = now_db()
    with transaction(conn, immediate=True):
        conn.execute("INSERT INTO lead_contacts(lead_id, user_id, channel, note, next_contact_on, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (lead_id, user["id"], channel, note, next_on, now))
        conn.execute("UPDATE leads SET last_contact_at = ?, next_contact_on = ?, updated_at = ? WHERE id = ?",
                     (now, next_on, now, lead_id))
        if lead["manager_id"] is None and user["role"] in statuses.STAFF:
            conn.execute("UPDATE leads SET manager_id = ? WHERE id = ?", (user["id"], lead_id))
        if lead["status"] == "new" and data.get("mark_contacted"):
            change_status(conn, lead_id, "contacted", user)


def reject_reason_label(reason: str | None, t) -> str:
    """Причина отказа: 'preset:too_expensive' переводится, свой текст показывается как есть."""
    if not reason:
        return ""
    if reason.startswith("preset:"):
        return t("reject." + reason[7:])
    return reason
