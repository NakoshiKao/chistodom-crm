"""Справочник услуг и прайс (только владелец)."""
from flask import Blueprint, abort, redirect, render_template, request, url_for

from app.auth import flash_t, require
from app.db import get_db
from app.domain import money

bp = Blueprint("services", __name__)
UNITS = ("seat", "m2", "piece")


def _clean(form) -> dict:
    title = (form.get("title") or "").strip()[:120]
    if not title:
        raise ValueError("err.title_required")
    try:
        price = money.parse_eur(form.get("price"))
    except ValueError as exc:
        raise ValueError("err.bad_amount") from exc
    unit = form.get("unit")
    if unit not in UNITS:
        raise ValueError("err.bad_unit")
    try:
        duration = int(form.get("duration_min") or 0)
        sort = int(form.get("sort") or 0)
    except ValueError as exc:
        raise ValueError("err.bad_number") from exc
    if not 0 <= duration <= 600:
        raise ValueError("err.bad_number")
    return {"title": title, "price_cents": price, "unit": unit, "duration_min": duration, "sort": sort,
            "is_active": 1 if form.get("is_active") else 0}


@bp.route("/services", methods=["GET", "POST"])
@require("admin")
def index():
    db = get_db()
    if request.method == "POST":
        try:
            data = _clean(request.form)
            db.execute(f"INSERT INTO services({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                       tuple(data.values()))
            flash_t("msg.saved")
            return redirect(url_for("services.index"))
        except ValueError as exc:
            flash_t(str(exc), "error")
    rows = db.execute("SELECT * FROM services ORDER BY is_active DESC, sort, title").fetchall()
    return render_template("admin/services.html", rows=rows, units=UNITS, values=request.form)


@bp.route("/services/<int:service_id>", methods=["POST"])
@require("admin")
def edit(service_id):
    db = get_db()
    if db.execute("SELECT id FROM services WHERE id = ?", (service_id,)).fetchone() is None:
        abort(404)
    try:
        data = _clean(request.form)
        cols = ", ".join(f"{k} = ?" for k in data)
        db.execute(f"UPDATE services SET {cols} WHERE id = ?", (*data.values(), service_id))
        flash_t("msg.saved")
    except ValueError as exc:
        flash_t(str(exc), "error")
    return redirect(url_for("services.index"))
