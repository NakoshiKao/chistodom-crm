"""Тексты уведомлений в Telegram (HTML). Каждая функция возвращает (text, button_text, button_url[, reply_markup]):
одна кнопка — запасной вариант, reply_markup с несколькими кнопками важнее."""
import json
from html import escape

from flask import current_app

from app.domain import money, phones, wish
from app.domain.maps import day_route, maps_url
from app.i18n import translate
from app.timeutil import local


def _t(lang, key, **kw):
    return translate(key, lang, **kw)


def _url(path: str) -> str:
    return current_app.config["BASE_URL"] + path


def _services_text(conn, lead_id, lang) -> str:
    rows = conn.execute(
        "SELECT s.title, ls.quantity, s.unit FROM lead_services ls JOIN services s ON s.id = ls.service_id "
        "WHERE ls.lead_id = ? ORDER BY ls.id", (lead_id,)).fetchall()
    parts = []
    for r in rows:
        q = f"{r['quantity']:g}".replace(".", ",")
        parts.append(f"{escape(r['title'])} × {q} {_t(lang, 'unit.' + r['unit'])}")
    return ", ".join(parts) or "—"


def _lead(conn, lead_id):
    return conn.execute(
        "SELECT l.*, c.name AS client_name, c.phone AS client_phone FROM leads l "
        "JOIN clients c ON c.id = l.client_id WHERE l.id = ?", (lead_id,)).fetchone()


def _slot(lead, lang) -> str:
    start = local(lead["scheduled_at"])
    if not start:
        return "—"
    from datetime import timedelta
    end = start + timedelta(minutes=lead["duration_min"] or 0)
    day = _t(lang, f"weekday.short.{start.isoweekday()}")
    return f"{day}, {start:%d.%m.} {start:%H:%M}–{end:%H:%M}"


def new_lead(conn, lead_id, lang) -> tuple:
    lead = _lead(conn, lead_id)
    photos = len(json.loads(lead["photos"] or "[]"))
    lines = [
        f"🆕 <b>{_t(lang, 'tg.new_lead', id=lead['id'])}</b> · {_t(lang, 'source.' + lead['source'])}",
        f"{_t(lang, 'field.name')}: {escape(lead['client_name'])}",
        f"{_t(lang, 'field.phone')}: {escape(phones.pretty(lead['client_phone']))}",
        f"{_t(lang, 'field.postal_code')}: {escape(lead['postal_code'] or '—')}",
        f"{_t(lang, 'field.services')}: {_services_text(conn, lead_id, lang)}",
    ]
    when = wish.describe(lead, translate, lang)
    if when:
        lines.append(f"🕒 {_t(lang, 'wish.label')}: {when}")
    if lead["comment"]:
        lines.append(f"{_t(lang, 'field.comment')}: {escape(lead['comment'][:500])}")
    if photos:
        lines.append(f"📷 {_t(lang, 'tg.photos', n=photos)}")
    return "\n".join(lines), _t(lang, "tg.open_crm"), _url(f"/leads/{lead_id}")


def reminder(conn, lead_id, minutes, lang) -> tuple:
    lead = _lead(conn, lead_id)
    text = (f"⏰ <b>{_t(lang, 'tg.reminder', id=lead['id'], min=minutes)}</b>\n"
            f"{escape(lead['client_name'])} · {escape(phones.pretty(lead['client_phone']))}")
    return text, _t(lang, "tg.open_crm"), _url(f"/leads/{lead_id}")


def assigned(conn, lead_id, lang, changed: bool = False, before=None) -> tuple:
    """before — строка заявки до переноса: тогда в сообщении видно, какое время было."""
    lead = _lead(conn, lead_id)
    title = _t(lang, "tg.job_changed" if changed else "tg.job_new", id=lead["id"])
    address = ", ".join(x for x in (lead["address"], lead["postal_code"]) if x) or "—"
    slot = _slot(lead, lang)
    if before is not None and before["scheduled_at"] and _slot(before, lang) != slot:
        slot = f"<s>{_slot(before, lang)}</s> → <b>{slot}</b>"
    lines = [
        f"📅 <b>{title}</b>",
        slot,
        f"{_t(lang, 'field.address')}: {escape(address)}",
        f"{_t(lang, 'field.client')}: {escape(lead['client_name'])} · {escape(phones.pretty(lead['client_phone']))}",
        f"{_t(lang, 'field.services')}: {_services_text(conn, lead_id, lang)}",
    ]
    if lead["comment"]:
        lines.append(f"{_t(lang, 'field.comment')}: {escape(lead['comment'][:500])}")
    open_url = _url(f"/my/lead/{lead_id}")
    row = [{"text": f"📄 {_t(lang, 'tg.open')}", "url": open_url}]
    if maps_url(lead):
        row.insert(0, {"text": f"🗺 {_t(lang, 'tg.btn_route')}", "url": maps_url(lead)})
    return "\n".join(lines), _t(lang, "tg.open"), open_url, {"inline_keyboard": [row]}


