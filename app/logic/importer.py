"""Импорт клиентов из Excel: распознаём колонки, нормализуем телефоны, ищем дубли."""
from datetime import date, datetime

from openpyxl import load_workbook

from app.db import transaction
from app.domain import phones
from app.timeutil import now_db

MAX_ROWS = 5000
ALIASES = {
    "name": {"name", "kunde", "kundenname", "vor- und nachname", "имя", "клиент", "фио", "full name"},
    "phone": {"telefon", "telefonnummer", "phone", "tel", "tel.", "handy", "mobil", "телефон", "номер", "номер телефона"},
    "email": {"email", "e-mail", "mail", "почта", "эл. почта"},
    "address": {"adresse", "address", "straße", "strasse", "anschrift", "адрес"},
    "postal_code": {"plz", "postleitzahl", "zip", "индекс", "bezirk", "район"},
    "notes": {"notiz", "notizen", "notes", "bemerkung", "kommentar", "комментарий", "заметки", "примечание"},
}


class ImportError_(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _phone_raw(v) -> str:
    """Excel любит превращать телефон в число и терять ведущий 0."""
    if isinstance(v, (int, float)):
        digits = str(int(v))
        if digits.startswith("49") and len(digits) >= 11:
            return "+" + digits
        return "0" + digits
    return _cell(v)


def _header_map(row) -> dict:
    found = {}
    for idx, value in enumerate(row):
        key = _cell(value).casefold().rstrip(":")
        for field, names in ALIASES.items():
            if key in names and field not in found:
                found[field] = idx
    return found


def parse(conn, stream) -> dict:
    try:
        wb = load_workbook(stream, read_only=True, data_only=True)
    except Exception as exc:   # openpyxl бросает разные исключения на битые файлы
        raise ImportError_("import_bad_file") from exc
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    header, cols = None, {}
    for _ in range(10):
        try:
            row = next(rows)
        except StopIteration:
            break
        cols = _header_map(row)
        if "name" in cols and "phone" in cols:
            header = row
            break
    if header is None:
        wb.close()
        raise ImportError_("import_no_columns")

    existing = {r["phone"] for r in conn.execute("SELECT phone FROM clients WHERE phone IS NOT NULL")}
    seen: set[str] = set()
    out = []
    for n, row in enumerate(rows, start=2):
        if len(out) >= MAX_ROWS:
            break
        if row is None or all(v in (None, "") for v in row):
            continue
        def get(f, row=row):
            return _cell(row[cols[f]]) if f in cols and cols[f] < len(row) else ""
        raw_phone = _phone_raw(row[cols["phone"]]) if cols["phone"] < len(row) else ""
        item = {"line": n, "name": get("name")[:120], "phone_raw": raw_phone, "email": get("email")[:200],
                "address": get("address")[:300], "postal_code": get("postal_code")[:60], "notes": get("notes")[:4000]}
        phone = phones.normalize(raw_phone)
        item["phone"] = phone
        if not item["name"] or not phone:
            item["state"] = "invalid"
        elif phone in existing:
            item["state"] = "exists"
        elif phone in seen:
            item["state"] = "dup"
        else:
            item["state"] = "new"
            seen.add(phone)
        out.append(item)
    wb.close()
    counts = {s: sum(1 for r in out if r["state"] == s) for s in ("new", "exists", "dup", "invalid")}
    return {"rows": out, "counts": counts}


def apply(conn, rows) -> int:
    added = 0
    with transaction(conn, immediate=True):
        for r in rows:
            if r.get("state") != "new":
                continue
            if conn.execute("SELECT 1 FROM clients WHERE phone = ?", (r["phone"],)).fetchone():
                continue
            conn.execute(
                "INSERT INTO clients(name, name_search, phone, email, address, postal_code, notes, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (r["name"], r["name"].casefold(), r["phone"], r["email"] or None, r["address"] or None,
                 r["postal_code"] or None, r["notes"] or None, now_db()))
            added += 1
    return added
