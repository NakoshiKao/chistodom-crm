"""Фоновые задачи: напоминания, сводки 18:00 / 9:00, отправка очереди, привязка Telegram."""
import json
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
    monkeypatch.setattr(jobs, "send_message", lambda token, chat, text, bt, bu, markup=None: sent.append((chat, text, bu)))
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


def _my(chat_id, lang="de", arg=""):
    return {"message": {"text": f"/my {arg}".strip(), "chat": {"id": chat_id, "type": "private"},
                        "from": {"id": chat_id, "language_code": lang}}}


def _markup(row):
    return json.loads(row["reply_markup"]) if row["reply_markup"] else None


def _week_setup(app, db, manager, monkeypatch):
    db.execute("UPDATE users SET telegram_chat_id = '111' WHERE id = ?", (app.ids["master1"],))
    ids = {
        "today": make_lead(app, db),
        "tomorrow": make_lead(app, db, phone="+4917611111111", name="Otto Morgen"),
        "in5days": make_lead(app, db, phone="+4917633333333", name="Paula Später"),
        "in9days": make_lead(app, db, phone="+4917644444444", name="Zu Spät"),
        "other": make_lead(app, db, phone="+4917622222222", name="Fremd"),
    }
    schedule(manager, app, ids["today"], master="master1", date="2026-12-10", time="09:30")
    schedule(manager, app, ids["tomorrow"], master="master1", date="2026-12-11", time="14:00")
    schedule(manager, app, ids["in5days"], master="master1", date="2026-12-15", time="11:00")
    schedule(manager, app, ids["in9days"], master="master1", date="2026-12-19", time="11:00")
    schedule(manager, app, ids["other"], master="master2", date="2026-12-10", time="09:30")
    db.execute("DELETE FROM outbox")
    monkeypatch.setattr(jobs, "today_local", lambda: date(2026, 12, 10))
    return ids


def test_my_command_today_with_route_buttons(app, db, manager, monkeypatch):
    ids = _week_setup(app, db, manager, monkeypatch)
    with app.app_context():
        assert jobs.handle_update(db, _my(111)) == "my"
    row = db.execute("SELECT target, text, reply_markup FROM outbox").fetchone()
    assert row["target"] == "chat:111"
    assert f"#{ids['today']}" in row["text"] and f"#{ids['tomorrow']}" not in row["text"]
    assert f"#{ids['other']}" not in row["text"]                              # чужие выезды не показываем
    kb = _markup(row)["inline_keyboard"]
    route, card = kb[0]
    assert "09:30" in route["text"] and route["url"].startswith("https://www.google.com/maps/dir/?api=1&destination=")
    assert "Am+Wall+1" in route["url"] and "Bremen" in route["url"]
    assert card["url"].endswith(f"/my/lead/{ids['today']}")
    periods = kb[-1]
    assert [b["callback_data"] for b in periods] == ["my:today", "my:tomorrow", "my:week"]
    assert periods[0]["text"].startswith("▸")                                 # выбранный период отмечен


def test_my_command_week(app, db, manager, monkeypatch):
    ids = _week_setup(app, db, manager, monkeypatch)
    with app.app_context():
        jobs.handle_update(db, _my(111, arg="week"))
    row = db.execute("SELECT text, reply_markup FROM outbox").fetchone()
    text = row["text"]
    assert text.index(f"#{ids['today']}") < text.index(f"#{ids['tomorrow']}") < text.index(f"#{ids['in5days']}")
    assert f"#{ids['in9days']}" not in text                                    # за пределами 7 дней
    assert "Di, 15.12." in text                                                # заголовок дня
    kb = _markup(row)["inline_keyboard"]
    assert len(kb) == 3 + 1                                                    # 3 выезда + строка периодов
    assert kb[2][0]["text"].startswith("🗺 Di 11:00")


def test_period_button_edits_message(app, db, manager, monkeypatch):
    ids = _week_setup(app, db, manager, monkeypatch)
    calls = []
    monkeypatch.setattr(jobs, "edit_message", lambda token, chat, mid, text, markup=None: calls.append((chat, mid, text, markup)))
    monkeypatch.setattr(jobs, "call", lambda token, method, payload=None, **kw: calls.append((method, payload)))
    cq = {"id": "cb1", "data": "my:tomorrow", "message": {"message_id": 77, "chat": {"id": 111, "type": "private"}}}
    with app.app_context():
        assert jobs.handle_update(db, {"callback_query": cq}, "T") == "my_edit"
    chat, mid, text, markup = calls[0]
    assert (chat, mid) == (111, 77) and f"#{ids['tomorrow']}" in text and f"#{ids['today']}" not in text
    assert markup["inline_keyboard"][-1][1]["text"].startswith("▸")
    assert ("answerCallbackQuery", {"callback_query_id": "cb1"}) in calls


