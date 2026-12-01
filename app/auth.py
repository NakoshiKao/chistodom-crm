"""Вход, выход, роли. Сессия истекает через 12 часов бездействия."""
import hashlib
import time
from functools import wraps

import bcrypt
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, session, url_for)

from app.db import get_db
from app.i18n import LANGS
from app.timeutil import now_db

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


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_url(g.user))
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE email = ? AND is_active = 1", (email,)).fetchone()
        if user and check_password(password, user["password_hash"]):
            session.clear()
            session.permanent = True
            session["uid"] = user["id"]
            session["seen"] = int(time.time())
            session["pwv"] = password_version(user["password_hash"])
            session["lang"] = user["lang"]
            return redirect(safe_next(request.args.get("next")) or home_url(user))
        check_password(password, _DUMMY_HASH)
        error = "auth.bad_login"
    return render_template("login.html", error=error, email=request.form.get("email", ""))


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
