"""Воронка заявки через веб: канбан (JSON), история, отказ, накладки, права."""
import json

from tests.conftest import make_lead


def status(client, lead_id, **data):
    return client.post(f"/leads/{lead_id}/status", json=data, headers={"Accept": "application/json"})


def lead_row(db, lead_id):
    return db.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()


def history(db, lead_id):
    return [(r["from_status"], r["to_status"]) for r in
            db.execute("SELECT * FROM status_history WHERE lead_id = ? ORDER BY id", (lead_id,))]


def test_create_lead_by_manager_links_existing_phone(app, db, manager):
    first = make_lead(app, db, phone="+491761234567")
    resp = manager.post("/leads/new", data={"name": "Andere Schreibweise", "phone": "0176 1234567",
                                            "source": "whatsapp", "services": [str(app.svc["sofa"])]})
    assert resp.status_code == 302
    clients = db.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    assert clients == 1
    new_id = db.execute("SELECT MAX(id) FROM leads").fetchone()[0]
    assert new_id != first
    assert lead_row(db, new_id)["client_id"] == lead_row(db, first)["client_id"]
    assert lead_row(db, new_id)["source"] == "whatsapp"


def test_kanban_move_writes_history(app, db, manager):
    lid = make_lead(app, db)
    r = status(manager, lid, to="contacted")
    assert r.status_code == 200 and r.json["ok"]
    hist = db.execute("SELECT * FROM status_history WHERE lead_id = ? ORDER BY id", (lid,)).fetchall()
    assert [(h["from_status"], h["to_status"]) for h in hist] == [(None, "new"), ("new", "contacted")]
    assert hist[-1]["user_id"] == app.ids["manager"]
    assert hist[-1]["changed_at"]
    assert lead_row(db, lid)["first_contact_at"]


def test_skip_to_scheduled_asks_for_data_then_saves(app, db, manager):
    lid = make_lead(app, db)
    r = status(manager, lid, to="scheduled")
    assert r.status_code == 400 and r.json["code"] == "need_data" and r.json["need"] == ["schedule"]
    r = status(manager, lid, to="scheduled", master_id=app.ids["master1"], date="2026-12-10", time="10:00", duration=90)
    assert r.json["ok"], r.json
    assert history(db, lid)[1:] == [("new", "contacted"), ("contacted", "scheduled")]
    row = lead_row(db, lid)
    assert row["master_id"] == app.ids["master1"] and row["scheduled_at"] == "2026-12-10 09:00:00"  # 10:00 Берлин = 9:00 UTC
    # Мастеру уходит уведомление «Назначен выезд»
    out = db.execute("SELECT * FROM outbox WHERE target = ?", (f"user:{app.ids['master1']}",)).fetchall()
    assert len(out) == 1 and f"#{lid}" in out[0]["text"] and out[0]["button_url"].endswith(f"/my/lead/{lid}")


def test_reject_requires_reason(app, db, manager):
    lid = make_lead(app, db)
    r = status(manager, lid, to="rejected")
    assert r.status_code == 400 and r.json["code"] == "reason_required"
    assert lead_row(db, lid)["status"] == "new"
    r = status(manager, lid, to="rejected", reason_preset="too_expensive")
    assert r.json["ok"]
    row = lead_row(db, lid)
    assert row["status"] == "rejected" and row["reject_reason"] == "preset:too_expensive"
    r = status(manager, lid, to="rejected", reason="   ")
    assert r.status_code == 400


def test_reject_other_reason_text(app, db, manager):
    lid = make_lead(app, db)
    r = status(manager, lid, to="rejected", reason_preset="other", reason="Umzug nach Hamburg")
    assert r.json["ok"]
    assert lead_row(db, lid)["reject_reason"] == "Umzug nach Hamburg"


def schedule(client, app, lid, master="master1", date="2026-12-10", time="10:00", duration=120):
    return status(client, lid, to="scheduled", master_id=app.ids[master], date=date, time=time, duration=duration)


def test_overlap_is_rejected(app, db, manager):
    a, b, c = make_lead(app, db, phone="+491701111111"), make_lead(app, db, phone="+491702222222"), \
        make_lead(app, db, phone="+491703333333")
    assert schedule(manager, app, a, time="10:00", duration=120).json["ok"]
    r = schedule(manager, app, b, time="11:00", duration=60)
    assert r.status_code == 409 and r.json["code"] == "conflict" and f"#{a}" in r.json["message"]
    assert lead_row(db, b)["status"] == "new"
    # Встык без запаса на дорогу (30 мин по умолчанию) тоже нельзя
    assert schedule(manager, app, b, time="12:00", duration=60).status_code == 409
    # С запасом — можно
    assert schedule(manager, app, b, time="12:30", duration=60).json["ok"]
    # Другому мастеру в то же время — можно
    assert schedule(manager, app, c, master="master2", time="10:00").json["ok"]


