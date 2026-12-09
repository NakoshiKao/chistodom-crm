"""Rechnungen: сквозные номера по году, неизменяемый снимок, PDF-файл, Storno.

Цены в CRM — для частных клиентов, то есть уже с НДС (брутто). Поэтому в счёте:
обычный режим — «darin enthaltene USt. 19 %», Kleinunternehmer — НДС нет, пометка по § 19 UStG.
Счёт хранится 10 лет (§ 147 AO), поэтому анонимизация клиента счета не трогает.
"""
import copy
import json
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from app import settings_store as S
from app.db import transaction
from app.domain import money
from app.i18n import translate
from app.timeutil import local, now_db, today_local

ISSUABLE = ("done", "paid")
COMPANY_KEYS = ("co_name", "co_owner", "co_street", "co_city", "co_phone", "co_email", "co_tax_no", "co_vat_id",
                "co_bank", "co_iban", "co_bic")
# Если хоть одно из этих полей — заводская заглушка, на счёте крупно «MUSTER»
PLACEHOLDER_KEYS = ("co_name", "co_street", "co_tax_no", "co_iban")


class InvoiceError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def company(conn) -> dict:
    data = {k: S.get(conn, k).strip() for k in COMPANY_KEYS}
    data["small_business"] = S.get(conn, "inv_small_business") == "1"
    data["vat_rate"] = S.get_int(conn, "inv_vat_rate")
    data["payment_days"] = S.get_int(conn, "inv_payment_days")
    data["note"] = S.get(conn, "inv_note").strip()
    return data


def is_placeholder(conn) -> bool:
    return any(S.get(conn, k).strip() == S.DEFAULTS[k] for k in PLACEHOLDER_KEYS)


def for_lead(conn, lead_id: int):
    return conn.execute("SELECT i.*, u.name AS issued_by_name FROM invoices i LEFT JOIN users u ON u.id = i.issued_by "
                        "WHERE i.lead_id = ? ORDER BY i.id", (lead_id,)).fetchall()


def active_for_lead(conn, lead_id: int):
    return conn.execute("SELECT * FROM invoices WHERE lead_id = ? AND kind = 'invoice' AND cancelled_by IS NULL",
                        (lead_id,)).fetchone()


def _next_number(conn, year: int) -> tuple[int, str]:
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM invoices WHERE year = ?", (year,)).fetchone()[0]
    return seq, f"{year}-{seq:04d}"


