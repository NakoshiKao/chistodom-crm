"""Защита входа: блокировка после 5 ошибок на 15 минут и вход в два шага (TOTP)."""
import base64
import time

from app.domain import totp
from tests.conftest import PW, login

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()


def post_login(client, email, password):
    return client.post("/login", data={"email": email, "password": password})


def age_failures(db, minutes):
    db.execute(f"UPDATE login_failures SET created_at = datetime(created_at, '-{minutes} minutes')")


# ---------- коды ----------

def test_totp_matches_rfc6238_vectors():
    # RFC 6238, приложение B (SHA1), последние 6 цифр
    assert totp.code_at(RFC_SECRET, 59 // 30) == "287082"
    assert totp.code_at(RFC_SECRET, 1111111109 // 30) == "081804"
    assert totp.code_at(RFC_SECRET, 1234567890 // 30) == "005924"


def test_verify_allows_small_drift_and_blocks_replay():
    secret = totp.new_secret()
    now = 1_800_000_000
    step = totp.current_step(now)
    prev = totp.code_at(secret, step - 1)
    assert totp.verify(secret, prev, now=now) == step - 1
    assert totp.verify(secret, totp.code_at(secret, step - 2), now=now) is None
    assert totp.verify(secret, prev, last_step=step - 1, now=now) is None          # тот же код второй раз
    assert totp.verify(secret, " " + totp.code_at(secret, step)[:3] + " " + totp.code_at(secret, step)[3:], now=now) == step
    assert totp.verify(secret, "12345", now=now) is None


def test_qr_is_inline_svg():
    svg = totp.qr_svg(totp.provisioning_uri(totp.new_secret(), "a@t.de", "ChistoDom"))
    assert svg.startswith("<svg") and "<path" in svg and "<script" not in svg


# ---------- блокировка ----------

def test_five_failures_lock_even_correct_password(app, db):
    c = app.test_client()
    for _ in range(4):
        assert post_login(c, "manager@t.de", "wrong-pass").status_code == 200
    r = post_login(c, "manager@t.de", "wrong-pass")
    assert r.status_code == 429 and "Zu viele Fehlversuche" in r.get_data(as_text=True)
    r = post_login(c, "manager@t.de", PW)
    assert r.status_code == 429 and "15 Min." in r.get_data(as_text=True)
    # другой пользователь с того же IP не затронут
    assert post_login(app.test_client(), "admin@t.de", PW).status_code == 302
    # через 15 минут снова можно, и удачный вход стирает счётчик
    age_failures(db, 16)
    assert post_login(c, "manager@t.de", PW).status_code == 302
    assert db.execute("SELECT COUNT(*) FROM login_failures WHERE email = 'manager@t.de'").fetchone()[0] == 0


def test_failures_spread_over_time_do_not_lock(app, db):
    c = app.test_client()
    for _ in range(4):
        post_login(c, "manager@t.de", "wrong-pass")
    age_failures(db, 20)
    assert post_login(c, "manager@t.de", "wrong-pass").status_code == 200     # 5-я, но первые 4 давно
    assert post_login(c, "manager@t.de", PW).status_code == 302


def test_unknown_email_is_locked_the_same_way(app):
    c = app.test_client()
    codes = [post_login(c, "nobody@t.de", "x" * 8).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 200, 429]


def test_ip_limit_across_many_emails(app):
    app.config["LOGIN_IP_MAX_FAILS"] = 6
    c = app.test_client()
    for i in range(6):
        post_login(c, f"guess{i}@t.de", "wrong-pass")
    assert post_login(c, "admin@t.de", PW).status_code == 429


def test_admin_sees_and_lifts_lock(app, db, admin):
    for _ in range(5):
        post_login(app.test_client(), "m1@t.de", "wrong-pass")
    html = admin.get("/users").get_data(as_text=True)
    assert "gesperrt" in html and 'name="unlock"' in html
    u = db.execute("SELECT * FROM users WHERE email = 'm1@t.de'").fetchone()
    admin.post(f"/users/{u['id']}", data={"name": u["name"], "email": u["email"], "role": "master",
                                         "lang": "de", "is_active": "1", "unlock": "1"})
    assert post_login(app.test_client(), "m1@t.de", PW).status_code == 302


# ---------- вход в два шага ----------

def enable_2fa(client):
    assert client.get("/profile/2fa").status_code == 200
    with client.session_transaction() as s:
        secret = s["tfa_setup"]
    r = client.post("/profile/2fa", data={"code": totp.code_at(secret, totp.current_step())})
    assert r.status_code == 302
    return secret


def test_setup_needs_valid_code(app, db, manager):
    page = manager.get("/profile/2fa").get_data(as_text=True)
    assert "<svg" in page and "Authenticator" in page
    r = manager.post("/profile/2fa", data={"code": "000000"}, follow_redirects=True)
    assert "falsch" in r.get_data(as_text=True)
    assert db.execute("SELECT totp_secret FROM users WHERE email = 'manager@t.de'").fetchone()[0] is None


def test_login_with_code(app, db, manager):
    secret = enable_2fa(manager)
    assert db.execute("SELECT totp_secret FROM users WHERE email = 'manager@t.de'").fetchone()[0] == secret
    assert "eingeschaltet" in manager.get("/profile").get_data(as_text=True)

    c = app.test_client()
    r = post_login(c, "manager@t.de", PW)
    assert r.status_code == 302 and r.headers["Location"].endswith("/login/code")
    assert c.get("/leads/board").status_code == 302                      # без кода ещё не вошёл
    bad = c.post("/login/code", data={"code": "000000"})
    assert bad.status_code == 200 and "falsch" in bad.get_data(as_text=True)
    # код уже использованного шага (при включении) не подходит; ждём следующий шаг не нужно —
    # подставляем последний принятый шаг в прошлое
    db.execute("UPDATE users SET totp_last_step = ? WHERE email = 'manager@t.de'", (totp.current_step() - 5,))
    ok = c.post("/login/code", data={"code": totp.code_at(secret, totp.current_step())})
    assert ok.status_code == 302 and ok.headers["Location"].endswith("/leads/board")
    assert c.get("/leads/board").status_code == 200

    # тот же код второй раз не принимается
    c2 = app.test_client()
    post_login(c2, "manager@t.de", PW)
    assert c2.post("/login/code", data={"code": totp.code_at(secret, totp.current_step())}).status_code == 200


def test_wrong_codes_count_towards_lock(app, db, manager):
    enable_2fa(manager)
    c = app.test_client()
    post_login(c, "manager@t.de", PW)
    for _ in range(4):
        assert c.post("/login/code", data={"code": "000000"}).status_code == 200
    r = c.post("/login/code", data={"code": "000000"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
    assert post_login(app.test_client(), "manager@t.de", PW).status_code == 429


def test_code_step_expires(app, manager):
    enable_2fa(manager)
    c = app.test_client()
    post_login(c, "manager@t.de", PW)
    with c.session_transaction() as s:
        s["tfa_at"] = int(time.time()) - 301
    r = c.get("/login/code")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")


def test_disable_needs_password_and_code(app, db, manager):
    secret = enable_2fa(manager)
    db.execute("UPDATE users SET totp_last_step = ? WHERE email = 'manager@t.de'", (totp.current_step() - 5,))
    code = totp.code_at(secret, totp.current_step())
    manager.post("/profile/2fa/off", data={"current": "wrong-pass", "code": code})
    assert db.execute("SELECT totp_secret FROM users WHERE email = 'manager@t.de'").fetchone()[0]
    manager.post("/profile/2fa/off", data={"current": PW, "code": code})
    assert db.execute("SELECT totp_secret FROM users WHERE email = 'manager@t.de'").fetchone()[0] is None


def test_admin_resets_2fa_and_cli(app, db, admin, manager):
    enable_2fa(manager)
    u = db.execute("SELECT * FROM users WHERE email = 'manager@t.de'").fetchone()
    assert "2FA ✓" in admin.get("/users").get_data(as_text=True)
    admin.post(f"/users/{u['id']}", data={"name": u["name"], "email": u["email"], "role": "manager",
                                         "lang": "de", "is_active": "1", "reset_2fa": "1"})
    assert db.execute("SELECT totp_secret FROM users WHERE id = ?", (u["id"],)).fetchone()[0] is None
    assert login(app.test_client(), "manager@t.de")          # снова только пароль

    enable_2fa(admin)
    result = app.test_cli_runner().invoke(args=["reset-2fa", "ADMIN@t.de"])
    assert result.exit_code == 0 and "OK" in result.output
    assert db.execute("SELECT totp_secret FROM users WHERE email = 'admin@t.de'").fetchone()[0] is None
    assert app.test_cli_runner().invoke(args=["reset-2fa", "nobody@t.de"]).exit_code != 0


def test_cleanup_removes_old_failures(app, db, tmp_path):
    from app import jobs
    post_login(app.test_client(), "x@t.de", "wrong-pass")
    age_failures(db, 2 * 24 * 60)
    jobs.flush_outbox(db, "", tmp_path)
    assert db.execute("SELECT COUNT(*) FROM login_failures").fetchone()[0] == 0
