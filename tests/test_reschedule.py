"""Этап 9: перенос выезда в календаре (JSON), проверка пересечений, сообщения мастерам."""
from tests.conftest import make_lead
from tests.test_leads import lead_row, schedule

JSON = {"Accept": "application/json"}


def move(client, lid, master_id, date="2026-12-10", time="10:00", duration=120):
    return client.post(f"/leads/{lid}/schedule", json={"master_id": str(master_id), "date": date, "time": time,
                                                       "duration": str(duration)}, headers=JSON)


def outbox(db, user_id):
    return [r["text"] for r in db.execute("SELECT text FROM outbox WHERE target = ? ORDER BY id", (f"user:{user_id}",))]


def audit_count(db, lid):
    return db.execute("SELECT COUNT(*) FROM audit_log WHERE lead_id = ?", (lid,)).fetchone()[0]


def test_move_time_same_master_notifies_with_old_slot(app, db, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid, time="10:00", duration=120)
    db.execute("DELETE FROM outbox")
    r = move(manager, lid, app.ids["master1"], time="14:30")
    assert r.status_code == 200 and r.json == {"ok": True, "unchanged": False}
    assert lead_row(db, lid)["scheduled_at"] == "2026-12-10 13:30:00"         # 14:30 по Берлину
    texts = outbox(db, app.ids["master1"])
    assert len(texts) == 1
    assert f"Einsatz #{lid} geändert" in texts[0]
    assert "<s>Do, 10.12. 10:00–12:00</s> → <b>Do, 10.12. 14:30–16:30</b>" in texts[0]
    assert outbox(db, app.ids["master2"]) == []


def test_move_to_other_master_notifies_both(app, db, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid, time="10:00")
    db.execute("DELETE FROM outbox")
    assert move(manager, lid, app.ids["master2"], date="2026-12-11", time="09:00").json["ok"]
    row = lead_row(db, lid)
    assert row["master_id"] == app.ids["master2"] and row["scheduled_at"] == "2026-12-11 08:00:00"
    new_text = outbox(db, app.ids["master2"])
    old_text = outbox(db, app.ids["master1"])
    assert len(new_text) == 1 and f"Neuer Einsatz #{lid}" in new_text[0] and "Klara Kunde" in new_text[0]
    assert len(old_text) == 1 and f"Einsatz #{lid} ist nicht mehr bei dir" in old_text[0]
    assert "<s>Do, 10.12. 10:00–12:00</s>" in old_text[0]
    assert "Klara" not in old_text[0]                       # прежнему мастеру данные клиента больше не нужны


def test_drop_on_same_place_changes_nothing(app, db, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid, time="10:00", duration=120)
    db.execute("DELETE FROM outbox")
    before = audit_count(db, lid)
    r = move(manager, lid, app.ids["master1"], time="10:00", duration=120)
    assert r.json == {"ok": True, "unchanged": True}
    assert outbox(db, app.ids["master1"]) == [] and audit_count(db, lid) == before


def test_conflict_keeps_job_in_place(app, db, manager):
    a, b = make_lead(app, db, phone="+491701111111"), make_lead(app, db, phone="+491702222222")
    schedule(manager, app, a, time="10:00", duration=120)
    schedule(manager, app, b, master="master2", time="10:00", duration=60)
    db.execute("DELETE FROM outbox")
    r = move(manager, b, app.ids["master1"], time="11:00", duration=60)
    assert r.status_code == 409 and r.json["code"] == "conflict" and f"#{a}" in r.json["message"]
    row = lead_row(db, b)
    assert row["master_id"] == app.ids["master2"] and row["scheduled_at"] == "2026-12-10 09:00:00"
    # запас на дорогу тоже учитывается: встык к выезду a нельзя
    assert move(manager, b, app.ids["master1"], time="12:00", duration=60).status_code == 409
    assert move(manager, b, app.ids["master1"], time="12:30", duration=60).json["ok"]
    assert db.execute("SELECT COUNT(*) FROM outbox WHERE target = ?", (f"user:{app.ids['master1']}",)).fetchone()[0] == 1


def test_only_scheduled_jobs_can_be_moved(app, db, manager, master1):
    lid = make_lead(app, db)
    schedule(manager, app, lid)
    master1.post(f"/my/lead/{lid}/done", data={"amount": "100", "method": "cash"})
    r = move(manager, lid, app.ids["master1"], time="15:00")
    assert r.status_code == 400 and r.json["ok"] is False
    assert move(master1, lid, app.ids["master1"], time="15:00").status_code in (302, 403)
    bad = make_lead(app, db, phone="+491703333333")
    schedule(manager, app, bad, time="16:00", duration=60)
    assert move(manager, bad, 999999, time="17:00").json["code"] == "bad_master"
    assert move(manager, bad, app.ids["master1"], time="25:00").status_code == 400


def test_calendar_marks_movable_items(app, db, manager, master1):
    a, b = make_lead(app, db, phone="+491701111111"), make_lead(app, db, phone="+491702222222")
    schedule(manager, app, a, time="09:00", duration=60)
    schedule(manager, app, b, time="13:00", duration=60)
    master1.post(f"/my/lead/{b}/done", data={"amount": "50", "method": "cash"})
    assert lead_row(db, b)["status"] == "done"
    day = manager.get("/schedule?date=2026-12-10").get_data(as_text=True)
    assert day.count("data-drag") == 1 and f'data-id="{a}"' in day and f'data-id="{b}"' not in day
    assert 'data-start="09:00" data-duration="60"' in day and 'data-date="2026-12-10"' in day
    assert "kurz gedrückt halten" in day
    week = manager.get("/schedule?view=week&date=2026-12-10").get_data(as_text=True)
    assert 'class="week-cell" data-master=' in week and week.count("data-drag") == 1
    assert "die Uhrzeit bleibt gleich" in week


def test_form_reschedule_still_redirects(app, db, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid, time="10:00")
    r = manager.post(f"/leads/{lid}/schedule", data={"master_id": app.ids["master1"], "date": "2026-12-10",
                                                     "time": "11:00", "duration": "120"})
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/leads/{lid}")
    assert lead_row(db, lid)["scheduled_at"] == "2026-12-10 10:00:00"