def unassigned(conn, before, lang) -> tuple:
    """Выезд передан другому мастеру: прежнему — короткое сообщение, без данных клиента."""
    address = ", ".join(x for x in (before["address"], before["postal_code"]) if x) or "—"
    text = "\n".join([f"↪️ <b>{_t(lang, 'tg.job_removed', id=before['id'])}</b>",
                      f"<s>{_slot(before, lang)}</s>", escape(address)])
    return text, _t(lang, "tg.all_jobs"), _url("/my")


# ---------- выезды мастера: сводка в 18:00 и команда /my ----------

TG_LIMIT = 4000          # Telegram принимает до 4096 символов в сообщении
MAX_JOB_BUTTONS = 40     # и до 100 кнопок; больше 40 выездов в списке не бывает, но на всякий случай
PERIODS = ("today", "tomorrow", "week")
WEEK_DAYS = 7


def _day_label(day, lang) -> str:
    return f"{_t(lang, f'weekday.short.{day.isoweekday()}')}, {day:%d.%m.}"


def _master_jobs(conn, master_id, d_from, d_to):
    """Выезды мастера в статусе «Выезд назначен» с d_from по d_to включительно (даты по Берлину)."""
    from app.timeutil import range_utc
    start, end = range_utc(d_from, d_to)
    return conn.execute(
        "SELECT l.*, c.name AS client_name, c.phone AS client_phone FROM leads l JOIN clients c ON c.id = l.client_id "
        "WHERE l.master_id = ? AND l.status = 'scheduled' AND l.scheduled_at >= ? AND l.scheduled_at < ? "
        "ORDER BY l.scheduled_at", (master_id, start, end)).fetchall()


def _job_block(conn, r, lang, compact=False) -> str:
    start_l = local(r["scheduled_at"])
    address = ", ".join(x for x in (r["address"], r["postal_code"]) if x) or "—"
    head = f"<b>{start_l:%H:%M}</b> ({r['duration_min']} {_t(lang, 'unit.min')}) · #{r['id']}"
    who = f"{escape(r['client_name'])} · {escape(phones.pretty(r['client_phone']))}"
    if compact:
        return f"{head}\n{escape(address)} · {who}"
    return f"{head}\n{escape(address)}\n{who}\n{_services_text(conn, r['id'], lang)}"


def _job_buttons(r, lang, with_day=False) -> list:
    """Строка кнопок одного выезда: «🗺 09:30 · Маршрут» и «📄 #601» (карточка в CRM)."""
    start_l = local(r["scheduled_at"])
    when = (f"{_t(lang, f'weekday.short.{start_l.isoweekday()}')} " if with_day else "") + f"{start_l:%H:%M}"
    row = []
    route = maps_url(r)
    if route:
        row.append({"text": f"🗺 {when} · {_t(lang, 'tg.btn_route')}", "url": route})
    row.append({"text": f"📄 #{r['id']}" if route else f"📄 {when} · #{r['id']}", "url": _url(f"/my/lead/{r['id']}")})
    return row


def _route_row(conn, rows, lang) -> list:
    """Кнопка «🗺 Маршрут на день · N остановок» — если выездов с адресом хотя бы два."""
    from app import settings_store as S
    route = day_route(rows, S.get(conn, "route_start"))
    if route is None:
        return []
    return [[{"text": f"🗺 {_t(lang, 'route.day_btn', n=route['stops'])}", "url": route["url"]}]]


def _fit(text: str, lang) -> str:
    if len(text) <= TG_LIMIT:
        return text
    cut = text[:TG_LIMIT].rsplit("\n\n", 1)[0]
    return cut + "\n\n… " + _t(lang, "tg.more_in_crm")


