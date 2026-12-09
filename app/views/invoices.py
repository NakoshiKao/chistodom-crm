"""Rechnungen: выставить по заявке, скачать PDF, Storno, список за год и CSV для бухгалтера."""
import csv
import io
import json

from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, send_file, url_for

from app.auth import STAFF, flash_t, require
from app.db import get_db
from app.logic import invoices as I
from app.logic.photos import photo_path
from app.timeutil import local, today_local
from app.views.common import tr

bp = Blueprint("invoices", __name__)


def _fail(exc):
    from flask import flash
    flash({"text": tr("inv.err_" + exc.code)}, "error")


@bp.route("/leads/<int:lead_id>/invoice", methods=["POST"])
@require(*STAFF)
def issue(lead_id):
    try:
        inv_id = I.issue(get_db(), lead_id, g.user["id"], current_app.config["UPLOAD_DIR"])
    except I.InvoiceError as exc:
        _fail(exc)
    else:
        number = get_db().execute("SELECT number FROM invoices WHERE id = ?", (inv_id,)).fetchone()[0]
        flash_t("inv.issued", number=number)
    return redirect(url_for("leads.detail", lead_id=lead_id) + "#invoices")


@bp.route("/invoices/<int:invoice_id>/storno", methods=["POST"])
@require(*STAFF)
def storno(invoice_id):
    db = get_db()
    inv = db.execute("SELECT lead_id FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if inv is None:
        abort(404)
    try:
        sid = I.cancel(db, invoice_id, g.user["id"], current_app.config["UPLOAD_DIR"], request.form.get("reason", ""))
    except I.InvoiceError as exc:
        _fail(exc)
    else:
        number = db.execute("SELECT number FROM invoices WHERE id = ?", (sid,)).fetchone()[0]
        flash_t("inv.cancelled", number=number)
    return redirect(url_for("leads.detail", lead_id=inv["lead_id"]) + "#invoices")


@bp.route("/invoices/<int:invoice_id>/email", methods=["POST"])
@require(*STAFF)
def email(invoice_id):
    from app import client_mail, mailer
    db = get_db()
    inv = db.execute("SELECT lead_id, number FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if inv is None:
        abort(404)
    if not mailer.ready(db):
        flash_t("mail.not_ready", "error")
    elif client_mail.invoice(db, invoice_id, g.user["id"]):
        flash_t("mail.invoice_queued", number=inv["number"])
    else:
        flash_t("mail.no_client_email", "error")
    return redirect(url_for("leads.detail", lead_id=inv["lead_id"]) + "#invoices")


@bp.route("/invoices/<int:invoice_id>.pdf")
@require(*STAFF)
def pdf(invoice_id):
    inv = get_db().execute("SELECT number, pdf_path FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if inv is None:
        abort(404)
    path = photo_path(current_app.config["UPLOAD_DIR"], inv["pdf_path"])
    if path is None:
        abort(404)
    resp = send_file(path, mimetype="application/pdf", download_name=f"Rechnung-{inv['number']}.pdf",
                     as_attachment=request.args.get("download") == "1", max_age=0)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


def _year_rows(db, year: int):
    return db.execute(
        "SELECT i.*, json_extract(i.data, '$.buyer.name') AS buyer_name, json_extract(i.data, '$.tax.mode') AS tax_mode, "
        "json_extract(i.data, '$.tax.vat_cents') AS vat_cents, json_extract(i.data, '$.issued_on') AS issued_on, "
        "c.number AS cancels_number, s.number AS cancelled_number FROM invoices i "
        "LEFT JOIN invoices c ON c.id = i.cancels_id LEFT JOIN invoices s ON s.id = i.cancelled_by "
        "WHERE i.year = ? ORDER BY i.seq DESC", (year,)).fetchall()


def _year():
    year = request.args.get("year", type=int) or today_local().year
    return year if 2000 <= year <= 2100 else today_local().year


@bp.route("/invoices")
@require(*STAFF)
def index():
    db = get_db()
    year = _year()
    rows = _year_rows(db, year)
    years = [r[0] for r in db.execute("SELECT DISTINCT year FROM invoices ORDER BY year DESC")]
    if year not in years:
        years.insert(0, year)
    total = sum(r["total_cents"] for r in rows)
    return render_template("invoices/list.html", rows=rows, year=year, years=years, total=total,
                           placeholder=I.is_placeholder(db))


@bp.route("/invoices/export.csv")
@require(*STAFF)
def export():
    year = _year()
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Nummer", "Art", "Datum", "Kunde", "Auftrag", "Brutto", "USt", "Storno zu", "Storniert durch"])
    for r in reversed(_year_rows(get_db(), year)):
        def eur(c):
            return "" if c is None else f"{c / 100:.2f}".replace(".", ",")
        w.writerow([r["number"], "Storno" if r["kind"] == "storno" else "Rechnung", r["issued_on"],
                    _csv_safe(r["buyer_name"]), r["lead_id"], eur(r["total_cents"]),
                    eur(r["vat_cents"]) if r["tax_mode"] == "vat" else "", r["cancels_number"] or "",
                    r["cancelled_number"] or ""])
    return Response("﻿" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=rechnungen-{year}.csv"})


def _csv_safe(text) -> str:
    text = "" if text is None else str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def lead_invoices(db, lead_id: int) -> list[dict]:
    """Для карточки заявки: счета по порядку, с датой выставления из снимка."""
    out = []
    for r in I.for_lead(db, lead_id):
        d = dict(r)
        d["issued_on"] = json.loads(r["data"])["issued_on"]
        d["issued_local"] = local(r["issued_at"])
        out.append(d)
    return out
