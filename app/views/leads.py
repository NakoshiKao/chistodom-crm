"""Заявки: канбан, таблица с фильтрами, карточка, создание, смена статуса."""
import json
from datetime import timedelta

from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, url_for

from app import mailer
from app import settings_store as S
from app.auth import STAFF, flash_t, require, safe_next
from app.db import get_db
from app.domain import phones, signals, statuses, wish
from app.domain.schedule import default_duration
from app.logic import audit
from app.logic import leads as L
from app.logic import photos as P
from app.logic import reviews as R
from app.logic.leads import LeadError
from app.timeutil import local, now_utc, parse_date, range_utc, to_db, today_local
from app.views.common import fail, form_data, int_arg, tr, wants_json

bp = Blueprint("leads", __name__)

BOARD_COLUMNS = statuses.FLOW + [statuses.REJECTED]
BOARD_CLOSED_LIMIT = 100     # карточек в колонках Bezahlt / Absage; остальные — в таблице


def _masters(db):
    return db.execute("SELECT id, name FROM users WHERE role = 'master' AND is_active = 1 ORDER BY name").fetchall()


def _staff(db):
    """Для фильтра «Сотрудник»: менеджеры и мастера."""
    return db.execute("SELECT id, name, role FROM users WHERE is_active = 1 "
                      "ORDER BY CASE role WHEN 'master' THEN 1 ELSE 0 END, name").fetchall()


def _services(db):
    return db.execute("SELECT * FROM services WHERE is_active = 1 ORDER BY sort, title").fetchall()


def _durations(db, ids) -> dict:
    if not ids:
        return {}
    out = {}
    rows = db.execute(
        f"SELECT ls.lead_id, ls.quantity, s.duration_min FROM lead_services ls JOIN services s ON s.id = ls.service_id "
        f"WHERE ls.lead_id IN ({','.join('?' * len(ids))})", ids).fetchall()
    per: dict[int, list] = {}
    for r in rows:
        per.setdefault(r["lead_id"], []).append((r["quantity"], r["duration_min"]))
    for lead_id in ids:
        out[lead_id] = default_duration(per.get(lead_id, []), minimum=60)
    return out


BOARD_OPEN = ("new", "contacted", "scheduled", "done")
BOARD_PERIODS = {"7": 7, "30": 30, "all": None}     # Bezahlt / Absage на доске: за сколько дней
# Сумма в колонке: у выполненных и оплаченных — фактическая, у остальных — по услугам
CARD_CENTS_SQL = ("CASE WHEN l.status IN ('done', 'paid') AND l.paid_cents IS NOT NULL "
                  "THEN l.paid_cents ELSE l.total_cents END")
BOARD_SELECT = (
    "SELECT l.id, l.status, l.source, l.created_at, l.scheduled_at, l.duration_min, l.total_cents, "
    "l.paid_cents, l.postal_code, l.reminder_sent_at, l.reject_reason, l.paid_at, l.rejected_at, "
    "l.completed_at, l.status_changed_at, l.last_contact_at, l.next_contact_on, "
    "l.address, l.master_id, l.manager_id, "
    f"{CARD_CENTS_SQL} AS card_cents, {L.REGULAR_SQL}, "
    "c.name AS client_name, c.phone AS client_phone, u.name AS master_name, mg.name AS manager_name "
    "FROM leads l JOIN clients c ON c.id = l.client_id LEFT JOIN users u ON u.id = l.master_id "
    "LEFT JOIN users mg ON mg.id = l.manager_id ")
CLOSED_DATE = {"paid": "paid_at", "rejected": "rejected_at"}


def search_condition(q: str) -> tuple[str, list]:
    """Поиск по имени, телефону и номеру заявки (#123). Общий для доски и таблицы."""
    cond = ["c.name_search LIKE ?"]
    params: list = [f"%{q.casefold()}%"]
    digits = phones.search_digits(q)
    if len(digits) >= 3:
        cond.append("c.phone LIKE ?")
        params.append(f"%{digits}%")
    if q.lstrip("#").isdigit():
        cond.append("l.id = ?")
        params.append(int(q.lstrip("#")))
    return "(" + " OR ".join(cond) + ")", params


BOARD_FILTER_PERIODS = {"today": 0, "7": 7, "30": 30, "90": 90}   # поступили за …


