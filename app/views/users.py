"""Пользователи: создаёт и меняет только владелец, саморегистрации нет."""
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from app.auth import ROLES, clear_failures, flash_t, hash_password, lock_seconds, password_ok, require
from app.db import get_db
from app.timeutil import now_db

bp = Blueprint("users", __name__)


def _clean(form, new: bool) -> dict:
    name = (form.get("name") or "").strip()[:120]
    email = (form.get("email") or "").strip().lower()[:200]
    role = form.get("role")
    lang = form.get("lang") if form.get("lang") in ("de", "ru") else "de"
    if not name:
        raise ValueError("err.name_required")
    if "@" not in email:
        raise ValueError("err.bad_email")
    if role not in ROLES:
        raise ValueError("err.bad_role")
    data = {"name": name, "email": email, "role": role, "lang": lang}
    password = form.get("password") or ""
    if new or password:
        if not password_ok(password):
            raise ValueError("err.password_short")
        data["password_hash"] = hash_password(password)
    return data


@bp.route("/users", methods=["GET", "POST"])
@require("admin")
def index():
    db = get_db()
    if request.method == "POST":
        try:
            data = _clean(request.form, new=True)
            if db.execute("SELECT id FROM users WHERE email = ?", (data["email"],)).fetchone():
                raise ValueError("err.email_taken")
            data["created_at"] = now_db()
            db.execute(f"INSERT INTO users({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                       tuple(data.values()))
            flash_t("msg.saved")
            return redirect(url_for("users.index"))
        except ValueError as exc:
            flash_t(str(exc), "error")
    rows = db.execute("SELECT * FROM users ORDER BY is_active DESC, role, name").fetchall()
    locked = {r["id"] for r in rows if lock_seconds(db, r["email"], "")}
    return render_template("admin/users.html", rows=rows, roles=ROLES, values=request.form, locked=locked)


@bp.route("/users/<int:user_id>", methods=["POST"])
@require("admin")
def edit(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    try:
        data = _clean(request.form, new=False)
        other = db.execute("SELECT id FROM users WHERE email = ? AND id != ?", (data["email"], user_id)).fetchone()
        if other:
            raise ValueError("err.email_taken")
        data["is_active"] = 1 if request.form.get("is_active") else 0
        if user_id == g.user["id"] and (data["role"] != "admin" or not data["is_active"]):
            raise ValueError("err.cannot_demote_self")
        if user["role"] == "master" and (data["role"] != "master" or not data["is_active"]):
            busy = db.execute("SELECT COUNT(*) FROM leads WHERE master_id = ? AND status = 'scheduled'",
                              (user_id,)).fetchone()[0]
            if busy:
                raise ValueError("err.master_has_jobs")
        if request.form.get("unlink_telegram"):
            data["telegram_chat_id"] = None
        if request.form.get("reset_2fa"):          # сотрудник потерял телефон
            data["totp_secret"] = None
            data["totp_last_step"] = None
        if request.form.get("unlock"):
            clear_failures(db, user["email"])
        cols = ", ".join(f"{k} = ?" for k in data)
        db.execute(f"UPDATE users SET {cols} WHERE id = ?", (*data.values(), user_id))
        flash_t("msg.saved")
    except ValueError as exc:
        flash_t(str(exc), "error")
    return redirect(url_for("users.index"))
