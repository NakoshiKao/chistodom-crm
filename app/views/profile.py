"""Профиль: смена пароля, вход в два шага, подключение Telegram для личных уведомлений."""
from flask import Blueprint, current_app, g, redirect, render_template, request, session, url_for
from markupsafe import Markup

from app import settings_store as S
from app.auth import check_password, flash_t, hash_password, password_ok, password_version, require
from app.db import get_db
from app.domain import totp
from app.i18n import translate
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


# ---------- вход в два шага ----------

@bp.route("/profile/2fa", methods=["GET", "POST"])
@require()
def tfa_setup():
    """Шаг 1: QR-код с новым ключом. Ключ сохраняется в базе, только когда введён верный код."""
    if g.user["totp_secret"]:
        return redirect(url_for("profile.index") + "#tfa")
    secret = session.get("tfa_setup") or totp.new_secret()
    session["tfa_setup"] = secret
    if request.method == "POST":
        step = totp.verify(secret, request.form.get("code", ""))
        if step is None:
            flash_t("auth.bad_code", "error")
        else:
            get_db().execute("UPDATE users SET totp_secret = ?, totp_last_step = ? WHERE id = ?",
                             (secret, step, g.user["id"]))
            session.pop("tfa_setup", None)
            flash_t("tfa.enabled")
            return redirect(url_for("profile.index") + "#tfa")
    issuer = translate("app.company", "de")
    uri = totp.provisioning_uri(secret, g.user["email"], issuer)
    return render_template("profile_2fa.html", qr=Markup(totp.qr_svg(uri)), secret=totp.pretty_secret(secret))


@bp.route("/profile/2fa/off", methods=["POST"])
@require()
def tfa_off():
    user = g.user
    if not user["totp_secret"]:
        return redirect(url_for("profile.index"))
    if not check_password(request.form.get("current", ""), user["password_hash"]):
        flash_t("err.wrong_password", "error")
    elif totp.verify(user["totp_secret"], request.form.get("code", ""), user["totp_last_step"]) is None:
        flash_t("auth.bad_code", "error")
    else:
        get_db().execute("UPDATE users SET totp_secret = NULL, totp_last_step = NULL WHERE id = ?", (user["id"],))
        flash_t("tfa.disabled")
    return redirect(url_for("profile.index") + "#tfa")