def board_filters(args, user) -> tuple[dict, list[str], list]:
    """Фильтры над доской из адреса страницы: их можно отправить коллеге ссылкой."""
    f = {
        "q": (args.get("q") or "").strip()[:100],
        "who": args.get("who", ""),             # id сотрудника: ответственный менеджер или мастер
        "mine": args.get("mine", "") == "1",    # «Meine Aufträge» — текущий пользователь
        "source": args.get("source", ""),
        "plz": (args.get("plz") or "").strip()[:10],
        "period": args.get("period", ""),
    }
    where, params = [], []
    if f["q"]:
        cond, p = search_condition(f["q"])
        where.append(cond)
        params.extend(p)
    who = user["id"] if f["mine"] else (int(f["who"]) if f["who"].isdigit() else None)
    if who is not None:
        where.append("(l.manager_id = ? OR l.master_id = ?)")
        params.extend([who, who])
    if f["source"] in L.SOURCES:
        where.append("l.source = ?")
        params.append(f["source"])
    else:
        f["source"] = ""
    if f["plz"]:
        where.append("l.postal_code LIKE ?")
        params.append(f["plz"].replace("%", "").replace("_", "") + "%")
    if f["period"] in BOARD_FILTER_PERIODS:
        start = today_local() - timedelta(days=BOARD_FILTER_PERIODS[f["period"]])
        where.append("l.created_at >= ?")
        params.append(range_utc(start, start)[0])
    else:
        f["period"] = ""
    return f, where, params


@bp.route("/leads/board")
@require(*STAFF)
def board():
    db = get_db()
    period = request.args.get("closed", "7")
    if period not in BOARD_PERIODS:
        period = "7"
    days = BOARD_PERIODS[period]
    since = to_db(now_utc() - timedelta(days=days)) if days else "0000"

    f, fw, fp = board_filters(request.args, g.user)
    extra = "".join(f" AND {w}" for w in fw)
    marks = ",".join("?" * len(BOARD_OPEN))
    rows = db.execute(BOARD_SELECT + f"WHERE l.status IN ({marks}){extra}", (*BOARD_OPEN, *fp)).fetchall()
    columns = {s: [] for s in BOARD_COLUMNS}
    for r in rows:
        columns[r["status"]].append(r)
    columns["new"].sort(key=lambda r: r["created_at"])
    columns["contacted"].sort(key=lambda r: r["created_at"])
    columns["scheduled"].sort(key=lambda r: r["scheduled_at"] or "")
    columns["done"].sort(key=lambda r: r["scheduled_at"] or "")
    for st, col in CLOSED_DATE.items():   # закрытые: самые свежие сверху, не больше лимита на экране
        columns[st] = db.execute(
            BOARD_SELECT + f"WHERE l.status = ? AND l.{col} >= ?{extra} ORDER BY l.{col} DESC LIMIT ?",
            (st, since, *fp, BOARD_CLOSED_LIMIT)).fetchall()

    # Точные количество и сумма по колонкам (закрытые — за выбранный период)
    totals = {s: {"count": 0, "cents": 0} for s in BOARD_COLUMNS}
    agg = db.execute(
        f"SELECT l.status, COUNT(*) AS n, COALESCE(SUM({CARD_CENTS_SQL}), 0) AS cents "
        f"FROM leads l JOIN clients c ON c.id = l.client_id "
        f"WHERE (l.status IN ({marks}) OR (l.status = 'paid' AND l.paid_at >= ?) "
        f"OR (l.status = 'rejected' AND l.rejected_at >= ?)){extra} GROUP BY l.status",
        (*BOARD_OPEN, since, since, *fp))
    for r in agg:
        totals[r["status"]] = {"count": r["n"], "cents": r["cents"]}
    hidden = {s: max(0, totals[s]["count"] - len(columns[s])) for s in CLOSED_DATE}

    ids = [r["id"] for col in columns.values() for r in col]
    now, today = now_utc(), today_local()
    th = signals.Thresholds.from_settings(lambda key: S.get_int(db, key))
    sig = {r["id"]: signals.for_lead(r, now, today, th) for r in rows}
    return render_template(
        "leads/board.html", columns=columns, hidden=hidden, totals=totals, period=period, periods=BOARD_PERIODS,
        f=f, filter_args={k: ("1" if v is True else v) for k, v in f.items() if v},
        staff=_staff(db), sources=L.SOURCES, filter_periods=BOARD_FILTER_PERIODS,
        summary=L.services_summary(db, ids), sig=sig,
        durations=_durations(db, [r["id"] for r in rows if r["status"] in ("new", "contacted")]),
        masters=_masters(db), today=today, reject_presets=L.REJECT_PRESETS, methods=L.METHODS, now=now)


