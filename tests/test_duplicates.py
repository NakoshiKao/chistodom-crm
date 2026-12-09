"""Этап 7: похожие клиенты при новой заявке, «Stammkunde», адрес в карточку клиента, отчёт по отказам."""
from app.logic import dashboard as D
from app.logic import leads as L
from app.timeutil import today_local
from tests.conftest import make_lead
from tests.test_leads import status

FORM = {"source": "phone", "address": "Neue Str. 5", "postal_code": "28195"}


def client_row(db, cid):
    return db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()


def add_client(db, name, phone, email=None, postal_code=None, address=None):
    return db.execute("INSERT INTO clients(name, name_search, phone, email, postal_code, address, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
                      (name, name.casefold(), phone, email, postal_code, address)).lastrowid


# ---------- поиск похожих ----------

def test_possible_duplicates_by_email_and_name_plz(app, db):
    a = add_client(db, "Anna Becker", "+491700000001", email="anna@example.de")
    b = add_client(db, "Bernd Krause", "+491700000002", postal_code="28195 Bremen")
    add_client(db, "Bernd Krause", "+491700000003", postal_code="28203")           # другой индекс — не он
    gone = add_client(db, "Gone Person", "+491700000004", email="gone@example.de")
    db.execute("UPDATE clients SET anonymized_at = datetime('now') WHERE id = ?", (gone,))

    found = L.possible_duplicates(db, phone="+491799999999", email="ANNA@example.de", name="x", postal_code=None)
    assert [(d["id"], d["reason"]) for d in found] == [(a, "email")]
    found = L.possible_duplicates(db, phone="+491799999999", email=None, name="  bernd krause ", postal_code="28195")
    assert [(d["id"], d["reason"]) for d in found] == [(b, "name_plz")]
    # совпадение по телефону — это не «похожий», а тот же клиент
    assert L.possible_duplicates(db, phone="+491700000001", email="anna@example.de", name="", postal_code=None) == []
    # анонимизированных не предлагаем, без индекса имя не сравниваем
    assert L.possible_duplicates(db, phone="+491799999999", email="gone@example.de", name="", postal_code=None) == []
    assert L.possible_duplicates(db, phone="+491799999999", email=None, name="Bernd Krause", postal_code="") == []


def test_new_lead_stops_and_offers_existing_client(app, db, manager):
    cid = add_client(db, "Anna Becker", "+491700000001", email="anna@example.de")
    data = {**FORM, "name": "Anna B.", "phone": "0176 5550000", "email": "anna@example.de", "comment": "Sofa"}
    resp = manager.post("/leads/new", data=data)
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert "Diesen Kunden gibt es vielleicht schon" in page and "gleiche E-Mail" in page
    assert f'value="link:{cid}"' in page and 'value="new"' in page
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0              # ничего не создано

    resp = manager.post("/leads/new", data={**data, "dup_choice": f"link:{cid}"})
    assert resp.status_code == 302
    lead = db.execute("SELECT * FROM leads").fetchone()
    assert lead["client_id"] == cid
    assert lead["comment"].startswith("Tel. aus Anfrage: ") and lead["comment"].endswith("Sofa")
    c = client_row(db, cid)
    assert c["phone"] == "+491700000001"                       # номер клиента не меняется
    assert c["address"] == "Neue Str. 5" and c["postal_code"] == "28195"           # пустой адрес дополнен
    fields = {r["field"] for r in db.execute("SELECT field FROM audit_log WHERE client_id = ?", (cid,))}
    assert {"address", "postal_code"} <= fields
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 1


def test_new_lead_choice_new_client(app, db, manager):
    add_client(db, "Bernd Krause", "+491700000002", postal_code="28195")
    data = {**FORM, "name": "Bernd Krause", "phone": "0176 5550001"}
    assert "gleicher Name und PLZ" in manager.post("/leads/new", data=data).get_data(as_text=True)
    resp = manager.post("/leads/new", data={**data, "dup_choice": "new"})
    assert resp.status_code == 302
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 2


def test_known_phone_links_without_question(app, db, manager):
    cid = add_client(db, "Anna Becker", "+491765550000", email="anna@example.de")
    resp = manager.post("/leads/new", data={**FORM, "name": "Anna", "phone": "0176 5550000"})
    assert resp.status_code == 302
    assert db.execute("SELECT client_id FROM leads").fetchone()[0] == cid


def test_bad_link_choice_falls_back_to_new_client(app, db, manager):
    add_client(db, "Anna Becker", "+491700000001", email="anna@example.de")
    data = {**FORM, "name": "Anna", "phone": "0176 5550000", "email": "anna@example.de", "dup_choice": "link:9999"}
    assert manager.post("/leads/new", data=data).status_code == 302
    lead = db.execute("SELECT l.comment, c.phone FROM leads l JOIN clients c ON c.id = l.client_id").fetchone()
    assert lead["phone"] == "+491765550000" and lead["comment"] is None


# ---------- адрес в карточку клиента ----------

