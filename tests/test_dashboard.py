"""Дашборд должен показывать те же цифры, что и ручной подсчёт на тестовых данных."""
from datetime import date

from app.logic import dashboard as D
from app.settings_store import work_hours


def add(db, n, created, status, source="phone", paid_at=None, paid=None, master=None, reason=None, contact=None):
    db.execute(
        "INSERT INTO clients(name, name_search, phone, created_at) VALUES (?, ?, ?, ?)",
        (f"K{n}", f"k{n}", f"+4917600000{n:02d}", created))
    cid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.execute(
        "INSERT INTO leads(client_id, source, status, master_id, paid_cents, paid_at, reject_reason, created_at, "
        "updated_at, first_contact_at, rejected_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, source, status, master, paid, paid_at, reason, created, created, contact,
         created if status == "rejected" else None))


def test_numbers_match_manual_count(app, db):
    m1, m2 = app.ids["master1"], app.ids["master2"]
    # Ноябрь 2026 (UTC-время; 1 ноября 00:00 Берлин = 31.10 23:00 UTC)
    add(db, 1, "2026-11-02 09:00:00", "paid", "website", "2026-11-05 10:00:00", 20000, m1, contact="2026-11-02 09:10:00")
    add(db, 2, "2026-11-03 09:00:00", "paid", "website", "2026-11-06 10:00:00", 10000, m2, contact="2026-11-03 09:40:00")
    add(db, 3, "2026-11-04 09:00:00", "rejected", "phone", reason="preset:too_expensive", contact="2026-11-04 09:05:00")
    add(db, 4, "2026-11-05 09:00:00", "rejected", "whatsapp", reason="preset:too_expensive")
    add(db, 5, "2026-11-06 09:00:00", "scheduled", "phone", master=m1, contact="2026-11-06 09:01:00")
    add(db, 6, "2026-11-30 22:30:00", "new", "referral")           # 30.11 23:30 Берлин — ещё ноябрь
    # Октябрьская заявка, оплаченная в ноябре: в выручку ноября входит, в конверсию ноября — нет
    add(db, 7, "2026-10-20 09:00:00", "paid", "phone", "2026-11-10 10:00:00", 5000, m1)
    # Декабрьская (1.12 00:30 Берлин) — вне периода
    add(db, 8, "2026-11-30 23:30:00", "new", "website")

    d = D.compute(db, date(2026, 11, 1), date(2026, 11, 30), work_hours(db), 15)
    assert d["created"] == 6
    assert d["cohort_paid"] == 2
    assert abs(d["conversion"] - 2 / 6) < 1e-9
    assert d["revenue"] == 35000 and d["paid_count"] == 3
    assert d["avg_check"] == 11667
    assert d["waiting"] == 1 and d["rejected"] == 2
    assert d["rejects"] == [("preset:too_expensive", 2)]
    src = {s["source"]: s for s in d["by_source"]}
    assert src["website"]["leads"] == 2 and src["website"]["paid"] == 2 and src["website"]["conversion"] == 1
    assert src["phone"]["leads"] == 2 and src["phone"]["paid"] == 0
    masters = {m["name"]: m for m in d["by_master"]}
    assert masters["Mira Meister"] == {"name": "Mira Meister", "jobs": 2, "revenue": 25000}
    assert masters["Paul Profi"]["revenue"] == 10000
    # Ответ: 10, 40, 5, 1 минута (всё в рабочее время, 10:00 Берлин) → 3 из 4 за ≤ 15 мин
    assert d["response_count"] == 4 and d["response_in_time"] == 3
    daily = dict(d["daily"])
    assert daily[date(2026, 11, 5)] == 20000 and daily[date(2026, 11, 10)] == 5000
    assert sum(daily.values()) == d["revenue"]


def test_dashboard_page_and_csv(app, db, admin):
    add(db, 1, "2026-11-02 09:00:00", "paid", "website", "2026-11-05 10:00:00", 20000, app.ids["master1"])
    add(db, 2, "2026-11-03 09:00:00", "rejected", "phone", reason="=HYPERLINK(\"x\")")
    page = admin.get("/dashboard?from=2026-11-01&to=2026-11-30").get_data(as_text=True)
    assert "200,00" in page and "50" in page
    r = admin.get("/dashboard/export.csv?from=2026-11-01&to=2026-11-30")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    body = r.get_data(as_text=True)
    assert body.startswith("﻿")
    lines = body.strip("﻿").strip().split("\r\n")
    assert len(lines) == 3 and lines[0].startswith("Nr.;")
    assert "200,00" in lines[1] and "Bar" not in lines[1]
    assert "'=HYPERLINK" in lines[2]          # защита от формул Excel