@bp.route("/leads")
@require(*STAFF)
def table():
    db = get_db()
    f = {
        "status": request.args.get("status", ""),
        "source": request.args.get("source", ""),
        "master": request.args.get("master", ""),
        "from": request.args.get("from", ""),
        "to": request.args.get("to", ""),
        "q": request.args.get("q", "").strip(),
    }
    where, params = [], []
    if f["status"] in statuses.ALL:
        where.append("l.status = ?")
        params.append(f["status"])
    if f["source"] in L.SOURCES:
        where.append("l.source = ?")
        params.append(f["source"])
    if f["master"] == "none":
        where.append("l.master_id IS NULL")
    elif f["master"].isdigit():
        where.append("l.master_id = ?")
        params.append(int(f["master"]))
    d_from, d_to = parse_date(f["from"]), parse_date(f["to"])
    if d_from:
        where.append("l.created_at >= ?")
        params.append(range_utc(d_from, d_from)[0])
    if d_to:
        where.append("l.created_at < ?")
        params.append(range_utc(d_to, d_to)[1])
    if f["q"]:
        cond, params_q = search_condition(f["q"])
        where.append(cond)
        params.extend(params_q)
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    total = db.execute(f"SELECT COUNT(*) FROM leads l JOIN clients c ON c.id = l.client_id {sql_where}",
                       params).fetchone()[0]
    size = 50
    page = max(1, int_arg("page", 1) or 1)
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    rows = db.execute(
        f"SELECT l.id, l.status, l.source, l.created_at, l.scheduled_at, l.total_cents, l.paid_cents, "
        f"l.postal_code, c.name AS client_name, c.phone AS client_phone, u.name AS master_name "
        f"FROM leads l JOIN clients c ON c.id = l.client_id LEFT JOIN users u ON u.id = l.master_id "
        f"{sql_where} ORDER BY l.created_at DESC, l.id DESC LIMIT ? OFFSET ?",
        (*params, size, (page - 1) * size)).fetchall()
    args = {k: v for k, v in f.items() if v}
    return render_template("leads/table.html", rows=rows, f=f, total=total, page=page, pages=pages, args=args,
                           summary=L.services_summary(db, [r["id"] for r in rows]),
                           masters=_masters(db), statuses_all=statuses.ALL, sources=L.SOURCES)


REJECT_REPORT_DAYS = (7, 30, 90, 365)


@bp.route("/leads/rejections")
@require(*STAFF)
def rejections():
    """Отчёт по отказам: почему теряем заявки и сколько это денег."""
    from app.logic import dashboard as D
    today = today_local()
    d_from, d_to = parse_date(request.args.get("from")), parse_date(request.args.get("to"))
    days = request.args.get("days", type=int)
    if d_from and d_to and d_from <= d_to and (d_to - d_from).days <= 3660 and not days:
        preset = None
    else:
        preset = days if days in REJECT_REPORT_DAYS else 30
        d_from, d_to = today - timedelta(days=preset - 1), today
    report = D.rejection_report(get_db(), d_from, d_to)
    return render_template("leads/rejections.html", r=report, preset=preset, presets=REJECT_REPORT_DAYS)


