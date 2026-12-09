"""Просьба об отзыве: кнопка WhatsApp в заявке (с отметкой, кого уже просили) и список «кого попросить»."""
from datetime import timedelta

from flask import Blueprint, flash, g, jsonify, redirect, render_template, url_for

from app.auth import STAFF, flash_t, require
from app.db import get_db, transaction
from app.logic import reviews as R
from app.timeutil import now_utc, to_db
from app.views.common import form_data, tr, wants_json

bp = Blueprint("reviews", __name__)


@bp.route("/leads/<int:lead_id>/review", methods=["POST"])
@require(*STAFF)
def ask(lead_id):
    """Отметить просьбу. WhatsApp открывает обычная ссылка wa.me, а сюда страница присылает JSON
    (редирект формы на wa.me запретил бы CSP form-action 'self'). «Уже попросили» — обычная форма."""
    data = form_data()
    channel = data.get("channel", "other")
    back = data.get("back") == "list"
    db = get_db()
    try:
        with transaction(db):
            R.record(db, lead_id, channel, g.user["id"])
    except R.ReviewError as exc:
        if wants_json():
            return jsonify({"ok": False, "message": tr("review.err_" + exc.code)}), 400
        flash({"text": tr("review.err_" + exc.code)}, "error")
        return redirect(url_for("reviews.index") if back else url_for("leads.detail", lead_id=lead_id) + "#review")
    if wants_json():
        return jsonify({"ok": True})
    flash_t("review.marked")
    return redirect(url_for("reviews.index") if back else url_for("leads.detail", lead_id=lead_id) + "#review")


@bp.route("/leads/reviews")
@require(*STAFF)
def index():
    db = get_db()
    since = to_db(now_utc() - timedelta(days=R.LIST_DAYS))
    rows = R.to_ask(db, since)
    links = {r["id"]: R.whatsapp_link(db, r["id"]) for r in rows}
    from app import settings_store as S
    return render_template("leads/reviews.html", rows=rows, links=links, days=R.LIST_DAYS,
                           has_link=bool(S.get(db, "review_url").strip()))
