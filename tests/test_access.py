"""Права доступа, вход, сессия, CSRF."""
import time

from app import create_app
from tests.conftest import PW, make_lead
from tests.test_leads import schedule


def test_anonymous_redirected_to_login(app):
    c = app.test_client()
    for url in ("/leads/board", "/leads/1", "/my", "/dashboard"):
        r = c.get(url)
        assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_wrong_password(app):
    r = app.test_client().post("/login", data={"email": "admin@t.de", "password": "wrong-password"})
    assert r.status_code == 200 and "falsch" in r.get_data(as_text=True)


def test_master_sees_only_own_jobs(app, db, manager, master1, master2):
    lid = make_lead(app, db)
    schedule(manager, app, lid, master="master1")
    assert master1.get(f"/my/lead/{lid}").status_code == 200
    # Чужая заявка по ссылке: как будто её нет
    assert master2.get(f"/my/lead/{lid}").status_code == 404
    assert master2.post(f"/my/lead/{lid}/done", data={"amount": "1", "method": "cash"}).status_code == 404
    # Менеджерские страницы мастеру закрыты
    for url in (f"/leads/{lid}", "/leads/board", "/leads", "/clients", "/schedule", "/dashboard"):
        assert master2.get(url).status_code == 403, url
    assert master2.get(f"/photo/{lid}/0").status_code == 404


def test_master_list_shows_only_own(app, db, manager, master1, master2):
    from datetime import timedelta
    from app.timeutil import today_local
    day = today_local().isoformat()
    a = make_lead(app, db, name="Kunde Eins", phone="+491701111111")
    b = make_lead(app, db, name="Kunde Zwei", phone="+491702222222")
    schedule(manager, app, a, master="master1", date=day, time="10:00")
    schedule(manager, app, b, master="master2", date=day, time="10:00")
    page = master1.get("/my").get_data(as_text=True)
    assert "Kunde Eins" in page and "Kunde Zwei" not in page
    assert "google.com/maps/dir/?api=1&amp;destination=Am+Wall+1" in page


def test_manager_cannot_admin(manager):
    for url in ("/dashboard", "/services", "/users", "/settings", "/import", "/dashboard/export.csv"):
        assert manager.get(url).status_code == 403, url


def test_no_self_registration(app):
    assert app.test_client().get("/register").status_code == 404


def test_inactive_user_logged_out(app, db, manager):
    db.execute("UPDATE users SET is_active = 0 WHERE email = 'manager@t.de'")
    assert manager.get("/leads/board").status_code == 302


def test_session_expires_after_12h_idle(app, manager):
    with manager.session_transaction() as s:
        s["seen"] = int(time.time()) - 12 * 3600 - 5
    assert manager.get("/leads/board").status_code == 302


def test_password_change_logs_out_other_sessions(app):
    from tests.conftest import login
    a = login(app.test_client(), "manager@t.de")
    b = login(app.test_client(), "manager@t.de")
    r = a.post("/profile/password", data={"current": PW, "new": "new-pass-456", "repeat": "new-pass-456"})
    assert r.status_code == 302
    assert a.get("/leads/board").status_code == 200
    assert b.get("/leads/board").status_code == 302


def test_csrf_enforced(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "SECRET_KEY": "x", "TESTING": True})
    from app.auth import create_user
    from app.db import connect
    conn = connect(app.config["DATABASE"])
    create_user(conn, "A", "a@t.de", PW, "admin")
    conn.close()
    c = app.test_client()
    assert c.post("/login", data={"email": "a@t.de", "password": PW}).status_code == 400
    # Публичная форма CSRF-cookie не требует (работает в iframe), у неё свой токен
    assert c.post("/anfrage", data={}).status_code == 400


def test_security_headers(app, admin):
    r = admin.get("/leads/board")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    r = app.test_client().get("/anfrage?embed=1")
    assert "X-Frame-Options" not in r.headers
    assert "frame-ancestors *" in r.headers["Content-Security-Policy"]


def test_open_redirect_blocked(app):
    c = app.test_client()
    r = c.post("/login?next=//evil.example/x", data={"email": "admin@t.de", "password": PW})
    assert r.headers["Location"] in ("/leads/board", "http://localhost/leads/board")


def test_master_period_tabs(app, db, manager, master1):
    from datetime import timedelta
    from app.timeutil import today_local
    today = today_local()
    near = make_lead(app, db, name="Kunde Morgen", phone="+491703333333")
    far = make_lead(app, db, name="Kunde Woche", phone="+491704444444")
    schedule(manager, app, near, master="master1", date=(today + timedelta(days=1)).isoformat(), time="10:00")
    schedule(manager, app, far, master="master1", date=(today + timedelta(days=5)).isoformat(), time="10:00")
    today_page = master1.get("/my").get_data(as_text=True)
    assert "Kunde Morgen" not in today_page and "Kunde Woche" not in today_page
    tomorrow = master1.get("/my?period=tomorrow").get_data(as_text=True)
    assert "Kunde Morgen" in tomorrow and "Kunde Woche" not in tomorrow
    week = master1.get("/my?period=week").get_data(as_text=True)
    assert "Kunde Morgen" in week and "Kunde Woche" in week
    assert master1.get("/my?period=year").status_code == 200          # неизвестный период — как «сегодня»