@bp.route("/leads/new", methods=["GET", "POST"])
@require(*STAFF)
def new():
    db = get_db()
    values = request.form.to_dict() if request.method == "POST" else {}
    client = None
    client_id = request.values.get("client_id", type=int)
    if client_id:
        client = db.execute("SELECT * FROM clients WHERE id = ? AND anonymized_at IS NULL", (client_id,)).fetchone()
        if client and request.method == "GET":
            values = {"name": client["name"], "phone": phones.pretty(client["phone"]), "email": client["email"] or "",
                      "address": client["address"] or "", "postal_code": client["postal_code"] or ""}
    if request.method == "POST":
        errors = []
        name = values.get("name", "").strip()
        phone = phones.normalize(values.get("phone"))
        if not name:
            errors.append("err.name_required")
        if not phone:
            errors.append("err.bad_phone")
        source = values.get("source", "phone")
        if source not in L.SOURCES:
            errors.append("err.bad_source")
        try:
            wish_fields = wish.parse(values)
        except wish.WishError as exc:
            errors.append("err." + exc.code)
            wish_fields = {}
        email = values.get("email", "").strip() or None
        address = values.get("address", "").strip() or None
        postal_code = values.get("postal_code", "").strip() or None
        comment = values.get("comment", "").strip()[:4000] or None
        choice = values.get("dup_choice", "")
        by_phone = db.execute("SELECT id FROM clients WHERE phone = ?", (phone,)).fetchone() if phone else None
        if not errors and by_phone is None and not choice:
            # телефон новый, но email или имя с индексом совпадают — спросить, тот же ли это клиент
            dups = L.possible_duplicates(db, phone=phone, email=email, name=name, postal_code=postal_code)
            if dups:
                flash_t("dup.title", "info")
                return render_template("leads/new.html", values=values, services=_services(db), sources=L.SOURCES,
                                       checked=set(request.form.getlist("services")), client=client, dups=dups)
        linked = None
        if not errors and by_phone is None and choice.startswith("link:") and choice[5:].isdigit():
            linked = db.execute("SELECT * FROM clients WHERE id = ? AND anonymized_at IS NULL",
                                (int(choice[5:]),)).fetchone()
        if not errors:
            if linked is not None:
                cid, existed = linked["id"], False
                # номер у клиента один; новый не теряем — он попадает в комментарий заявки
                note = tr("dup.phone_note", phone=phones.pretty(phone))
                comment = f"{note}\n{comment}" if comment else note
            else:
                cid, existed = L.find_or_create_client(db, name=name, phone=phone, email=email, address=address,
                                                       postal_code=postal_code)
            services = [(sid, 1) for sid in request.form.getlist("services") if sid.isdigit()]
            lead_id = L.create_lead(
                db, client_id=cid, source=source, services=services,
                comment=comment,
                address=values.get("address", "").strip()[:300] or None,
                postal_code=values.get("postal_code", "").strip()[:60] or None,
                **wish_fields, user_id=g.user["id"])
            if linked is not None:
                L.fill_client_address(db, cid, address, postal_code, g.user["id"], email=email)
                flash_t("msg.linked_chosen_client", "info")
            if existed:
                flash_t("msg.linked_existing_client", "info")
            flash_t("msg.lead_created")
            return redirect(url_for("leads.detail", lead_id=lead_id))
        for e in errors:
            flash_t(e, "error")
    return render_template("leads/new.html", values=values, services=_services(db), sources=L.SOURCES,
                           checked=set(request.form.getlist("services")), client=client)


@bp.route("/leads/<int:lead_id>")
@require(*STAFF)
def detail(lead_id):
    db = get_db()
    lead = L.get_lead(db, lead_id)
    if lead is None:
        abort(404)
    lines = L.lead_lines(db, lead_id)
    from app.domain import money
    totals = money.calc_total([(r["quantity"], r["price_cents"]) for r in lines], lead["discount_pct"])
    sched_local = local(lead["scheduled_at"])
    before_reject = L.status_before_reject(db, lead_id) if lead["status"] == "rejected" else None
    from app.logic.invoices import is_placeholder
    from app.views.invoices import lead_invoices
    return render_template(
        "leads/detail.html", lead=lead, lines=lines, totals=totals,
        history=audit.timeline(L.history(db, lead_id), audit.for_lead(db, lead_id)),
        services=db.execute("SELECT * FROM services WHERE is_active = 1 ORDER BY sort, title").fetchall(),
        masters=_masters(db), sources=L.SOURCES, methods=L.METHODS, reject_presets=L.REJECT_PRESETS,
        photos=json.loads(lead["photos"] or "[]"), sched_local=sched_local,
        suggested=L.suggested_duration(db, lead_id),
        next_status=statuses.next_status(lead["status"]), prev_status=statuses.prev_status(lead["status"]),
        before_reject=before_reject, flow=statuses.FLOW, today=today_local(),
        contacts=L.contacts(db, lead_id), channels=L.CONTACT_CHANNELS, managers=L.managers(db),
        job_photos=P.job_photos(db, lead_id), can_upload=lead["status"] in ("scheduled", "done", "paid"),
        invoices=lead_invoices(db, lead_id), invoice_placeholder=is_placeholder(db),
        emails=mailer.for_lead(db, lead_id), mail_ready=mailer.ready(db),
        review_text=R.text_for(db, lead["client_name"], lead["client_lang"]), review_link=bool(S.get(db, "review_url").strip()),
        review_last=R.last_for_client(db, lead["client_id"]), review_wa=R.whatsapp_link(db, lead_id),
        client_leads=db.execute("SELECT COUNT(*) FROM leads WHERE client_id = ?", (lead["client_id"],)).fetchone()[0])


