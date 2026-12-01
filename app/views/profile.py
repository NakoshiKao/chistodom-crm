"""Профиль: смена пароля, язык, подключение Telegram для личных уведомлений."""
from flask import Blueprint, current_app, g, redirect, render_template, request, session, url_for

from app import settings_store as S
from app.auth import check_password, flash_t, hash_password, password_ok, password_version, require
from app.db import get_db
from app.views.settings import new_link_code

bp = Blueprint("profile", __name__)


@bp.route("/profile")
@require()
def index():
    db = get_db()
    return render_template("profile.html", bot_username=S.get(db, "tg_bot_username"),
                           bot_configured=bool(current_app.config["TELEGRAM_BOT_TOKEN"]),
                           link_code=request.args.get("code"))


@bp.route("/profile/password", methods=["POST"])
@require()
def password():
    db = get_db()
    if not check_password(request.form.get("current", ""), g.user["password_hash"]):
        flash_t("err.wrong_password", "error")
    elif not password_ok(request.form.get("new", "")):
        flash_t("err.password_short", "error")
    elif request.form.get("new") != request.form.get("repeat"):
        flash_t("err.password_mismatch", "error")
    else:
        new_hash = hash_password(request.form["new"])
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, g.user["id"]))
        session["pwv"] = password_version(new_hash)      # текущая сессия остаётся, остальные выходят
        flash_t("msg.password_changed")
    return redirect(url_for("profile.index"))


@bp.route("/profile/telegram", methods=["POST"])
@require()
def telegram():
    db = get_db()
    if request.form.get("action") == "unlink":
        db.execute("UPDATE users SET telegram_chat_id = NULL WHERE id = ?", (g.user["id"],))
        flash_t("msg.saved")
        return redirect(url_for("profile.index"))
    code = new_link_code(db, "user", g.user["id"])
    return redirect(url_for("profile.index", code=code) + "#telegram")
