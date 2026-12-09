"""Клиенты: список с поиском, карточка со всеми заявками, обезличивание (DSGVO)."""
from datetime import timedelta

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from app.auth import STAFF, flash_t, require
from app.db import get_db
from app.domain import phones
from app.logic import audit
from app.logic import clients as C
from app.logic import leads as L
from app.views.common import int_arg, tr

bp = Blueprint("clients", __name__)


@bp.route("/clients")
@require(*STAFF)
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    where, params = ["c.anonymized_at IS NULL"], []
    if q:
        cond, p = ["c.name_search LIKE ?"], [f"%{q.casefold()}%"]
        digits = phones.search_digits(q)
        if len(digits) >= 3:
            cond.append("c.phone LIKE ?")
            p.append(f"%{digits}%")
        where.append("(" + " OR ".join(cond) + ")")
        params += p
    sql_where = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM clients c WHERE {sql_where}", params).fetchone()[0]
    size = 50
    pages = max(1, (total + size - 1) // size)
    page = min(max(1, int_arg("page", 1) or 1), pages)
    rows = db.execute(
        f"SELECT c.*, (SELECT COUNT(*) FROM leads l WHERE l.client_id = c.id) AS lead_count, "
        f"(SELECT COALESCE(SUM(paid_cents), 0) FROM leads l WHERE l.client_id = c.id AND l.status = 'paid') AS paid_sum, "
        f"(SELECT MAX(created_at) FROM leads l WHERE l.client_id = c.id) AS last_lead "
        f"FROM clients c WHERE {sql_where} ORDER BY c.name_search LIMIT ? OFFSET ?",
        (*params, size, (page - 1) * size)).fetchall()
    repeat_count = len(C.due_for_repeat(db, _repeat_cutoff(db), limit=1000))
    return render_template("clients/list.html", rows=rows, q=q, total=total, page=page, pages=pages,
                           repeat_count=repeat_count)


def _repeat_cutoff(db) -> str:
    from app import settings_store as S
    from app.domain.people import minus_months
    from app.timeutil import day_start_utc, to_db, today_local
    months = S.get_int(db, "repeat_after_months")
    return to_db(day_start_utc(minus_months(today_local(), months) + timedelta(days=1)))


@bp.route("/clients/repeat")
@require(*STAFF)
def repeat():
    """Пора напомнить: прошёл год (по умолчанию) после оплаты — предложить повторную чистку."""
    from app import settings_store as S
    db = get_db()
    rows = C.due_for_repeat(db, _repeat_cutoff(db))
    return render_template("clients/repeat.html", rows=rows, months=S.get_int(db, "repeat_after_months"),
                           summary=L.services_summary(db, [r["lead_id"] for r in rows]))


@bp.route("/clients/new", methods=["GET", "POST"])
@require(*STAFF)
def new():
    values = request.form.to_dict()
    if request.method == "POST":
        try:
            cid = C.save_client(get_db(), values)
            flash_t("msg.saved")
            return redirect(url_for("clients.detail", client_id=cid))
        except C.ClientError as exc:
            flash_t("err." + exc.code, "error")
    return render_template("clients/form.html", values=values, client=None)


@bp.route("/clients/<int:client_id>")
@require(*STAFF)
def detail(client_id):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    if client is None:
        abort(404)
    leads = db.execute(
        "SELECT l.*, u.name AS master_name FROM leads l LEFT JOIN users u ON u.id = l.master_id "
        "WHERE l.client_id = ? ORDER BY l.created_at DESC", (client_id,)).fetchall()
    paid_sum = sum(r["paid_cents"] or 0 for r in leads if r["status"] == "paid")
    open_sum = sum(r["total_cents"] or 0 for r in leads if r["status"] in ("new", "contacted", "scheduled", "done"))
    values = dict(client)
    values["phone"] = phones.pretty(client["phone"])
    return render_template("clients/detail.html", client=client, leads=leads, paid_sum=paid_sum, open_sum=open_sum,
                           values=values, summary=L.services_summary(db, [r["id"] for r in leads]),
                           changes=audit.for_client(db, client_id))


@bp.route("/clients/<int:client_id>/edit", methods=["POST"])
@require(*STAFF)
def edit(client_id):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    if client is None or client["anonymized_at"]:
        abort(404)
    try:
        C.save_client(db, request.form.to_dict(), client_id, user_id=g.user["id"])
        flash_t("msg.saved")
    except C.ClientError as exc:
        flash_t("err." + exc.code, "error")
    return redirect(url_for("clients.detail", client_id=client_id))


@bp.route("/clients/<int:client_id>/anonymize", methods=["POST"])
@require("admin")
def anonymize(client_id):
    if request.form.get("confirm") != "yes":
        flash_t("err.confirm_required", "error")
        return redirect(url_for("clients.detail", client_id=client_id))
    try:
        C.anonymize(get_db(), client_id, current_app.config["UPLOAD_DIR"])
    except C.ClientError:
        abort(404)
    flash_t("msg.anonymized")
    return redirect(url_for("clients.index"))


@bp.app_template_filter("status_label")
def status_label(status):
    return tr("status." + status)
