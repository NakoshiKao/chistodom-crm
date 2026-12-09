"""Этап 11: письма клиентам — подтверждение с .ics, перенос, напоминание накануне, счёт, очередь и повторы."""
import json
from datetime import date, timedelta
from email import message_from_bytes

import pytest

from app import client_mail, jobs, mailer
from app.timeutil import today_local
from tests.conftest import make_lead
from tests.test_leads import lead_row, schedule
from tests.test_public_form import submit


@pytest.fixture
def mail_on(app, db):
    app.config["MAIL_BACKEND"] = "log"
    db.execute("INSERT INTO settings(key, value) VALUES ('mail_enabled', '1')")
    return app


def with_email(db, lid, email="klara@example.de", lang=None):
    db.execute("UPDATE clients SET email = ?, lang = ? WHERE id = (SELECT client_id FROM leads WHERE id = ?)",
               (email, lang, lid))


def mails(db, lid=None, kind=None):
    sql, args = "SELECT * FROM email_outbox WHERE 1 = 1", []
    if lid is not None:
        sql += " AND lead_id = ?"
        args.append(lid)
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    return db.execute(sql + " ORDER BY id", args).fetchall()


def test_nothing_queued_without_mailbox(app, db, manager, admin):
    db.execute("INSERT INTO settings(key, value) VALUES ('mail_enabled', '1')")
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid)
    assert mails(db) == []
    page = admin.get("/settings").get_data(as_text=True)
    assert "Noch kein Postfach eingerichtet" in page
    admin.post("/settings/mail", data={"action": "test"})
    assert mails(db) == []
    with app.app_context():
        assert mailer.send_pending(db) == 0


def test_mailbox_but_switched_off(app, db, manager):
    app.config["MAIL_BACKEND"] = "log"
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid)
    assert mails(db) == []


def test_confirmation_with_ics_and_reschedule(mail_on, app, db, manager):
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid, time="10:00", duration=120)
    [m] = mails(db, lid)
    assert m["kind"] == "confirm" and m["to_addr"] == "klara@example.de"
    assert m["subject"] == "Ihr Reinigungstermin am 10.12.2026"
    assert "Wann: Donnerstag, 10.12.2026, 10:00–12:00 Uhr" in m["body"] and "Wo: Am Wall 1, 28195" in m["body"]
    assert "Leistungen: Sofa × 3" in m["body"] and "Guten Tag Klara Kunde," in m["body"]
    [att] = json.loads(m["attachments"])
    ics = att["text"]
    assert att["name"] == "termin.ics" and att["mime"] == "text/calendar"
    assert "DTSTART:20261210T090000Z\r\n" in ics and "DTEND:20261210T110000Z" in ics
    assert f"UID:lead-{lid}@crm.example.test" in ics and "SEQUENCE:0" in ics and "LOCATION:Am Wall 1\\, 28195" in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    # смена только мастера — клиенту писать незачем
    manager.post(f"/leads/{lid}/schedule", json={"master_id": str(app.ids["master2"]), "date": "2026-12-10",
                                                 "time": "10:00", "duration": "120"}, headers={"Accept": "application/json"})
    assert len(mails(db, lid)) == 1
    # перенос — новое письмо «verschoben», то же событие в календаре с SEQUENCE 1
    manager.post(f"/leads/{lid}/schedule", json={"master_id": str(app.ids["master2"]), "date": "2026-12-11",
                                                 "time": "14:00", "duration": "120"}, headers={"Accept": "application/json"})
    moved = mails(db, lid)[-1]
    assert moved["subject"] == "Ihr Termin wurde verschoben: 11.12.2026" and "Der neue Termin:" in moved["body"]
    assert "SEQUENCE:1" in json.loads(moved["attachments"])[0]["text"]
    with app.app_context():                            # повторный вызов с тем же временем — ничего
        assert client_mail.appointment(db, lid) is None
    assert len(mails(db, lid)) == 2


