"""Доска: поиск и фильтры в адресе страницы; ответственный менеджер (manager_id)."""
from tests.conftest import make_lead
from tests.test_board import header
from tests.test_leads import lead_row, schedule, status


def ids_on_board(html):
    import re
    return {int(x) for x in re.findall(r'<article class="kcard[^"]*" draggable="true"\s+data-id="(\d+)"', html)}


def test_search_by_name_phone_and_number(app, db, manager):
    a = make_lead(app, db, name="Jürgen Müller", phone="+491761112222")
    b = make_lead(app, db, name="Anna Schulz", phone="+491769998888")
    assert ids_on_board(manager.get("/leads/board?q=müller").get_data(as_text=True)) == {a}
    assert ids_on_board(manager.get("/leads/board?q=0176 999").get_data(as_text=True)) == {b}
    html = manager.get(f"/leads/board?q=%23{b}").get_data(as_text=True)
    assert ids_on_board(html) == {b}
    assert header(html, "new")[0] == 1 and "Gefiltert: 1 Anfragen" in html


def test_filters_source_plz_period(app, db, manager):
    a = make_lead(app, db, phone="+491701000001", source="whatsapp")
    b = make_lead(app, db, phone="+491701000002", source="phone")
    db.execute("UPDATE leads SET postal_code = '28203' WHERE id = ?", (b,))
    old = make_lead(app, db, phone="+491701000003")
    db.execute("UPDATE leads SET created_at = datetime('now', '-40 days') WHERE id = ?", (old,))
    assert ids_on_board(manager.get("/leads/board?source=whatsapp").get_data(as_text=True)) == {a}
    assert ids_on_board(manager.get("/leads/board?plz=2820").get_data(as_text=True)) == {b}
    assert ids_on_board(manager.get("/leads/board?period=30").get_data(as_text=True)) == {a, b}
    assert old in ids_on_board(manager.get("/leads/board?period=90").get_data(as_text=True))
    # мусор в адресе игнорируется
    assert len(ids_on_board(manager.get("/leads/board?source=fax&period=x&plz=%25").get_data(as_text=True))) == 3


def test_employee_filter_and_my_orders(app, db, manager, admin):
    mine = make_lead(app, db, phone="+491702000001")
    status(manager, mine, to="contacted")                      # менеджер взял в работу → ответственный
    other = make_lead(app, db, phone="+491702000002")
    status(admin, other, to="contacted")
    assigned = make_lead(app, db, phone="+491702000003")
    schedule(admin, app, assigned, master="master1")
    assert lead_row(db, mine)["manager_id"] == app.ids["manager"]
    assert lead_row(db, other)["manager_id"] == app.ids["admin"]

    assert ids_on_board(manager.get("/leads/board?mine=1").get_data(as_text=True)) == {mine}
    assert ids_on_board(admin.get("/leads/board?mine=1").get_data(as_text=True)) == {other, assigned}
    # по мастеру: его выезды
    html = manager.get(f"/leads/board?who={app.ids['master1']}").get_data(as_text=True)
    assert ids_on_board(html) == {assigned}
    # ссылки периода в колонках сохраняют фильтр
    assert "closed=30&amp;mine=1" in manager.get("/leads/board?mine=1").get_data(as_text=True) or \
        "mine=1&amp;closed=30" in manager.get("/leads/board?mine=1").get_data(as_text=True)


def test_manager_set_by_creator_and_by_first_contact(app, db, manager, admin):
    r = manager.post("/leads/new", data={"name": "Neu Kunde", "phone": "+491703000001", "source": "phone"})
    assert r.status_code == 302
    created = db.execute("SELECT id, manager_id FROM leads ORDER BY id DESC LIMIT 1").fetchone()
    assert created["manager_id"] == app.ids["manager"]
    # заявка с сайта: ответственного нет, его ставит первый, кто записал контакт
    web = make_lead(app, db, phone="+491703000002", source="website")
    assert lead_row(db, web)["manager_id"] is None
    admin.post(f"/leads/{web}/contacts", data={"channel": "phone"})
    assert lead_row(db, web)["manager_id"] == app.ids["admin"]
    # дальше ответственный не меняется сам
    status(manager, web, to="contacted")
    assert lead_row(db, web)["manager_id"] == app.ids["admin"]


def test_manager_editable_and_logged(app, db, manager, admin):
    lid = make_lead(app, db)
    form = {"source": "phone", "address": "Am Wall 1", "postal_code": "28195"}
    manager.post(f"/leads/{lid}/details", data={**form, "manager_id": str(app.ids["admin"])})
    assert lead_row(db, lid)["manager_id"] == app.ids["admin"]
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "Verantwortlich" in page and "Anna Admin" in page
    # мастера ответственным сделать нельзя
    manager.post(f"/leads/{lid}/details", data={**form, "manager_id": str(app.ids["master1"])})
    assert lead_row(db, lid)["manager_id"] == app.ids["admin"]
    manager.post(f"/leads/{lid}/details", data={**form, "manager_id": ""})
    assert lead_row(db, lid)["manager_id"] is None
    fields = [r[0] for r in db.execute("SELECT field FROM audit_log WHERE lead_id = ?", (lid,))]
    assert fields.count("manager_id") == 2


def test_manager_backfill_from_history(tmp_path):
    from app.db import connect, migrate, migrate_down
    path = tmp_path / "crm.db"
    migrate(path)
    migrate_down(path, to="007")
    conn = connect(path)
    now = "2026-01-01 08:00:00"
    for role, email in (("master", "m@t.de"), ("manager", "k@t.de")):
        conn.execute("INSERT INTO users(name, email, password_hash, role, created_at) VALUES (?, ?, 'x', ?, ?)",
                     (email, email, role, now))
    conn.execute("INSERT INTO clients(name, name_search, phone, created_at) VALUES ('A', 'a', '+491', ?)", (now,))
    conn.execute("INSERT INTO leads(client_id, source, status, created_at, updated_at) VALUES (1, 'website', 'done', ?, ?)",
                 (now, now))
    for user, frm, to in ((None, None, "new"), (2, "new", "contacted"), (1, "scheduled", "done")):
        conn.execute("INSERT INTO status_history(lead_id, user_id, from_status, to_status, changed_at) VALUES (1, ?, ?, ?, ?)",
                     (user, frm, to, now))
    conn.close()
    migrate(path)
    conn = connect(path)
    assert conn.execute("SELECT manager_id FROM leads WHERE id = 1").fetchone()[0] == 2
    conn.close()
