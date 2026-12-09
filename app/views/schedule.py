"""Расписание выездов: день и неделя, колонка на каждого мастера."""
from datetime import timedelta

from flask import Blueprint, g, redirect, render_template, request, url_for

from app import settings_store as S
from app.auth import STAFF, flash_t, require
from app.db import get_db
from app.domain.maps import day_route
from app.logic import leads as L
from app.logic.leads import LeadError
from app.timeutil import local, parse_date, range_utc, today_local
from app.views.common import fail
from app.views.leads import _durations, _masters

bp = Blueprint("schedule", __name__)

DAY_START_H, DAY_END_H = 7, 21


@bp.route("/schedule")
@require(*STAFF)
def index():
    db = get_db()
    view = "week" if request.args.get("view") == "week" else "day"
    day = parse_date(request.args.get("date")) or today_local()
    masters = _masters(db)
    if view == "week":
        first = day - timedelta(days=day.weekday())
        days = [first + timedelta(days=i) for i in range(7)]
    else:
        first = day
        days = [day]
    start, end = range_utc(days[0], days[-1])
    rows = db.execute(
        "SELECT l.id, l.status, l.master_id, l.scheduled_at, l.duration_min, l.address, l.postal_code, "
        "c.name AS client_name FROM leads l JOIN clients c ON c.id = l.client_id "
        "WHERE l.status IN ('scheduled', 'done', 'paid') AND l.master_id IS NOT NULL "
        "AND l.scheduled_at >= ? AND l.scheduled_at < ? ORDER BY l.scheduled_at", (start, end)).fetchall()

    items = []
    lo_h, hi_h = DAY_START_H, DAY_END_H
    for r in rows:
        s = local(r["scheduled_at"])
        e = s + timedelta(minutes=r["duration_min"] or 0)
        lo_h = min(lo_h, s.hour)
        hi_h = max(hi_h, e.hour + (1 if e.minute else 0))
        items.append({"row": r, "start": s, "end": e, "day": s.date()})
    hi_h = min(hi_h, 24)
    for it in items:
        it["top"] = (it["start"].hour - lo_h) * 60 + it["start"].minute
        it["height"] = max(24, (it["end"] - it["start"]).total_seconds() / 60)

    routes = {}
    if view == "day":           # «Маршрут на день» у каждого мастера: оставшиеся выезды по порядку
        origin = S.get(db, "route_start")
        for m in masters:
            routes[m["id"]] = day_route([it["row"] for it in items
                                         if it["row"]["master_id"] == m["id"] and it["row"]["status"] == "scheduled"],
                                        origin)

    waiting = db.execute(
        "SELECT l.id, l.status, l.postal_code, l.preferred_date, l.preferred_date_to, l.preferred_time_from, "
        "l.preferred_time_to, c.name AS client_name FROM leads l "
        "JOIN clients c ON c.id = l.client_id WHERE l.status IN ('new', 'contacted') ORDER BY l.created_at LIMIT 200"
    ).fetchall()
    return render_template(
        "schedule/index.html", view=view, day=day, days=days, masters=masters, items=items,
        hours=list(range(lo_h, hi_h)), lo_h=lo_h, today=today_local(), waiting=waiting, routes=routes,
        durations=_durations(db, [w["id"] for w in waiting]),
        prev_day=day - timedelta(days=7 if view == "week" else 1),
        next_day=day + timedelta(days=7 if view == "week" else 1))


@bp.route("/schedule/assign", methods=["POST"])
@require(*STAFF)
def assign():
    lead_id = request.form.get("lead_id", type=int)
    back = url_for("schedule.index", view=request.form.get("view", "day"), date=request.form.get("date"))
    if not lead_id:
        flash_t("err.choose_lead", "error")
        return redirect(back)
    try:
        L.reschedule(get_db(), lead_id, g.user, request.form.to_dict())
        flash_t("msg.scheduled")
    except LeadError as exc:
        fail(exc)
    return redirect(back)