def test_russian_client_and_no_email(mail_on, app, db, manager):
    ru = make_lead(app, db, phone="+491701000001")
    with_email(db, ru, "ivan@example.de", lang="ru")
    schedule(manager, app, ru, time="10:00")
    m = mails(db, ru)[0]
    assert m["subject"] == "Ваша запись на чистку 10.12.2026" and "Когда: Четверг, 10.12.2026" in m["body"]
    none = make_lead(app, db, phone="+491701000002")
    with_email(db, none, "kaputt")
    schedule(manager, app, none, time="14:00")
    assert mails(db, none) == []
    page = manager.get(f"/leads/{ru}").get_data(as_text=True)
    assert "E-Mails an den Kunden" in page and "Terminbestätigung" in page and "wartet" in page


def test_queue_sends_retries_and_gives_up(mail_on, app, db, manager):
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid)
    got = []
    with app.app_context():
        assert mailer.send_pending(db, sender=lambda msg, cfg: got.append(msg)) == 1
        assert mailer.send_pending(db, sender=lambda msg, cfg: got.append(msg)) == 0      # уже отправлено
    msg = got[0]
    assert msg["To"] == "klara@example.de" and msg["Subject"].startswith("Ihr Reinigungstermin")
    cal = [p for p in msg.iter_attachments() if p.get_content_type() == "text/calendar"]
    assert cal and cal[0].get_param("method") == "PUBLISH"
    assert mails(db, lid)[0]["sent_at"]

    def boom(msg, cfg):
        raise OSError("connection refused")
    with app.app_context():
        client_mail.test(db, "chef@example.de", "de")
        test_id = mails(db, kind="test")[0]["id"]
        for attempt in range(1, 6):
            db.execute("UPDATE email_outbox SET next_try_at = '2000-01-01 00:00:00' WHERE id = ?", (test_id,))
            assert mailer.send_pending(db, sender=boom) == 0
            row = db.execute("SELECT * FROM email_outbox WHERE id = ?", (test_id,)).fetchone()
            assert row["attempts"] == attempt and row["last_error"] == "connection refused"
            assert (row["failed_at"] is not None) == (attempt == 5)
        assert row["next_try_at"] > row["created_at"]


def test_log_backend_writes_file(mail_on, app, db, manager):
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid)
    with app.app_context():
        assert mailer.send_pending(db) == 1
    text = (app.config["LOG_DIR"] / "mail.log").read_text("utf-8")
    assert "To: klara@example.de" in text and "termin.ics" in text


def test_reminder_day_before(mail_on, app, db, manager):
    today = today_local()
    tomorrow = today + timedelta(days=1)
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid, date=tomorrow.isoformat(), time="10:00")
    with app.app_context():
        assert jobs.client_reminders(db, today=today) == 0                 # подтверждение только что ушло
        db.execute("UPDATE email_outbox SET created_at = datetime('now', '-2 days') WHERE lead_id = ?", (lid,))
        db.execute("DELETE FROM settings WHERE key = 'job_last_client_reminders'")
        assert jobs.client_reminders(db, today=today) == 1
        assert jobs.client_reminders(db, today=today) == 0                 # второй раз в тот же день — нет
        db.execute("DELETE FROM settings WHERE key = 'job_last_client_reminders'")
        assert jobs.client_reminders(db, today=today) == 0                 # на это время уже напомнили
    rem = mails(db, lid, "reminder")
    assert len(rem) == 1 and rem[0]["subject"].startswith("Erinnerung: Ihr Reinigungstermin morgen")
    with app.app_context():
        db.execute("UPDATE settings SET value = '0' WHERE key = 'mail_enabled'")
        db.execute("DELETE FROM settings WHERE key = 'job_last_client_reminders'")
        assert jobs.client_reminders(db, today=date(2026, 12, 9)) == 0


