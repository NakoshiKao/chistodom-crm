"""Фоновые задачи: напоминания, сводки 18:00 / 9:00, отправка очереди, привязка Telegram."""
from datetime import date, datetime, timedelta

from app import jobs
from app.settings_store import get as setting
from app.timeutil import TZ, UTC, to_db
from app.views.settings import new_link_code
from tests.conftest import make_lead
from tests.test_leads import schedule


def berlin(*a):
    return datetime(*a, tzinfo=TZ).astimezone(UTC)


def test_reminder_after_15_working_minutes(app, db):
    lid = make_lead(app, db)
    db.execute("UPDATE leads SET created_at = ? WHERE id = ?", (to_db(berlin(2026, 12, 1, 10, 0)), lid))
    with app.app_context():
        assert jobs.check_reminders(db, now=berlin(2026, 12, 1, 10, 14)) == 0
        assert jobs.check_reminders(db, now=berlin(2026, 12, 1, 10, 15)) == 1
        assert jobs.check_reminders(db, now=berlin(2026, 12, 1, 10, 30)) == 0   # только одно напоминание
    out = db.execute("SELECT * FROM outbox WHERE target = 'group'").fetchall()
    assert len(out) == 1 and f"#{lid}" in out[0]["text"] and "15" in out[0]["text"]


def test_no_reminder_at_night(app, db):
    lid = make_lead(app, db)
    db.execute("UPDATE leads SET created_at = ? WHERE id = ?", (to_db(berlin(2026, 12, 1, 23, 0)), lid))
    with app.app_context():
        assert jobs.check_reminders(db, now=berlin(2026, 12, 1, 23, 30)) == 0
        assert jobs.check_reminders(db, now=berlin(2026, 12, 2, 8, 14)) == 0
        assert jobs.check_reminders(db, now=berlin(2026, 12, 2, 8, 15)) == 1


def test_no_reminder_if_contacted(app, db, manager):
    lid = make_lead(app, db)
    db.execute("UPDATE leads SET created_at = ? WHERE id = ?", (to_db(berlin(2026, 12, 1, 10, 0)), lid))
    manager.post(f"/leads/{lid}/status", json={"to": "contacted"}, headers={"Accept": "application/json"})
    with app.app_context():
        assert jobs.check_reminders(db, now=berlin(2026, 12, 1, 11, 0)) == 0


def test_master_digest_at_18(app, db, manager):
    db.execute("UPDATE users SET telegram_chat_id = '111' WHERE id = ?", (app.ids["master1"],))
    db.execute("UPDATE users SET telegram_chat_id = '222' WHERE id = ?", (app.ids["master2"],))
    lid = make_lead(app, db)
    schedule(manager, app, lid, master="master1", date="2026-12-11", time="09:30")
    db.execute("DELETE FROM outbox")
    with app.app_context():
        assert jobs.master_digest(db, today=date(2026, 12, 10)) == 2
        assert jobs.master_digest(db, today=date(2026, 12, 10)) == 0      # второй раз в тот же день — нет
    m1 = db.execute("SELECT text FROM outbox WHERE target = ?", (f"user:{app.ids['master1']}",)).fetchone()["text"]
    m2 = db.execute("SELECT text FROM outbox WHERE target = ?", (f"user:{app.ids['master2']}",)).fetchone()["text"]
    assert "09:30" in m1 and f"#{lid}" in m1 and "Am Wall 1" in m1
    assert "keine Einsätze" in m2


def test_owner_summary_at_9(app, db, manager):
    db.execute("UPDATE users SET telegram_chat_id = '999' WHERE id = ?", (app.ids["admin"],))
    lid = make_lead(app, db)
    db.execute("UPDATE leads SET created_at = ? WHERE id = ?", (to_db(berlin(2026, 12, 9, 12, 0)), lid))
    with app.app_context():
        assert jobs.owner_summary(db, today=date(2026, 12, 10)) == 1
    text = db.execute("SELECT text FROM outbox WHERE target = ?", (f"user:{app.ids['admin']}",)).fetchone()["text"]
    assert "09.12.2026" in text and "Neue Anfragen: 1" in text


