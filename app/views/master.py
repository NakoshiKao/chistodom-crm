"""Экран мастера: только свои выезды (сегодня / завтра / неделя), отметка «Выполнена»."""
import json
from datetime import timedelta

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from app import settings_store as S
from app.auth import flash_t, require
from app.db import get_db
from app.domain.maps import day_route, maps_url
from app.logic import leads as L
from app.logic import photos as P
from app.logic.leads import LeadError
from app.messages import PERIODS, WEEK_DAYS
from app.timeutil import local, range_utc, today_local
from app.views.common import fail

bp = Blueprint("master", __name__)




def _own_lead(lead_id):
    lead = L.get_lead(get_db(), lead_id)
    if lead is None or lead["master_id"] != g.user["id"] or lead["status"] not in ("scheduled", "done", "paid"):
        abort(404)       # чужая заявка выглядит как несуществующая
    return lead


@bp.route("/my")
@require("master")
def my():
    db = get_db()
    today = today_local()
    period = request.args.get("period", "today")
    if period not in PERIODS:
        period = "today"
    if period == "week":
        span = [today + timedelta(days=i) for i in range(WEEK_DAYS)]
    else:
        span = [today + timedelta(days=1 if period == "tomorrow" else 0)]
    days = []
    origin = S.get(db, "route_start")
    for day in span:
        start, end = range_utc(day, day)
        rows = db.execute(
            "SELECT l.*, c.name AS client_name, c.phone AS client_phone FROM leads l "
            "JOIN clients c ON c.id = l.client_id WHERE l.master_id = ? AND l.status IN ('scheduled', 'done', 'paid') "
            "AND l.scheduled_at >= ? AND l.scheduled_at < ? ORDER BY l.scheduled_at",
            (g.user["id"], start, end)).fetchall()
        if rows or period != "week":            # в недельном виде пустые дни не показываем
            route = day_route([r for r in rows if r["status"] == "scheduled"], origin)
            days.append({"day": day, "rows": rows, "route": route})
    ids = [r["id"] for d in days for r in d["rows"]]
    return render_template("master/my.html", days=days, today=today, summary=L.services_summary(db, ids),
                           period=period, periods=PERIODS,
                           maps_url=maps_url, local=local, timedelta=timedelta)


@bp.route("/my/lead/<int:lead_id>")
@require("master")
def lead(lead_id):
    lead = _own_lead(lead_id)
    db = get_db()
    return render_template("master/lead.html", lead=lead, lines=L.lead_lines(db, lead_id),
                           job_photos=P.job_photos(db, lead_id), can_upload=True,
                           photos=json.loads(lead["photos"] or "[]"), maps_url=maps_url(lead),
                           start=local(lead["scheduled_at"]), methods=L.METHODS, timedelta=timedelta)


@bp.route("/my/lead/<int:lead_id>/done", methods=["POST"])
@require("master")
def done(lead_id):
    _own_lead(lead_id)
    try:
        L.change_status(get_db(), lead_id, "done", g.user, request.form.to_dict())
        flash_t("msg.marked_done")
    except LeadError as exc:
        fail(exc)
        return redirect(url_for("master.lead", lead_id=lead_id))
    return redirect(url_for("master.my"))