def test_period_button_from_stranger_only_answered(app, db, monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "edit_message", lambda *a, **k: calls.append("edit"))
    monkeypatch.setattr(jobs, "call", lambda token, method, payload=None, **kw: calls.append(method))
    cq = {"id": "cb2", "data": "my:week", "message": {"message_id": 5, "chat": {"id": 999, "type": "private"}}}
    with app.app_context():
        assert jobs.handle_update(db, {"callback_query": cq}, "T") is None
    assert calls == ["answerCallbackQuery"]


def test_my_command_direct_send_with_token(app, db, manager, monkeypatch):
    _week_setup(app, db, manager, monkeypatch)
    sent = []
    monkeypatch.setattr(jobs, "send_message", lambda token, chat, text, *a, reply_markup=None: sent.append((chat, reply_markup)))
    with app.app_context():
        jobs.handle_update(db, _my(111), "T")
    assert sent and sent[0][0] == 111 and sent[0][1]["inline_keyboard"]
    assert db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0        # не через очередь


def test_my_command_empty_days(app, db, monkeypatch):
    db.execute("UPDATE users SET telegram_chat_id = '111' WHERE id = ?", (app.ids["master1"],))
    monkeypatch.setattr(jobs, "today_local", lambda: date(2026, 12, 10))
    with app.app_context():
        jobs.handle_update(db, _my(111, arg="week"))
    row = db.execute("SELECT text, reply_markup FROM outbox").fetchone()
    assert "keine Einsätze" in row["text"] and len(_markup(row)["inline_keyboard"]) == 1


def test_my_command_unknown_chat_and_manager(app, db):
    db.execute("UPDATE users SET telegram_chat_id = '333' WHERE id = ?", (app.ids["manager"],))
    with app.app_context():
        assert jobs.handle_update(db, _my(999, lang="ru")) is None             # не привязан — приветствие
        assert jobs.handle_update(db, _my(333)) is None                        # менеджер — подсказка
    rows = db.execute("SELECT target, text FROM outbox ORDER BY id").fetchall()
    assert rows[0]["target"] == "chat:999" and "Профиль" in rows[0]["text"]
    assert rows[1]["target"] == "chat:333" and "/my" in rows[1]["text"]


def test_my_command_ignored_in_group(app, db):
    with app.app_context():
        assert jobs.handle_update(db, {"message": {"text": "/my", "chat": {"id": -5, "type": "group"}}}) is None
    assert db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 0


def test_assigned_and_digest_have_route_buttons(app, db, manager):
    db.execute("UPDATE users SET telegram_chat_id = '111' WHERE id = ?", (app.ids["master1"],))
    lid = make_lead(app, db)
    db.execute("DELETE FROM outbox")
    schedule(manager, app, lid, master="master1", date="2026-12-11", time="09:30")
    row = db.execute("SELECT reply_markup FROM outbox").fetchone()
    route, card = _markup(row)["inline_keyboard"][0]
    assert "google.com/maps" in route["url"] and card["url"].endswith(f"/my/lead/{lid}")
    db.execute("DELETE FROM outbox")
    with app.app_context():
        jobs.master_digest(db, today=date(2026, 12, 10))
    kb = _markup(db.execute("SELECT reply_markup FROM outbox WHERE target = ?", (f"user:{app.ids['master1']}",)).fetchone())
    assert "09:30" in kb["inline_keyboard"][0][0]["text"] and kb["inline_keyboard"][-1][0]["url"].endswith("/my")


def test_send_message_drops_bad_url_buttons(monkeypatch):
    from app import telegram
    sent = {}
    monkeypatch.setattr(telegram, "call", lambda token, method, payload: sent.update(payload))
    telegram.send_message("T", 1, "x", reply_markup={"inline_keyboard": [
        [{"text": "a", "url": "http://localhost:5000/x"}, {"text": "b", "url": "https://maps.example.com"}],
        [{"text": "c", "url": "http://localhost/y"}]]})
    assert sent["reply_markup"] == {"inline_keyboard": [[{"text": "b", "url": "https://maps.example.com"}]]}


def test_set_bot_commands(app, db, monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "call", lambda token, method, payload=None, **kw: calls.append((method, payload)))
    with app.app_context():
        assert jobs.set_bot_commands(db, "T") is True
    langs = [p.get("language_code") for m, p in calls if m == "setMyCommands"]
    assert langs == [None, "de", "ru"]
    ru = next(p for m, p in calls if m == "setMyCommands" and p.get("language_code") == "ru")
    assert ru["commands"][0]["command"] == "my" and "выезды" in ru["commands"][0]["description"]
    assert ("setChatMenuButton", {"menu_button": {"type": "commands"}}) in calls