def test_fill_client_address_never_overwrites(app, db):
    cid = add_client(db, "Anna", "+491700000001", address="Alte Str. 1", postal_code="28203", email="a@x.de")
    assert L.fill_client_address(db, cid, "Neue Str. 5", "28195", email="b@x.de") is False
    c = client_row(db, cid)
    assert (c["address"], c["postal_code"], c["email"]) == ("Alte Str. 1", "28203", "a@x.de")
    empty = add_client(db, "Bea", "+491700000002", postal_code="28203")
    assert L.fill_client_address(db, empty, "Neue Str. 5", "28195") is True
    c = client_row(db, empty)
    assert (c["address"], c["postal_code"]) == ("Neue Str. 5", "28203")             # индекс уже был — оставили
    assert L.fill_client_address(db, empty, None, None) is False


def test_details_form_fills_empty_client_address(app, db, manager):
    lid = make_lead(app, db)
    cid = db.execute("SELECT client_id FROM leads WHERE id = ?", (lid,)).fetchone()[0]
    assert client_row(db, cid)["address"] is None
    manager.post(f"/leads/{lid}/details", data={"source": "phone", "address": "Hafenstr. 3", "postal_code": "28217", "comment": ""})
    c = client_row(db, cid)
    assert c["address"] == "Hafenstr. 3" and c["postal_code"] == "28217"


# ---------- Stammkunde ----------

def test_regular_badge_only_after_other_paid_order(app, db, manager):
    first = make_lead(app, db, name="Treue Kundin", phone="+491701111111")
    second = make_lead(app, db, name="Treue Kundin", phone="+491701111111")
    board = manager.get("/leads/board").get_data(as_text=True)
    assert "★ Stammkunde" not in board
    db.execute("UPDATE leads SET status = 'paid', paid_cents = 5000, paid_at = datetime('now') WHERE id = ?", (first,))
    board = manager.get("/leads/board").get_data(as_text=True)
    assert board.count("★ Stammkunde") == 1                       # только у второй; у самой оплаченной — нет
    assert "★ Stammkunde" in manager.get(f"/leads/{second}").get_data(as_text=True)
    assert "★ Stammkunde" not in manager.get(f"/leads/{first}").get_data(as_text=True)


# ---------- отчёт по отказам ----------

def reject(manager, lid, **reason):
    assert status(manager, lid, to="rejected", **reason).status_code == 200


def test_rejection_report_groups_and_sums(app, db, manager):
    leads = [make_lead(app, db, phone=f"+49170200000{i}") for i in range(5)]
    reject(manager, leads[0], reason_preset="too_expensive")
    reject(manager, leads[1], reason_preset="too_expensive")
    reject(manager, leads[2], reason="Hund hat das Sofa gefressen")
    db.execute("UPDATE leads SET total_cents = 0 WHERE id = ?", (leads[2],))
    reject(manager, leads[3], reason_preset="area")
    db.execute("UPDATE leads SET status = 'paid', paid_cents = 1000, paid_at = datetime('now') WHERE id = ?",
               (leads[4],))
    one = db.execute("SELECT total_cents FROM leads WHERE id = ?", (leads[0],)).fetchone()[0]
    assert one > 0

    today = today_local()
    r = D.rejection_report(db, today, today)
    assert r["total"] == 4 and r["paid"] == 1 and r["reject_rate"] == 0.8
    assert r["cents"] == 3 * one and r["no_price"] == 1
    groups = {g["key"]: g for g in r["groups"]}
    assert r["groups"][0]["key"] == "too_expensive"
    assert groups["too_expensive"]["count"] == 2 and groups["too_expensive"]["share"] == 0.5
    assert groups["too_expensive"]["cents"] == 2 * one
    assert groups["other"]["texts"][0]["text"] == "Hund hat das Sofa gefressen"
    assert groups["area"]["count"] == 1

    page = manager.get("/leads/rejections").get_data(as_text=True)
    assert "Zu teuer" in page and "Sonstige Gründe" in page and "Hund hat das Sofa gefressen" in page
    assert "80 %" in page and "50 %" in page
    assert manager.get("/leads/rejections?days=7").status_code == 200
    assert manager.get(f"/leads/rejections?from={today}&to={today}").status_code == 200


def test_rejection_report_empty_and_old_rejections(app, db, manager):
    lid = make_lead(app, db)
    reject(manager, lid, reason_preset="no_need")
    db.execute("UPDATE leads SET rejected_at = datetime('now', '-60 days') WHERE id = ?", (lid,))
    r = D.rejection_report(db, today_local(), today_local())
    assert r["total"] == 0 and r["reject_rate"] is None and r["groups"] == []
    page = manager.get("/leads/rejections?days=30").get_data(as_text=True)
    assert "Keine Absagen im Zeitraum." in page
    assert "Kein Bedarf mehr" in manager.get("/leads/rejections?days=90").get_data(as_text=True)


def test_rejection_report_access_and_board_link(app, db, manager, master1):
    assert master1.get("/leads/rejections").status_code in (302, 403)
    board = manager.get("/leads/board").get_data(as_text=True)
    assert "/leads/rejections?days=7" in board and "Auswertung" in board
