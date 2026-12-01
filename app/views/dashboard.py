"""Дашборд владельца и экспорт заявок в CSV."""
import csv
import io
from datetime import date, timedelta

from flask import Blueprint, Response, render_template, request

from app import settings_store as S
from app.auth import require
from app.db import get_db
from app.domain import money, phones
from app.logic import dashboard as D
from app.logic import leads as L
from app.timeutil import local, parse_date, today_local
from app.views.common import tr

bp = Blueprint("dashboard", __name__)


def _period():
    today = today_local()
    preset = request.args.get("p", "")
    if preset == "last_month":
        first_this = today.replace(day=1)
        d_to = first_this - timedelta(days=1)
        return d_to.replace(day=1), d_to, preset
    if preset == "month":
        return today.replace(day=1), today, preset
    if preset == "year":
        return date(today.year, 1, 1), today, preset
    d_from, d_to = parse_date(request.args.get("from")), parse_date(request.args.get("to"))
    if d_from and d_to and d_from <= d_to and (d_to - d_from).days <= 3660:
        return d_from, d_to, "custom"
    return today - timedelta(days=29), today, "30d"        # по умолчанию — последние 30 дней


@bp.route("/dashboard")
@require("admin")
def index():
    db = get_db()
    d_from, d_to, preset = _period()
    data = D.compute(db, d_from, d_to, S.work_hours(db), S.get_int(db, "reminder_min"))
    return render_template("admin/dashboard.html", d=data, preset=preset,
                           reminder_min=S.get_int(db, "reminder_min"))


def _csv_cell(value) -> str:
    """Защита от формул в Excel: текст, начинающийся с = + - @, экранируем апострофом."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@bp.route("/dashboard/export.csv")
@require("admin")
def export():
    db = get_db()
    d_from, d_to, _ = _period()
    rows = D.export_rows(db, d_from, d_to)
    summary = L.services_summary(db, [r["id"] for r in rows])
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    cols = ["id", "created", "status", "source", "client", "phone", "postal_code", "services", "master",
            "scheduled", "duration", "discount", "total", "paid", "method", "paid_at", "reject_reason"]
    w.writerow([tr("csv." + c) for c in cols])

    def fmt_dt(v):
        loc = local(v)
        return loc.strftime("%d.%m.%Y %H:%M") if loc else ""

    for r in rows:
        w.writerow([_csv_cell(x) for x in (
            r["id"], fmt_dt(r["created_at"]), tr("status." + r["status"]), tr("source." + r["source"]),
            r["client_name"], phones.pretty(r["client_phone"]), r["postal_code"], summary.get(r["id"], ""),
            r["master_name"], fmt_dt(r["scheduled_at"]), r["duration_min"], r["discount_pct"],
            money.format_eur(r["total_cents"], "de", symbol=False),
            money.format_eur(r["paid_cents"], "de", symbol=False) if r["paid_cents"] is not None else "",
            tr("method." + r["paid_method"]) if r["paid_method"] else "", fmt_dt(r["paid_at"]),
            L.reject_reason_label(r["reject_reason"], tr))])
    body = "﻿" + buf.getvalue()      # BOM — чтобы Excel открыл UTF-8 с умлаутами
    name = f"anfragen_{d_from:%Y%m%d}-{d_to:%Y%m%d}.csv"
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
