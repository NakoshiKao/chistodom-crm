"""Настройки владельца: рабочие часы, запас на дорогу, Telegram-группа, код формы для сайта."""
import secrets

from flask import Blueprint, current_app, redirect, render_template, request, url_for

from app import settings_store as S
from app.auth import flash_t, require
from app.db import get_db, transaction
from app.timeutil import now_db, parse_time

bp = Blueprint("settings", __name__)


def new_link_code(conn, purpose: str, user_id: int | None = None) -> str:
    code = secrets.token_urlsafe(12)
    conn.execute("INSERT INTO tg_link_codes(code, purpose, user_id, created_at) VALUES (?, ?, ?, ?)",
                 (code, purpose, user_id, now_db()))
    return code


# Пороги сигналов на доске: допустимые значения
SIGNAL_LIMITS = {
    "sig_new_warn_hours": (1, 72),
    "sig_new_alert_hours": (2, 240),
    "sig_followup_days": (1, 30),
    "sig_payment_days": (1, 60),
    "repeat_after_months": (1, 36),
}


def _signals_ok(sig: dict) -> bool:
    if set(sig) != set(SIGNAL_LIMITS):
        return False
    if any(not lo <= sig[k] <= hi for k, (lo, hi) in SIGNAL_LIMITS.items()):
        return False
    return sig["sig_new_warn_hours"] < sig["sig_new_alert_hours"]


@bp.route("/settings", methods=["GET", "POST"])
@require("admin")
def index():
    db = get_db()
    if request.method == "POST":
        days = sorted({int(d) for d in request.form.getlist("work_days") if d in "1234567" and d})
        start, end = parse_time(request.form.get("work_start")), parse_time(request.form.get("work_end"))
        try:
            buffer_min = int(request.form.get("travel_buffer_min") or 0)
            reminder = int(request.form.get("reminder_min") or 15)
            sig = {k: int(request.form.get(k) or S.DEFAULTS[k]) for k in SIGNAL_LIMITS}
        except ValueError:
            buffer_min, reminder, sig = -1, -1, {}
        if not days or start is None or end is None or start >= end:
            flash_t("err.bad_work_hours", "error")
        elif not 0 <= buffer_min <= 240 or not 5 <= reminder <= 240 or not _signals_ok(sig):
            flash_t("err.bad_number", "error")
        else:
            with transaction(db):
                S.set_(db, "work_days", ",".join(map(str, days)))
                S.set_(db, "work_start", start.strftime("%H:%M"))
                S.set_(db, "work_end", end.strftime("%H:%M"))
                S.set_(db, "travel_buffer_min", buffer_min)
                S.set_(db, "reminder_min", reminder)
                for key, value in sig.items():
                    S.set_(db, key, value)
                S.set_(db, "route_start", " ".join((request.form.get("route_start") or "").split())[:200])
                if request.form.get("tg_group_lang") in ("de", "ru"):
                    S.set_(db, "tg_group_lang", request.form["tg_group_lang"])
            flash_t("msg.saved")
        return redirect(url_for("settings.index"))
    base = current_app.config["BASE_URL"]
    from app import mailer
    from app.logic.invoices import is_placeholder
    return render_template("admin/settings.html", s=S.all_(db), base_url=base, company_placeholder=is_placeholder(db),
                           mail_configured=mailer.configured(), mail_sender=mailer.sender_label(),
                           bot_configured=bool(current_app.config["TELEGRAM_BOT_TOKEN"]),
                           group_code=request.args.get("group_code"))


COMPANY_TEXT = ("co_name", "co_owner", "co_street", "co_city", "co_phone", "co_email", "co_tax_no", "co_vat_id",
                "co_bank", "co_iban", "co_bic")


@bp.route("/settings/company", methods=["POST"])
@require("admin")
def company():
    """Firmendaten и параметры счетов. Уже выставленные счета не меняются — у них свой снимок."""
    db = get_db()
    values = {k: " ".join((request.form.get(k) or "").split())[:120] for k in COMPANY_TEXT}
    try:
        vat = int(request.form.get("inv_vat_rate") or 19)
        days = int(request.form.get("inv_payment_days") or 14)
    except ValueError:
        vat = days = -1
    if not values["co_name"] or not 0 <= vat <= 30 or not 0 <= days <= 90:
        flash_t("err.bad_number" if values["co_name"] else "err.name_required", "error")
        return redirect(url_for("settings.index") + "#company")
    with transaction(db):
        for k, v in values.items():
            S.set_(db, k, v)
        S.set_(db, "inv_small_business", "1" if request.form.get("inv_small_business") else "0")
        S.set_(db, "inv_vat_rate", vat)
        S.set_(db, "inv_payment_days", days)
        S.set_(db, "inv_note", (request.form.get("inv_note") or "").strip()[:500])
    flash_t("msg.saved")
    return redirect(url_for("settings.index") + "#company")


@bp.route("/settings/reviews", methods=["POST"])
@require("admin")
def reviews():
    """Ссылка на отзывы (Google и т. п.) и тексты просьбы. В тексте должен быть {link}."""
    db = get_db()
    url = (request.form.get("review_url") or "").strip()[:300]
    texts = {k: " ".join((request.form.get(k) or "").split())[:700] for k in ("review_text_de", "review_text_ru")}
    if url and not url.startswith("https://"):
        flash_t("review.err_bad_url", "error")
    elif any(t and "{link}" not in t for t in texts.values()):
        flash_t("review.err_no_placeholder", "error")
    else:
        with transaction(db):
            S.set_(db, "review_url", url)
            for k, v in texts.items():
                S.set_(db, k, v or S.DEFAULTS[k])
        flash_t("msg.saved")
    return redirect(url_for("settings.index") + "#reviews")


@bp.route("/settings/mail", methods=["POST"])
@require("admin")
def mail():
    """Включить письма клиентам и отправить себе тестовое письмо."""
    from flask import flash, g

    from app import client_mail, mailer
    from app.views.common import tr
    db = get_db()
    if not mailer.configured():
        flash_t("mail.status_missing", "error")
        return redirect(url_for("settings.index") + "#mail")
    if request.form.get("action") == "test":
        with transaction(db):
            mail_id = client_mail.test(db, g.user["email"], g.lang, g.user["id"])
        sent = mailer.send_pending(db, only_id=mail_id) if mail_id else 0
        if sent:
            flash_t("mail.test_sent", email=g.user["email"])
        else:
            row = db.execute("SELECT last_error FROM email_outbox WHERE id = ?", (mail_id or 0,)).fetchone()
            flash({"text": tr("mail.test_failed", error=(row["last_error"] if row else "") or "—")}, "error")
        return redirect(url_for("settings.index") + "#mail")
    S.set_(db, "mail_enabled", "1" if request.form.get("mail_enabled") else "0")
    flash_t("msg.saved")
    return redirect(url_for("settings.index") + "#mail")


@bp.route("/settings/telegram-group", methods=["POST"])
@require("admin")
def telegram_group():
    db = get_db()
    if request.form.get("action") == "unlink":
        S.set_(db, "tg_group_chat_id", "")
        S.set_(db, "tg_group_title", "")
        flash_t("msg.saved")
        return redirect(url_for("settings.index"))
    code = new_link_code(db, "group")
    return redirect(url_for("settings.index", group_code=code) + "#telegram")