@bp.route("/leads/<int:lead_id>/status", methods=["POST"])
@require(*STAFF)
def change_status(lead_id):
    data = form_data()
    target = data.get("to", "")
    if data.get("reason_preset") and data.get("reason_preset") != "other":
        data["reason"] = "preset:" + data["reason_preset"] if data["reason_preset"] in L.REJECT_PRESETS else ""
    try:
        L.change_status(get_db(), lead_id, target, g.user, data)
    except LeadError as exc:
        resp = fail(exc)
        if resp is not None:
            return resp
        return redirect(url_for("leads.detail", lead_id=lead_id))
    if wants_json():
        return jsonify({"ok": True, "status": target})
    flash_t("msg.status_changed", status=tr("status." + target))
    return redirect(safe_next(request.form.get("back")) or url_for("leads.detail", lead_id=lead_id))


@bp.route("/leads/<int:lead_id>/details", methods=["POST"])
@require(*STAFF)
def save_details(lead_id):
    try:
        L.update_details(get_db(), lead_id, request.form.to_dict(), user_id=g.user["id"])
        flash_t("msg.saved")
    except LeadError as exc:
        fail(exc)
    return redirect(url_for("leads.detail", lead_id=lead_id))


@bp.route("/leads/<int:lead_id>/services", methods=["POST"])
@require(*STAFF)
def save_services(lead_id):
    line_ids = request.form.getlist("line_id")
    service_ids = request.form.getlist("service_id")
    quantities = request.form.getlist("quantity")
    lines = []
    for line_id, sid, q in zip(line_ids, service_ids, quantities, strict=False):   # кривая форма — лишнее отбрасываем
        try:
            qty = float(q.replace(",", "."))
        except ValueError:
            continue
        if sid.isdigit() and qty > 0:
            lines.append((int(line_id) if line_id.isdigit() else None, int(sid), qty))
    try:
        discount = int(request.form.get("discount_pct") or 0)
    except ValueError:
        discount = -1
    try:
        L.set_services(get_db(), lead_id, lines, discount, user_id=g.user["id"])
        flash_t("msg.saved")
    except LeadError as exc:
        fail(exc)
    return redirect(url_for("leads.detail", lead_id=lead_id) + "#services")


@bp.route("/leads/<int:lead_id>/schedule", methods=["POST"])
@require(*STAFF)
def save_schedule(lead_id):
    """Форма в заявке и перетаскивание в календаре (JSON)."""
    try:
        result = L.reschedule(get_db(), lead_id, g.user, form_data())
    except LeadError as exc:
        resp = fail(exc)
        if resp is not None:
            return resp
    else:
        if not result.get("unchanged"):
            flash_t("msg.scheduled")
        if wants_json():
            return jsonify({"ok": True, "unchanged": bool(result.get("unchanged"))})
    return redirect(safe_next(request.form.get("back")) or url_for("leads.detail", lead_id=lead_id))


@bp.route("/leads/<int:lead_id>/payment", methods=["POST"])
@require(*STAFF)
def save_payment(lead_id):
    try:
        L.set_payment(get_db(), lead_id, request.form.to_dict(), user_id=g.user["id"])
        flash_t("msg.saved")
    except LeadError as exc:
        fail(exc)
    return redirect(url_for("leads.detail", lead_id=lead_id))


@bp.route("/leads/<int:lead_id>/contacts", methods=["POST"])
@require(*STAFF)
def add_contact(lead_id):
    try:
        L.add_contact(get_db(), lead_id, g.user, request.form.to_dict())
        flash_t("msg.saved")
    except LeadError as exc:
        fail(exc)
    return redirect(url_for("leads.detail", lead_id=lead_id) + "#contacts")


@bp.route("/api/clients/lookup")
@require(*STAFF)
def client_lookup():
    phone = phones.normalize(request.args.get("phone"))
    if not phone:
        return jsonify({"found": False})
    row = get_db().execute("SELECT id, name FROM clients WHERE phone = ?", (phone,)).fetchone()
    if row is None:
        return jsonify({"found": False})
    return jsonify({"found": True, "id": row["id"], "name": row["name"],
                    "url": url_for("clients.detail", client_id=row["id"])})
