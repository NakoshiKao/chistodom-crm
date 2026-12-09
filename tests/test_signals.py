"""Сигналы на доске: пороги просрочек, заполнение status_changed_at, журнал контактов."""
from datetime import UTC, date, datetime, timedelta

from app.domain import signals
from app.domain.signals import DANGER, WARN, Thresholds
from app.timeutil import to_db
from tests.conftest import make_lead
from tests.test_leads import lead_row, schedule, status

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 9)
TH = Thresholds()


def ago(**kw):
    return to_db(NOW - timedelta(**kw))


def sig(**lead):
    return signals.for_lead(lead, NOW, TODAY, TH)


# ---------- Neu ----------

def test_new_thresholds_2h_and_24h():
    assert sig(status="new", created_at=ago(hours=1, minutes=59)) is None
    s = sig(status="new", created_at=ago(hours=2))
    assert (s.kind, s.level, s.hours) == ("waiting", WARN, 2)
    assert sig(status="new", created_at=ago(hours=24)).level == WARN          # ровно 24 ч — ещё жёлтая
    s = sig(status="new", created_at=ago(hours=26))
    assert (s.level, s.hours) == (DANGER, 26)
    assert sig(status="new", created_at=ago(days=3, hours=5)).days == 3


def test_new_thresholds_from_settings():
    th = Thresholds(new_warn_hours=1, new_alert_hours=4)
    assert signals.for_lead({"status": "new", "created_at": ago(hours=1)}, NOW, TODAY, th).level == WARN
    assert signals.for_lead({"status": "new", "created_at": ago(hours=5)}, NOW, TODAY, th).level == DANGER


# ---------- Kontaktiert ----------

def test_followup_after_two_days_from_status_change_or_last_contact():
    assert sig(status="contacted", created_at=ago(days=9), status_changed_at=ago(days=2)) is None
    s = sig(status="contacted", created_at=ago(days=9), status_changed_at=ago(days=2, minutes=1))
    assert (s.kind, s.level, s.days) == ("followup", WARN, 2)
    # свежий контакт из журнала снимает напоминание
    assert sig(status="contacted", status_changed_at=ago(days=5), last_contact_at=ago(hours=3)) is None


def test_followup_by_planned_date():
    s = sig(status="contacted", status_changed_at=ago(days=5), next_contact_on="2026-12-12")
    assert (s.kind, s.level, s.on) == ("followup_planned", None, date(2026, 12, 12))
    s = sig(status="contacted", status_changed_at=ago(hours=1), next_contact_on="2026-12-09")
    assert (s.kind, s.level) == ("followup", WARN)


# ---------- Termin vereinbart ----------

def test_appointment_over_after_start_plus_duration():
    lead = {"status": "scheduled", "scheduled_at": ago(hours=2), "duration_min": 120}
    assert sig(**lead) is None                                                # заканчивается прямо сейчас
    lead["duration_min"] = 119
    s = sig(**lead)
    assert (s.kind, s.level) == ("appointment_over", DANGER)
    assert sig(status="scheduled", scheduled_at=to_db(NOW + timedelta(hours=1)), duration_min=60) is None


# ---------- Erledigt ----------

def test_payment_open_after_three_days():
    assert sig(status="done", completed_at=ago(days=3)) is None
    s = sig(status="done", completed_at=ago(days=3, minutes=1))
    assert (s.kind, s.level, s.days) == ("payment_open", DANGER, 3)
    assert sig(status="done", completed_at=ago(days=10)).days == 10
    # без completed_at — от смены статуса
    assert sig(status="done", status_changed_at=ago(days=4)).kind == "payment_open"


def test_closed_statuses_have_no_signal():
    assert sig(status="paid", status_changed_at=ago(days=90)) is None
    assert sig(status="rejected", status_changed_at=ago(days=90)) is None


# ---------- база и страницы ----------

def test_status_changed_at_set_on_create_and_move(app, db, manager):
    lid = make_lead(app, db)
    row = lead_row(db, lid)
    assert row["status_changed_at"] == row["created_at"]
    db.execute("UPDATE leads SET status_changed_at = '2020-01-01 00:00:00' WHERE id = ?", (lid,))
    status(manager, lid, to="contacted")
    assert lead_row(db, lid)["status_changed_at"] > "2026"