def _vat_split(gross: int, rate: int) -> tuple[int, int]:
    """Брутто → (нетто, НДС). НДС = брутто − нетто, чтобы сумма сходилась до цента."""
    net = int((Decimal(gross) * 100 / (100 + rate)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return net, gross - net


def snapshot(conn, lead_id: int, *, number: str, issued_on) -> dict:
    """Всё, что печатается в счёте, — в одном словаре. После выставления не пересчитывается."""
    lead = conn.execute(
        "SELECT l.*, c.name AS client_name, c.address AS client_address, c.postal_code AS client_postal_code, "
        "c.anonymized_at FROM leads l JOIN clients c ON c.id = l.client_id WHERE l.id = ?", (lead_id,)).fetchone()
    if lead is None:
        raise InvoiceError("not_found")
    if lead["anonymized_at"]:
        raise InvoiceError("anonymized")
    if lead["status"] not in ISSUABLE:
        raise InvoiceError("not_done")
    rows = conn.execute(
        "SELECT ls.quantity, ls.price_cents, s.title, s.unit FROM lead_services ls JOIN services s ON s.id = ls.service_id "
        "WHERE ls.lead_id = ? ORDER BY ls.id", (lead_id,)).fetchall()
    lines = [{"title": r["title"], "quantity": r["quantity"], "unit": translate("unit." + r["unit"], "de"),
              "price_cents": r["price_cents"], "total_cents": money.line_total(r["quantity"], r["price_cents"])}
             for r in rows]
    totals = money.calc_total([(r["quantity"], r["price_cents"]) for r in rows], lead["discount_pct"] or 0)
    total = totals["total"]
    adjustment = 0
    if lead["paid_cents"] is not None and lead["paid_cents"] != total:
        adjustment = lead["paid_cents"] - total            # мастер на месте взял другую сумму
        total = lead["paid_cents"]
    if total <= 0:
        raise InvoiceError("empty")

    co = company(conn)
    if co["small_business"]:
        tax = {"mode": "small_business"}
    else:
        net, vat = _vat_split(total, co["vat_rate"])
        tax = {"mode": "vat", "rate": co["vat_rate"], "net_cents": net, "vat_cents": vat}
    service = local(lead["scheduled_at"]) or local(lead["completed_at"])
    paid = None
    if lead["status"] == "paid" and lead["paid_at"]:
        paid = {"date": local(lead["paid_at"]).date().isoformat(),
                "method": translate("method." + lead["paid_method"], "de") if lead["paid_method"] else ""}
    return {
        "number": number,
        "kind": "invoice",
        "issued_on": issued_on.isoformat(),
        "service_date": service.date().isoformat() if service else None,
        "due_on": (issued_on + timedelta(days=co["payment_days"])).isoformat(),
        "lead_id": lead_id,
        "client_id": lead["client_id"],
        "seller": {k: co[k] for k in COMPANY_KEYS},
        "buyer": {"name": lead["client_name"],
                  "address": lead["address"] or lead["client_address"] or "",
                  "postal_code": lead["postal_code"] or lead["client_postal_code"] or ""},
        "lines": lines,
        "subtotal_cents": totals["subtotal"],
        "discount_pct": lead["discount_pct"] or 0,
        "discount_cents": totals["discount"],
        "adjustment_cents": adjustment,
        "total_cents": total,
        "tax": tax,
        "paid": paid,
        "note": co["note"],
        "placeholder": is_placeholder(conn),
    }


def _save_pdf(upload_dir: Path, data: dict) -> str:
    from app.logic.invoice_pdf import render
    rel = Path("invoices") / data["number"][:4] / f"{data['number']}.pdf"
    target = Path(upload_dir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():                    # файл счёта не перезаписываем никогда
        raise InvoiceError("file_exists")
    target.write_bytes(render(data))
    return rel.as_posix()


def _insert(conn, data: dict, *, year: int, seq: int, kind: str, lead_id: int, user_id, upload_dir,
            cancels_id=None) -> int:
    rel = _save_pdf(upload_dir, data)
    try:
        cur = conn.execute(
            "INSERT INTO invoices(number, year, seq, kind, lead_id, cancels_id, issued_at, issued_by, total_cents, "
            "data, pdf_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (data["number"], year, seq, kind, lead_id, cancels_id, now_db(), user_id, data["total_cents"],
             json.dumps(data, ensure_ascii=False), rel))
    except Exception:
        (Path(upload_dir) / rel).unlink(missing_ok=True)
        raise
    return cur.lastrowid


def issue(conn, lead_id: int, user_id, upload_dir) -> int:
    """Выставить счёт по выполненной или оплаченной заявке. Один действующий счёт на заявку."""
    with transaction(conn, immediate=True):
        if active_for_lead(conn, lead_id):
            raise InvoiceError("exists")
        today = today_local()
        seq, number = _next_number(conn, today.year)
        data = snapshot(conn, lead_id, number=number, issued_on=today)
        return _insert(conn, data, year=today.year, seq=seq, kind="invoice", lead_id=lead_id, user_id=user_id,
                       upload_dir=upload_dir)


def cancel(conn, invoice_id: int, user_id, upload_dir, reason: str) -> int:
    """Storno: новый документ со своим номером и минусовыми суммами. Исходный счёт не меняется,
    только помечается, каким Storno отменён."""
    reason = " ".join((reason or "").split())[:300]
    if not reason:
        raise InvoiceError("reason_required")
    with transaction(conn, immediate=True):
        orig = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if orig is None:
            raise InvoiceError("not_found")
        if orig["kind"] != "invoice" or orig["cancelled_by"] is not None:
            raise InvoiceError("not_cancellable")
        today = today_local()
        seq, number = _next_number(conn, today.year)
        data = copy.deepcopy(json.loads(orig["data"]))
        for key in ("subtotal_cents", "discount_cents", "adjustment_cents", "total_cents"):
            data[key] = -data[key]
        for line in data["lines"]:
            line["quantity"] = -line["quantity"]
            line["total_cents"] = -line["total_cents"]
        if data["tax"]["mode"] == "vat":
            data["tax"]["net_cents"] = -data["tax"]["net_cents"]
            data["tax"]["vat_cents"] = -data["tax"]["vat_cents"]
        data.update({"number": number, "kind": "storno", "issued_on": today.isoformat(), "paid": None,
                     "cancels": {"number": orig["number"], "issued_on": json.loads(orig["data"])["issued_on"]},
                     "reason": reason, "placeholder": is_placeholder(conn)})
        storno_id = _insert(conn, data, year=today.year, seq=seq, kind="storno", lead_id=orig["lead_id"],
                            user_id=user_id, upload_dir=upload_dir, cancels_id=orig["id"])
        conn.execute("UPDATE invoices SET cancelled_by = ? WHERE id = ?", (storno_id, orig["id"]))
        return storno_id
