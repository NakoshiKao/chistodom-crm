"""Журнал изменений: кто и когда менял сумму, скидку, оплату, адрес, мастера, время, данные клиента."""

from tests.conftest import make_lead
from tests.test_leads import schedule


def changes(db, lead_id=None, client_id=None):
    if lead_id:
        rows = db.execute("SELECT * FROM audit_log WHERE lead_id = ? ORDER BY id", (lead_id,))
    else:
        rows = db.execute("SELECT * FROM audit_log WHERE client_id = ? ORDER BY id", (client_id,))
    return [(r["field"], r["old_value"], r["new_value"], r["user_id"]) for r in rows]


def test_services_and_discount_logged_with_user(app, db, manager):
    lid = make_lead(app, db, services=[(app.svc["sofa"], 3)])            # 105,00 €
    manager.post(f"/leads/{lid}/services", data={
        "line_id": [""], "service_id": [str(app.svc["sofa"])], "quantity": ["3"], "discount_pct": "10"})
    me = app.ids["manager"]
    assert changes(db, lid) == [("discount_pct", "0", "10", me), ("total_cents", "10500", "9450", me)]


def test_same_values_write_nothing(app, db, manager):
    lid = make_lead(app, db, services=[(app.svc["sofa"], 3)])
    manager.post(f"/leads/{lid}/services", data={
        "line_id": [""], "service_id": [str(app.svc["sofa"])], "quantity": ["3"], "discount_pct": "0"})
    manager.post(f"/leads/{lid}/details", data={"source": "phone", "address": "Am Wall 1", "postal_code": "28195"})
    assert changes(db, lid) == []


def test_address_change_logged(app, db, manager):
    lid = make_lead(app, db)
    manager.post(f"/leads/{lid}/details", data={"source": "phone", "address": "Ostertorsteinweg 5",
                                                "postal_code": "28203"})
    me = app.ids["manager"]
    assert changes(db, lid) == [("address", "Am Wall 1", "Ostertorsteinweg 5", me),
                                ("postal_code", "28195", "28203", me)]


def test_master_and_time_logged_on_schedule_and_reschedule(app, db, manager):
    lid = make_lead(app, db)
    assert schedule(manager, app, lid, time="10:00", duration=120).json["ok"]
    first = [c[0] for c in changes(db, lid)]
    assert first == ["master_id", "scheduled_at", "duration_min", "manager_id"]   # первый взявший — ответственный
    manager.post(f"/leads/{lid}/schedule", data={"master_id": app.ids["master2"], "date": "2026-12-10",
                                                 "time": "10:00", "duration": "120"})
    last = changes(db, lid)[-1]
    assert last == ("master_id", str(app.ids["master1"]), str(app.ids["master2"]), app.ids["manager"])


def test_payment_logged_for_master_and_manager(app, db, manager, master1):
    lid = make_lead(app, db)
    schedule(manager, app, lid)
    master1.post(f"/my/lead/{lid}/done", data={"amount": "110", "method": "card"})
    manager.post(f"/leads/{lid}/payment", data={"amount": "100", "method": "cash"})
    pay = [c for c in changes(db, lid) if c[0].startswith("paid")]
    assert pay == [("paid_cents", None, "11000", app.ids["master1"]), ("paid_method", None, "card", app.ids["master1"]),
                   ("paid_cents", "11000", "10000", app.ids["manager"]), ("paid_method", "card", "cash", app.ids["manager"])]


def test_lead_card_shows_changes(app, db, manager):
    lid = make_lead(app, db, services=[(app.svc["sofa"], 3)])
    manager.post(f"/leads/{lid}/services", data={
        "line_id": [""], "service_id": [str(app.svc["sofa"])], "quantity": ["3"], "discount_pct": "10"})
    html = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "Rabatt" in html and "0 %" in html and "10 %" in html
    assert "105,00" in html and "94,50" in html and "Max Manager" in html


def test_client_edit_logged_and_forgotten_on_anonymize(app, db, manager, admin):
    lid = make_lead(app, db, phone="+491761112222")
    cid = db.execute("SELECT client_id FROM leads WHERE id = ?", (lid,)).fetchone()[0]
    manager.post(f"/clients/{cid}/edit", data={"name": "Klara Neu", "phone": "+491761112222",
                                              "address": "Am Wall 2"})
    manager.post(f"/leads/{lid}/details", data={"source": "phone", "address": "Am Wall 3", "postal_code": "28195"})
    assert [c[0] for c in changes(db, client_id=cid)] == ["name", "address"]
    html = manager.get(f"/clients/{cid}").get_data(as_text=True)
    assert "Klara Neu" in html and "Änderungen" in html
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    left = db.execute("SELECT COUNT(*) FROM audit_log WHERE (client_id = ? OR lead_id = ?) "
                      "AND (old_value IS NOT NULL OR new_value IS NOT NULL)", (cid, lid)).fetchone()[0]
    assert left == 0
    # сам факт правки остаётся
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE client_id = ? OR lead_id = ?", (cid, lid)).fetchone()[0] == 3