def test_migration_backfill(tmp_path):
    from app.db import connect, migrate, migrate_down
    path = tmp_path / "crm.db"
    migrate(path)
    migrate_down(path, to="005")
    conn = connect(path)
    conn.execute("INSERT INTO clients(name, name_search, phone, created_at) VALUES ('A', 'a', '+491', '2026-01-01')")
    rows = [  # (status, created, first_contact, completed, paid, history to_status, history time)
        ("contacted", "2026-01-01 08:00:00", "2026-01-01 09:00:00", None, None, "contacted", "2026-01-02 10:00:00"),
        ("done", "2026-01-01 08:00:00", None, "2026-01-05 10:00:00", None, None, None),
        ("new", "2026-01-03 08:00:00", None, None, None, None, None),
    ]
    for st, created, fc, comp, paid, h_to, h_at in rows:
        lid = conn.execute("INSERT INTO leads(client_id, source, status, created_at, updated_at, first_contact_at, "
                           "completed_at, paid_at) VALUES (1, 'phone', ?, ?, ?, ?, ?, ?)",
                           (st, created, created, fc, comp, paid)).lastrowid
        if h_to:
            conn.execute("INSERT INTO status_history(lead_id, from_status, to_status, changed_at) VALUES (?, 'new', ?, ?)",
                         (lid, h_to, h_at))
    conn.close()
    migrate(path)
    conn = connect(path)
    got = [r[0] for r in conn.execute("SELECT status_changed_at FROM leads ORDER BY id")]
    conn.close()
    assert got == ["2026-01-02 10:00:00", "2026-01-05 10:00:00", "2026-01-03 08:00:00"]


def test_board_shows_signals_and_quick_done(app, db, manager):
    old_new = make_lead(app, db, phone="+491701111111")
    db.execute("UPDATE leads SET created_at = datetime('now', '-30 hours') WHERE id = ?", (old_new,))
    over = make_lead(app, db, phone="+491702222222")
    assert schedule(manager, app, over, date="2026-12-01", time="10:00", duration=60).json["ok"]
    html = manager.get("/leads/board").get_data(as_text=True)
    assert "seit 30 Std." in html and "sig-danger" in html
    assert "Termin vorbei" in html and 'data-quick="done"' in html
    assert "wartet zu lange" not in html
    # «→ Erledigt»: сервер просит сумму, с суммой — переводит
    r = status(manager, over, to="done")
    assert r.status_code == 400 and r.json["code"] == "need_data" and r.json["need"] == ["payment"]
    assert status(manager, over, to="done", amount="105,00", method="cash").json["ok"]
    assert lead_row(db, over)["status"] == "done"


def test_contact_log_moves_new_and_sets_reminder(app, db, manager):
    lid = make_lead(app, db)
    r = manager.post(f"/leads/{lid}/contacts", data={"channel": "whatsapp", "note": "ruft nach dem Urlaub zurück",
                                                     "next_contact_on": "2026-12-20", "mark_contacted": "1"})
    assert r.status_code == 302
    row = lead_row(db, lid)
    assert row["status"] == "contacted" and row["first_contact_at"] and row["last_contact_at"]
    assert row["next_contact_on"] == "2026-12-20"
    html = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "ruft nach dem Urlaub zurück" in html and "Nachfassen am 20.12." in html
    board = manager.get("/leads/board").get_data(as_text=True)
    assert "Nachfassen am 20.12." in board
    # новый контакт без даты убирает напоминание
    manager.post(f"/leads/{lid}/contacts", data={"channel": "phone"})
    assert lead_row(db, lid)["next_contact_on"] is None
    assert manager.post(f"/leads/{lid}/contacts", data={"channel": "fax"}).status_code == 302
    assert db.execute("SELECT COUNT(*) FROM lead_contacts WHERE lead_id = ?", (lid,)).fetchone()[0] == 2


def test_contact_notes_forgotten_on_anonymize(app, db, manager, admin):
    lid = make_lead(app, db)
    manager.post(f"/leads/{lid}/contacts", data={"channel": "phone", "note": "Frau K. privat"})
    cid = lead_row(db, lid)["client_id"]
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    assert db.execute("SELECT note FROM lead_contacts WHERE lead_id = ?", (lid,)).fetchone()[0] is None


def test_thresholds_in_settings(app, db, admin, manager):
    page = admin.get("/settings").get_data(as_text=True)
    assert 'name="sig_payment_days"' in page and "Hinweise auf dem Board" in page
    form = {"work_days": ["1", "2"], "work_start": "08:00", "work_end": "18:00", "travel_buffer_min": "30",
            "reminder_min": "15", "sig_new_warn_hours": "1", "sig_new_alert_hours": "4",
            "sig_followup_days": "5", "sig_payment_days": "7"}
    admin.post("/settings", data=form)
    from app import settings_store as S
    assert S.get_int(db, "sig_new_alert_hours") == 4 and S.get_int(db, "sig_payment_days") == 7
    lid = make_lead(app, db)
    db.execute("UPDATE leads SET created_at = datetime('now', '-5 hours') WHERE id = ?", (lid,))
    assert "seit 5 Std." in manager.get("/leads/board").get_data(as_text=True)
    # жёлтый порог не может быть больше красного
    admin.post("/settings", data={**form, "sig_new_warn_hours": "10", "sig_new_alert_hours": "4"})
    assert S.get_int(db, "sig_new_warn_hours") == 1