def test_flush_without_token_writes_log(app, db):
    with app.app_context():
        from app import notify
        notify.enqueue(db, "group", "<b>Test</b>", "Öffnen", "https://x/1")
        assert jobs.flush_outbox(db, "", app.config["LOG_DIR"]) == 1
    assert db.execute("SELECT sent_at FROM outbox").fetchone()["sent_at"]
    assert "<b>Test</b>" in (app.config["LOG_DIR"] / "telegram.log").read_text(encoding="utf-8")


def test_flush_with_token_sends(app, db, monkeypatch):
    sent = []
    monkeypatch.setattr(jobs, "send_message", lambda token, chat, text, bt, bu: sent.append((chat, text, bu)))
    db.execute("INSERT INTO settings(key, value) VALUES ('tg_group_chat_id', '-100500')")
    with app.app_context():
        from app import notify
        notify.enqueue(db, "group", "hallo", "CRM", "https://crm/1")
        notify.enqueue(db, f"user:{app.ids['master1']}", "kein chat")
        jobs.flush_outbox(db, "TOKEN", app.config["LOG_DIR"])
    assert sent == [("-100500", "hallo", "https://crm/1")]
    rows = db.execute("SELECT sent_at, last_error FROM outbox ORDER BY id").fetchall()
    assert rows[0]["sent_at"] and rows[1]["last_error"] == "no chat linked"


def test_flush_retries_on_error(app, db, monkeypatch):
    from app.telegram import TelegramError

    def boom(*a):
        raise TelegramError("502")
    monkeypatch.setattr(jobs, "send_message", boom)
    db.execute("INSERT INTO settings(key, value) VALUES ('tg_group_chat_id', '-1')")
    with app.app_context():
        from app import notify
        notify.enqueue(db, "group", "x")
        jobs.flush_outbox(db, "TOKEN", app.config["LOG_DIR"])
    row = db.execute("SELECT * FROM outbox").fetchone()
    assert row["sent_at"] is None and row["attempts"] == 1 and row["last_error"] == "502"


def test_link_master_via_start_code(app, db):
    with app.app_context():
        code = new_link_code(db, "user", app.ids["master1"])
        upd = {"message": {"text": f"/start {code}", "chat": {"id": 4242, "type": "private"}}}
        assert jobs.handle_update(db, upd) == "user"
        assert jobs.handle_update(db, upd) == "bad_code"       # код одноразовый
    assert db.execute("SELECT telegram_chat_id FROM users WHERE id = ?", (app.ids["master1"],)).fetchone()[0] == "4242"


def test_link_code_expires(app, db):
    with app.app_context():
        code = new_link_code(db, "user", app.ids["master1"])
        db.execute("UPDATE tg_link_codes SET created_at = ?", (to_db(datetime.now(UTC) - timedelta(hours=2)),))
        assert jobs.handle_update(db, {"message": {"text": f"/start {code}", "chat": {"id": 1, "type": "private"}}}) == "bad_code"


def test_link_group(app, db):
    with app.app_context():
        code = new_link_code(db, "group")
        upd = {"message": {"text": f"/link@ChistoBot {code}", "chat": {"id": -100777, "type": "supergroup", "title": "Manager"}}}
        assert jobs.handle_update(db, upd) == "group"
        assert setting(db, "tg_group_chat_id") == "-100777" and setting(db, "tg_group_title") == "Manager"


def test_button_url_ok():
    from app.telegram import button_url_ok
    assert button_url_ok("http://127.0.0.1:5000/leads/1")
    assert button_url_ok("http://192.168.1.20:5000/leads/1")
    assert button_url_ok("https://crm.example.de/leads/1")
    assert not button_url_ok("http://localhost:5000/leads/1")
    assert not button_url_ok("http://crm-pc:5000/leads/1")
    assert not button_url_ok("http://printer.local/x")
