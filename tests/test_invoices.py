"""Этап 10: счета — сквозные номера, неизменяемость, Storno, Kleinunternehmer, PDF, доступ."""
import json
import sqlite3

import pytest

from app.logic import invoices as I
from app.timeutil import today_local
from tests.conftest import make_lead
from tests.test_leads import lead_row, schedule

YEAR = today_local().year


def done_lead(app, db, manager, master1, phone="+491701000001", amount="105", time="10:00"):
    lid = make_lead(app, db, phone=phone)
    schedule(manager, app, lid, time=time, duration=60)
    master1.post(f"/my/lead/{lid}/done", data={"amount": amount, "method": "cash"})
    assert lead_row(db, lid)["status"] == "done"
    return lid


def invoices(db):
    return db.execute("SELECT * FROM invoices ORDER BY id").fetchall()


def issue(client, lid):
    return client.post(f"/leads/{lid}/invoice")


def test_issue_invoice_numbers_and_snapshot(app, db, manager, master1):
    a = done_lead(app, db, manager, master1)
    b = done_lead(app, db, manager, master1, phone="+491701000002", time="14:00")
    assert issue(manager, a).status_code == 302
    assert issue(manager, b).status_code == 302
    rows = invoices(db)
    assert [r["number"] for r in rows] == [f"{YEAR}-0001", f"{YEAR}-0002"]
    data = json.loads(rows[0]["data"])
    assert data["total_cents"] == 10500 == rows[0]["total_cents"]
    assert data["tax"] == {"mode": "vat", "rate": 19, "net_cents": 8824, "vat_cents": 1676}   # 105 € брутто
    assert data["buyer"]["name"] == "Klara Kunde" and data["buyer"]["address"] == "Am Wall 1"
    assert data["service_date"] == "2026-12-10" and data["placeholder"] is True
    assert [ln["title"] for ln in data["lines"]] == ["Sofa"] and data["lines"][0]["unit"] == "Sitzplatz"
    pdf = app.config["UPLOAD_DIR"] / rows[0]["pdf_path"]
    assert pdf.read_bytes()[:5] == b"%PDF-" and rows[0]["pdf_path"] == f"invoices/{YEAR}/{YEAR}-0001.pdf"
    page = manager.get(f"/leads/{a}").get_data(as_text=True)
    assert f"Rechnung {YEAR}-0001" in page and "Rechnung stornieren" in page and "Rechnung erstellen" not in page


def test_only_one_active_invoice_and_only_when_done(app, db, manager, master1):
    lid = make_lead(app, db)
    issue(manager, lid)
    assert invoices(db) == []
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert 'id="invoices"' not in page
    with pytest.raises(I.InvoiceError) as exc:
        I.issue(db, lid, None, app.config["UPLOAD_DIR"])
    assert exc.value.code == "not_done"
    done = done_lead(app, db, manager, master1, phone="+491701000003")
    issue(manager, done)
    resp = issue(manager, done)
    assert len(invoices(db)) == 1
    assert "schon eine gültige Rechnung" in manager.get(resp.headers["Location"]).get_data(as_text=True)


def test_invoices_cannot_be_changed_or_deleted(app, db, manager, master1):
    lid = done_lead(app, db, manager, master1)
    issue(manager, lid)
    inv = invoices(db)[0]
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.execute("UPDATE invoices SET total_cents = 1 WHERE id = ?", (inv["id"],))
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.execute("UPDATE invoices SET data = '{}' WHERE id = ?", (inv["id"],))
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.execute("DELETE FROM invoices WHERE id = ?", (inv["id"],))
    # снимок не зависит от того, что потом поменяли в заявке и настройках
    db.execute("UPDATE leads SET paid_cents = 1 WHERE id = ?", (lid,))
    db.execute("INSERT INTO settings(key, value) VALUES ('co_name', 'Neu GmbH')")
    pdf = app.config["UPLOAD_DIR"] / inv["pdf_path"]
    before = pdf.read_bytes()
    assert manager.get(f"/invoices/{inv['id']}.pdf").data == before
    assert json.loads(invoices(db)[0]["data"])["total_cents"] == 10500


def test_storno_and_reissue(app, db, manager, master1):
    lid = done_lead(app, db, manager, master1)
    issue(manager, lid)
    first = invoices(db)[0]
    r = manager.post(f"/invoices/{first['id']}/storno", data={"reason": " "})
    assert len(invoices(db)) == 1                                    # без причины нельзя
    assert "Grund für das Storno" in manager.get(r.headers["Location"]).get_data(as_text=True)
    manager.post(f"/invoices/{first['id']}/storno", data={"reason": "Falsche Menge"})
    orig, storno = invoices(db)
    assert storno["number"] == f"{YEAR}-0002" and storno["kind"] == "storno" and storno["cancels_id"] == orig["id"]
    assert orig["cancelled_by"] == storno["id"] and storno["total_cents"] == -10500
    data = json.loads(storno["data"])
    assert data["reason"] == "Falsche Menge" and data["cancels"]["number"] == f"{YEAR}-0001"
    assert data["tax"]["vat_cents"] == -1676 and data["lines"][0]["quantity"] == -3
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):        # отменить второй раз нельзя
        db.execute("UPDATE invoices SET cancelled_by = ? WHERE id = ?", (orig["id"], orig["id"]))
    with pytest.raises(I.InvoiceError):
        I.cancel(db, storno["id"], None, app.config["UPLOAD_DIR"], "x")
    with pytest.raises(I.InvoiceError):
        I.cancel(db, orig["id"], None, app.config["UPLOAD_DIR"], "x")
    # после сторно — новый исправленный счёт со следующим номером
    issue(manager, lid)
    assert invoices(db)[-1]["number"] == f"{YEAR}-0003"
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "storniert" in page and f"Storno {YEAR}-0002" in page