def test_invoice_by_email(mail_on, app, db, manager, master1):
    lid = make_lead(app, db)
    schedule(manager, app, lid)
    master1.post(f"/my/lead/{lid}/done", data={"amount": "105", "method": "cash"})
    manager.post(f"/leads/{lid}/invoice")
    inv = db.execute("SELECT * FROM invoices").fetchone()
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "per E-Mail senden" not in page                                  # у клиента нет e-mail
    r = manager.post(f"/invoices/{inv['id']}/email")
    assert "keine gültige E-Mail" in manager.get(r.headers["Location"]).get_data(as_text=True)
    with_email(db, lid)
    assert "per E-Mail senden" in manager.get(f"/leads/{lid}").get_data(as_text=True)
    manager.post(f"/invoices/{inv['id']}/email")
    m = mails(db, lid, "invoice")[0]
    assert m["ref"] == inv["number"] and m["subject"] == f"Ihre Rechnung {inv['number']}" and "105,00 €" in m["body"]
    got = []
    with app.app_context():
        mailer.send_pending(db, sender=lambda msg, cfg: got.append(msg))
    pdf = [p for p in got[-1].iter_attachments() if p.get_content_type() == "application/pdf"][0]
    assert pdf.get_filename() == f"Rechnung-{inv['number']}.pdf" and pdf.get_content()[:5] == b"%PDF-"
    assert message_from_bytes(got[-1].as_bytes())["Subject"] == f"Ihre Rechnung {inv['number']}"


def test_public_form_email_and_language(app, db):
    c = app.test_client()
    r = submit(c, app, email="anna@example.de", lang="ru")
    assert r.status_code == 302
    client = db.execute("SELECT * FROM clients").fetchone()
    assert client["email"] == "anna@example.de" and client["lang"] == "ru"
    r = submit(app.test_client(), app, email="nicht-gültig", phone="0176 5550002")
    assert r.status_code == 400 and "Bitte prüfen Sie die E-Mail-Adresse." in r.get_data(as_text=True)
    page = app.test_client().get("/anfrage").get_data(as_text=True)
    assert 'name="email"' in page and "E-Mail (freiwillig)" in page


def test_client_form_language(app, db, manager):
    lid = make_lead(app, db)
    cid = lead_row(db, lid)["client_id"]
    manager.post(f"/clients/{cid}/edit", data={"name": "Klara Kunde", "phone": "+4917612345678", "lang": "ru"})
    assert db.execute("SELECT lang FROM clients WHERE id = ?", (cid,)).fetchone()[0] == "ru"
    assert 'name="lang"' in manager.get(f"/clients/{cid}").get_data(as_text=True)


def test_anonymize_clears_emails(mail_on, app, db, manager, admin):
    lid = make_lead(app, db)
    with_email(db, lid)
    schedule(manager, app, lid)
    cid = lead_row(db, lid)["client_id"]
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    m = mails(db, lid)[0]
    assert m["to_addr"] == "" and m["body"] == "" and m["failed_at"] and m["sent_at"] is None
    with app.app_context():
        assert mailer.send_pending(db) == 0


def test_settings_switch_and_test_mail(mail_on, app, db, admin):
    db.execute("UPDATE settings SET value = '0' WHERE key = 'mail_enabled'")
    page = admin.get("/settings").get_data(as_text=True)
    assert "Postfach eingerichtet" in page and "Test-E-Mail an admin@t.de" in page
    admin.post("/settings/mail", data={"action": "save", "mail_enabled": "1"})
    assert db.execute("SELECT value FROM settings WHERE key = 'mail_enabled'").fetchone()[0] == "1"
    r = admin.post("/settings/mail", data={"action": "test"})
    assert "Test-E-Mail an admin@t.de gesendet." in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert mails(db, kind="test")[0]["sent_at"]


def test_email_validation():
    assert mailer.valid("a@b.de") and not mailer.valid("a@b") and not mailer.valid("a b@c.de")
    assert not mailer.valid("") and not mailer.valid(None) and not mailer.valid("x" * 200 + "@b.de")
