"""Вход, выход, роли. Сессия истекает через 12 часов бездействия.

Защита входа: после 5 неудачных попыток для одного email вход закрыт на 15 минут (с одного IP —
после 20 попыток по любым email). Если включён вход в два шага, после пароля спрашивается код из приложения."""
import hashlib
import math
import time
from datetime import timedelta
from functools import wraps

import bcrypt
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for

from app.db import get_db
from app.domain import totp
from app.i18n import LANGS
from app.timeutil import from_db, now_db, now_utc

bp = Blueprint("auth", __name__)

ROLES = ("admin", "manager", "master")
STAFF = ("admin", "manager")
BCRYPT_ROUNDS = 12          # тесты уменьшают, чтобы не ждать
# Пустой хэш для сравнения, когда пользователя нет: время ответа не выдаёт, есть ли такой email
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def check_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def password_version(password_hash: str) -> str:
    """Метка версии пароля в сессии: после смены пароля старые сессии перестают работать."""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def password_ok(password: str) -> bool:
    return len(password or "") >= 8


def create_user(conn, name, email, password, role, lang="de") -> int:
    if role not in ROLES:
        raise ValueError("bad role")
    cur = conn.execute(
        "INSERT INTO users(name, email, password_hash, role, lang, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (name.strip(), email.strip().lower(), hash_password(password), role, lang, now_db()),
    )
    return cur.lastrowid


def load_user():
    """before_request: достаём пользователя из сессии и проверяем бездействие."""
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    now = int(time.time())
    seen = session.get("seen", 0)
    if now - seen > current_app.config["SESSION_IDLE_SECONDS"]:
        session.clear()
        return
    user = get_db().execute("SELECT * FROM users WHERE id = ? AND is_active = 1", (uid,)).fetchone()
    if user is None or session.get("pwv") != password_version(user["password_hash"]):
        session.clear()          # пользователь отключён или сменил пароль
        return
    g.user = user
    if now - seen > 60:
        session["seen"] = now


def require(*roles):
    """Доступ только вошедшим; если роли указаны — только им."""
    def deco(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.get("user") is None:
                return redirect(url_for("auth.login", next=request.full_path))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return deco


def home_url(user) -> str:
    if user["role"] == "master":
        return url_for("master.my")
    return url_for("leads.board")


def safe_next(target: str | None) -> str | None:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None


# ---------- блокировка после неудачных попыток ----------

def _client_ip() -> str:
    return request.remote_addr or "?"


def _locked_for(db, column: str, value: str, limit: int) -> int:
    """Секунд до конца блокировки (0 — не заблокировано). Блокировка: limit неудач подряд
    в пределах окна; держится окно минут с последней неудачи."""
    minutes = current_app.config["LOGIN_LOCK_MIN"]
    rows = db.execute(f"SELECT created_at FROM login_failures WHERE {column} = ? ORDER BY id DESC LIMIT ?",
                      (value, limit)).fetchall()
    if len(rows) < limit:
        return 0
    newest, oldest = from_db(rows[0]["created_at"]), from_db(rows[-1]["created_at"])
    window = timedelta(minutes=minutes)
    if newest - oldest > window:
        return 0
    left = (newest + window - now_utc()).total_seconds()
    return max(0, math.ceil(left))


def lock_seconds(db, email: str, ip: str) -> int:
    cfg = current_app.config
    return max(_locked_for(db, "email", email, cfg["LOGIN_MAX_FAILS"]),
               _locked_for(db, "ip", ip, cfg["LOGIN_IP_MAX_FAILS"]))


def _fail(db, email: str, ip: str) -> None:
    db.execute("INSERT INTO login_failures(email, ip, created_at) VALUES (?, ?, ?)", (email, ip, now_db()))


def clear_failures(db, email: str) -> None:
    db.execute("DELETE FROM login_failures WHERE email = ?", (email,))


def _locked_error(seconds: int) -> dict:
    return {"key": "auth.locked", "min": max(1, math.ceil(seconds / 60))}


def _start_session(user, next_url):
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["seen"] = int(time.time())
    session["pwv"] = password_version(user["password_hash"])
    session["lang"] = user["lang"]
    clear_failures(get_db(), user["email"])
    return redirect(safe_next(next_url) or home_url(user))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_url(g.user))
    error = None
    status = 200
    if request.method == "POST":
        db = get_db()
        email = request.form.get("email", "").strip().lower()[:200]
        password = request.form.get("password", "")
        ip = _client_ip()
        locked = lock_seconds(db, email, ip)
        if locked:
            error, status = _locked_error(locked), 429
        else:
            user = db.execute("SELECT * FROM users WHERE email = ? AND is_active = 1", (email,)).fetchone()
            if user and check_password(password, user["password_hash"]):
                if not user["totp_secret"]:
                    return _start_session(user, request.args.get("next"))
                lang = session.get("lang")
                session.clear()
                session["tfa_uid"] = user["id"]
                session["tfa_at"] = int(time.time())
                session["tfa_next"] = safe_next(request.args.get("next"))
                if lang:
                    session["lang"] = lang
                return redirect(url_for("auth.login_code"))
            if not user:
                check_password(password, _DUMMY_HASH)
            _fail(db, email, ip)
            error = {"key": "auth.bad_login"}
            locked = lock_seconds(db, email, ip)
            if locked:
                error, status = _locked_error(locked), 429
    return render_template("login.html", error=error, email=request.form.get("email", "")), status


@bp.route("/login/code", methods=["GET", "POST"])
def login_code():
    """Второй шаг входа: 6 цифр из приложения. На ввод — 5 минут после пароля."""
    uid, started = session.get("tfa_uid"), session.get("tfa_at", 0)
    if not uid or time.time() - started > current_app.config["LOGIN_CODE_SECONDS"]:
        session.pop("tfa_uid", None)
        if uid:
            flash_t("auth.code_expired", "error")
        return redirect(url_for("auth.login"))
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ? AND is_active = 1", (uid,)).fetchone()
    if user is None or not user["totp_secret"]:
        session.clear()
        return redirect(url_for("auth.login"))
    error, status = None, 200
    if request.method == "POST":
        ip = _client_ip()
        locked = lock_seconds(db, user["email"], ip)
        if locked:
            error, status = _locked_error(locked), 429
        else:
            step = totp.verify(user["totp_secret"], request.form.get("code", ""), user["totp_last_step"])
            if step is not None:
                db.execute("UPDATE users SET totp_last_step = ? WHERE id = ?", (step, user["id"]))
                return _start_session(user, session.get("tfa_next"))
            _fail(db, user["email"], ip)
            error = {"key": "auth.bad_code"}
            locked = lock_seconds(db, user["email"], ip)
            if locked:
                session.clear()
                flash_t("auth.locked", "error", min=max(1, math.ceil(locked / 60)))
                return redirect(url_for("auth.login"))
    return render_template("login_code.html", error=error), status


@bp.route("/logout", methods=["POST"])
def logout():
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang
    return redirect(url_for("auth.login"))


@bp.route("/lang/<code>", methods=["POST"])
def set_lang(code):
    if code not in LANGS:
        abort(404)
    session["lang"] = code
    if g.user:
        db = get_db()
        db.execute("UPDATE users SET lang = ? WHERE id = ?", (code, g.user["id"]))
    return redirect(safe_next(request.form.get("next")) or url_for("main.index"))


def flash_t(key: str, category: str = "ok", **kwargs):
    """Флеш-сообщение по ключу перевода (переводится при показе)."""
    flash({"key": key, "kw": kwargs}, category)