def master_digest(conn, master_id, day, lang) -> tuple:
    head = _t(lang, "tg.digest_title", day=_day_label(day, lang))
    rows = _master_jobs(conn, master_id, day, day)
    if not rows:
        return f"🗓 <b>{head}</b>\n{_t(lang, 'tg.digest_empty')}", None, None
    text = "\n\n".join([f"🗓 <b>{head}</b>", *(_job_block(conn, r, lang) for r in rows)])
    keyboard = _route_row(conn, rows, lang) + [_job_buttons(r, lang) for r in rows[:MAX_JOB_BUTTONS]]
    keyboard.append([{"text": f"📋 {_t(lang, 'tg.all_jobs')}", "url": _url("/my")}])
    return _fit(text, lang), _t(lang, "tg.open"), _url("/my"), {"inline_keyboard": keyboard}


def master_jobs(conn, master_id, period, today, lang) -> tuple:
    """Ответ на /my и на кнопки периода: (text, reply_markup). period — today / tomorrow / week."""
    from datetime import timedelta
    period = period if period in PERIODS else "today"
    if period == "week":
        d_from, d_to = today, today + timedelta(days=WEEK_DAYS - 1)
        title = _t(lang, "tg.my_week", start=f"{d_from:%d.%m.}", end=f"{d_to:%d.%m.}")
    else:
        d_from = d_to = today + timedelta(days=1 if period == "tomorrow" else 0)
        title = _t(lang, f"tg.my_{period}", day=_day_label(d_from, lang))
    rows = _master_jobs(conn, master_id, d_from, d_to)
    parts = [f"🗓 <b>{_t(lang, 'tg.my_title')} · {title}</b>"]
    if not rows:
        parts.append(_t(lang, "tg.my_week_empty" if period == "week" else "master.no_jobs"))
    elif period == "week":
        current = None
        for r in rows:
            day = local(r["scheduled_at"]).date()
            if day != current:
                parts.append(f"<b>— {_day_label(day, lang)} —</b>")
                current = day
            parts.append(_job_block(conn, r, lang, compact=True))
    else:
        parts.extend(_job_block(conn, r, lang) for r in rows)
    keyboard = [] if period == "week" else _route_row(conn, rows, lang)
    keyboard += [_job_buttons(r, lang, with_day=period == "week") for r in rows[:MAX_JOB_BUTTONS]]
    keyboard.append([{"text": ("▸ " if p == period else "") + _t(lang, f"tg.period_{p}"), "callback_data": f"my:{p}"}
                     for p in PERIODS])
    return _fit("\n\n".join(parts), lang), {"inline_keyboard": keyboard}


def owner_summary(conn, day, lang) -> tuple:
    from app.timeutil import range_utc
    start, end = range_utc(day, day)
    q = lambda sql: conn.execute(sql, (start, end)).fetchone()[0]  # noqa: E731
    created = q("SELECT COUNT(*) FROM leads WHERE created_at >= ? AND created_at < ?")
    by_source = conn.execute(
        "SELECT source, COUNT(*) AS n FROM leads WHERE created_at >= ? AND created_at < ? GROUP BY source ORDER BY n DESC",
        (start, end)).fetchall()
    done = q("SELECT COUNT(*) FROM leads WHERE completed_at >= ? AND completed_at < ?")
    paid_n = q("SELECT COUNT(*) FROM leads WHERE status = 'paid' AND paid_at >= ? AND paid_at < ?")
    paid_sum = q("SELECT COALESCE(SUM(paid_cents), 0) FROM leads WHERE status = 'paid' AND paid_at >= ? AND paid_at < ?")
    rejected = q("SELECT COUNT(*) FROM leads WHERE status = 'rejected' AND rejected_at >= ? AND rejected_at < ?")
    waiting = conn.execute("SELECT COUNT(*) FROM leads WHERE status = 'new'").fetchone()[0]
    sources = ", ".join(f"{_t(lang, 'source.' + r['source'])} {r['n']}" for r in by_source)
    lines = [
        f"📊 <b>{_t(lang, 'tg.summary_title', day=f'{day:%d.%m.%Y}')}</b>",
        f"{_t(lang, 'tg.summary_created')}: {created}" + (f" ({sources})" if sources else ""),
        f"{_t(lang, 'tg.summary_done')}: {done}",
        f"{_t(lang, 'tg.summary_paid')}: {paid_n} · {money.format_eur(paid_sum, lang)}",
        f"{_t(lang, 'tg.summary_rejected')}: {rejected}",
        f"{_t(lang, 'tg.summary_waiting')}: {waiting}",
    ]
    return "\n".join(lines), _t(lang, "tg.open_dashboard"), _url("/dashboard")