def test_small_business_and_adjustment(app, db, manager, master1, admin):
    db.execute("INSERT INTO settings(key, value) VALUES ('inv_small_business', '1')")
    lid = done_lead(app, db, manager, master1, amount="99,50")         # по услугам 105 €, на месте взяли 99,50
    issue(manager, lid)
    data = json.loads(invoices(db)[0]["data"])
    assert data["tax"] == {"mode": "small_business"}
    assert data["subtotal_cents"] == 10500 and data["adjustment_cents"] == -550 and data["total_cents"] == 9950


def test_paid_invoice_shows_payment(app, db, manager, master1):
    lid = done_lead(app, db, manager, master1)
    manager.post(f"/leads/{lid}/status", json={"to": "paid"}, headers={"Accept": "application/json"})
    assert lead_row(db, lid)["status"] == "paid"
    issue(manager, lid)
    data = json.loads(invoices(db)[0]["data"])
    assert data["paid"]["method"] == "Bar" and data["paid"]["date"]


def test_vat_split_rounding():
    assert I._vat_split(11900, 19) == (10000, 1900)
    assert I._vat_split(10500, 19) == (8824, 1676)
    assert I._vat_split(1, 19) == (1, 0)
    assert I._vat_split(10700, 7) == (10000, 700)


def test_access_list_and_csv(app, db, manager, master1, admin):
    lid = done_lead(app, db, manager, master1)
    db.execute("UPDATE clients SET name = '=HYPERLINK(1)' WHERE id = (SELECT client_id FROM leads WHERE id = ?)", (lid,))
    issue(manager, lid)
    inv = invoices(db)[0]
    assert master1.get(f"/invoices/{inv['id']}.pdf").status_code in (302, 403)
    assert master1.get("/invoices").status_code in (302, 403)
    resp = manager.get(f"/invoices/{inv['id']}.pdf?download=1")
    assert resp.mimetype == "application/pdf" and f"Rechnung-{YEAR}-0001.pdf" in resp.headers["Content-Disposition"]
    page = manager.get("/invoices").get_data(as_text=True)
    assert f"{YEAR}-0001" in page and "MUSTER" in page
    csv_text = manager.get(f"/invoices/export.csv?year={YEAR}").get_data(as_text=True)
    assert csv_text.startswith("﻿Nummer;Art;Datum")
    assert f"{YEAR}-0001;Rechnung;" in csv_text and "'=HYPERLINK(1)" in csv_text and ";105,00;16,76;" in csv_text
    assert "/invoices" in manager.get("/leads").get_data(as_text=True)


def test_company_settings(app, db, admin, manager):
    assert I.is_placeholder(db)
    form = {"co_name": "Sauber & Co", "co_owner": "Inh. Anna Muster", "co_street": "Weserstr. 9", "co_city": "28195 Bremen",
            "co_phone": "", "co_email": "", "co_tax_no": "60/123/45678", "co_vat_id": "", "co_bank": "Sparkasse Bremen",
            "co_iban": "DE12 2905 0101 0000 0000 00", "co_bic": "", "inv_vat_rate": "19", "inv_payment_days": "10",
            "inv_note": "Danke!"}
    assert manager.post("/settings/company", data=form).status_code in (302, 403)
    assert admin.post("/settings/company", data=form).status_code == 302
    assert not I.is_placeholder(db)
    co = I.company(db)
    assert co["co_name"] == "Sauber & Co" and co["payment_days"] == 10 and co["small_business"] is False
    admin.post("/settings/company", data={**form, "inv_payment_days": "500"})
    assert I.company(db)["payment_days"] == 10
    admin.post("/settings/company", data={**form, "co_name": " "})
    assert I.company(db)["co_name"] == "Sauber & Co"
    assert "Platzhalter" not in admin.get("/settings").get_data(as_text=True)


def test_anonymize_keeps_invoices(app, db, manager, master1, admin):
    lid = done_lead(app, db, manager, master1)
    issue(manager, lid)
    cid = lead_row(db, lid)["client_id"]
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    inv = invoices(db)[0]
    assert (app.config["UPLOAD_DIR"] / inv["pdf_path"]).is_file()      # § 147 AO: счёт хранится
    assert json.loads(inv["data"])["buyer"]["name"] == "Klara Kunde"
    I.cancel(db, inv["id"], None, app.config["UPLOAD_DIR"], "Fehler")      # сторно по снимку — можно
    assert invoices(db)[-1]["kind"] == "storno"
    with pytest.raises(I.InvoiceError) as exc:                              # новый счёт — уже нет
        I.issue(db, lid, None, app.config["UPLOAD_DIR"])
    assert exc.value.code == "anonymized"


def test_pdf_renders_unicode_and_storno():
    from app.logic.invoice_pdf import render
    base = {"number": "2026-0007", "kind": "storno", "issued_on": "2026-12-09", "service_date": None, "due_on": "2026-12-23",
            "lead_id": 1, "client_id": 1, "seller": {k: "x" for k in I.COMPANY_KEYS},
            "buyer": {"name": "Łukasz Şahin", "address": "", "postal_code": "28195"},
            "lines": [{"title": "Teppich (m²)", "quantity": -2.5, "unit": "m²", "price_cents": 900, "total_cents": -2250}],
            "subtotal_cents": -2250, "discount_pct": 0, "discount_cents": 0, "adjustment_cents": 0, "total_cents": -2250,
            "tax": {"mode": "small_business"}, "paid": None, "note": "", "placeholder": False,
            "cancels": {"number": "2026-0006", "issued_on": "2026-12-01"}, "reason": "Doppelt"}
    assert render(base)[:5] == b"%PDF-"