def test_reschedule_checks_overlap_too(app, db, manager):
    a, b = make_lead(app, db, phone="+491701111111"), make_lead(app, db, phone="+491702222222")
    schedule(manager, app, a, time="08:00", duration=60)
    schedule(manager, app, b, time="14:00", duration=60)
    resp = manager.post(f"/leads/{b}/schedule", data={"master_id": app.ids["master1"], "date": "2026-12-10",
                                                      "time": "08:30", "duration": 60})
    assert resp.status_code == 302
    assert lead_row(db, b)["scheduled_at"] == "2026-12-10 13:00:00"   # не изменилось


def test_rejected_lead_frees_slot(app, db, manager):
    a, b = make_lead(app, db, phone="+491701111111"), make_lead(app, db, phone="+491702222222")
    schedule(manager, app, a)
    status(manager, a, to="rejected", reason="x")
    assert schedule(manager, app, b).json["ok"]


def test_back_step_only_admin(app, db, manager, admin):
    lid = make_lead(app, db)
    status(manager, lid, to="contacted")
    r = status(manager, lid, to="new")
    assert r.status_code == 400 and r.json["code"] == "back_admin_only"
    r = status(admin, lid, to="new")
    assert r.json["ok"]
    assert history(db, lid)[-1] == ("contacted", "new")


def test_paid_is_final(app, db, manager, admin):
    lid = make_lead(app, db)
    r = status(manager, lid, to="paid", master_id=app.ids["master1"], date="2026-12-10", time="10:00",
               duration=60, amount="105,00", method="cash")
    assert r.json["ok"], r.json
    assert history(db, lid)[-1] == ("done", "paid")
    for target in ("done", "rejected", "new"):
        assert status(admin, lid, to=target).status_code == 400


def test_services_total_with_discount_saved_on_server(app, db, manager):
    lid = make_lead(app, db, services=[(1, 1)])
    resp = manager.post(f"/leads/{lid}/services", data={
        "line_id": ["", ""], "service_id": [str(app.svc["sofa"]), str(app.svc["carpet"])],
        "quantity": ["3", "12"], "discount_pct": "10"})
    assert resp.status_code == 302
    assert lead_row(db, lid)["total_cents"] == 22410


def test_price_kept_after_price_change(app, db, admin):
    lid = make_lead(app, db, services=[(app.svc["sofa"], 2)])
    db.execute("UPDATE services SET price_cents = 9900 WHERE id = ?", (app.svc["sofa"],))
    line = db.execute("SELECT id FROM lead_services WHERE lead_id = ?", (lid,)).fetchone()["id"]
    admin.post(f"/leads/{lid}/services", data={"line_id": [str(line)], "service_id": [str(app.svc["sofa"])],
                                               "quantity": ["3"], "discount_pct": "0"})
    assert lead_row(db, lid)["total_cents"] == 3 * 3500


def test_master_done_flow(app, db, manager, master1):
    lid = make_lead(app, db)
    schedule(manager, app, lid)
    resp = master1.post(f"/my/lead/{lid}/done", data={"amount": "110", "method": "card", "master_comment": "ok"})
    assert resp.status_code == 302
    row = lead_row(db, lid)
    assert row["status"] == "done" and row["paid_cents"] == 11000 and row["paid_method"] == "card"
    # мастер не может сам поставить «Оплачена»
    assert master1.post(f"/leads/{lid}/status", data={"to": "paid"}).status_code == 403
    r = status(manager, lid, to="paid")
    assert r.json["ok"] and lead_row(db, lid)["paid_at"]


def test_search_by_name_and_phone(app, db, manager):
    make_lead(app, db, name="Jürgen Müller", phone="+491761112222")
    make_lead(app, db, name="Olga Ivanova", phone="+491763334444")
    assert "Jürgen Müller" in manager.get("/leads?q=müller").get_data(as_text=True)
    page = manager.get("/leads?q=0176 333").get_data(as_text=True)
    assert "Olga Ivanova" in page and "Jürgen" not in page


def test_table_filters(app, db, manager):
    a = make_lead(app, db, phone="+491701111111", source="website")
    make_lead(app, db, phone="+491702222222", source="phone")
    page = manager.get("/leads?source=website").get_data(as_text=True)
    assert f'leads/{a}"' in page and page.count('class="rowlink"') == 1


def test_pages_render(app, db, admin, manager):
    lid = make_lead(app, db)
    for url in ("/leads/board", "/leads", f"/leads/{lid}", "/leads/new", "/clients", "/clients/1", "/schedule",
                "/schedule?view=week", "/profile"):
        assert manager.get(url).status_code == 200, url
    for url in ("/dashboard", "/services", "/users", "/settings", "/import", "/dashboard?p=last_month",
                "/dashboard?p=year", "/dashboard?from=2026-01-01&to=2026-12-31"):
        assert admin.get(url).status_code == 200, url
    for lang in ("de", "ru"):
        admin.post(f"/lang/{lang}", data={"next": "/"})
        assert admin.get(f"/leads/{lid}").status_code == 200
