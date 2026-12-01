"""Тексты уведомлений в Telegram (HTML). Каждая функция возвращает (text, button_text, button_url)."""
import json
from html import escape

from flask import current_app

from app.domain import money, phones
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
    if lead["preferred_date"]:
        y, m, d = lead["preferred_date"].split("-")
        lines.append(f"{_t(lang, 'field.preferred_date')}: {d}.{m}.{y}")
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


def assigned(conn, lead_id, lang, changed: bool = False) -> tuple:
    lead = _lead(conn, lead_id)
    title = _t(lang, "tg.job_changed" if changed else "tg.job_new", id=lead["id"])
    address = ", ".join(x for x in (lead["address"], lead["postal_code"]) if x) or "—"
    lines = [
        f"📅 <b>{title}</b>",
        _slot(lead, lang),
        f"{_t(lang, 'field.address')}: {escape(address)}",
        f"{_t(lang, 'field.client')}: {escape(lead['client_name'])} · {escape(phones.pretty(lead['client_phone']))}",
        f"{_t(lang, 'field.services')}: {_services_text(conn, lead_id, lang)}",
    ]
    if lead["comment"]:
        lines.append(f"{_t(lang, 'field.comment')}: {escape(lead['comment'][:500])}")
    return "\n".join(lines), _t(lang, "tg.open"), _url(f"/my/lead/{lead_id}")


def master_digest(conn, master_id, day, lang) -> tuple:
    from app.timeutil import range_utc
    start, end = range_utc(day, day)
    rows = conn.execute(
        "SELECT l.*, c.name AS client_name, c.phone AS client_phone FROM leads l JOIN clients c ON c.id = l.client_id "
        "WHERE l.master_id = ? AND l.status = 'scheduled' AND l.scheduled_at >= ? AND l.scheduled_at < ? "
        "ORDER BY l.scheduled_at", (master_id, start, end)).fetchall()
    head = _t(lang, "tg.digest_title", day=f"{_t(lang, f'weekday.short.{day.isoweekday()}')}, {day:%d.%m.}")
    if not rows:
        return f"🗓 <b>{head}</b>\n{_t(lang, 'tg.digest_empty')}", None, None
    lines = [f"🗓 <b>{head}</b>"]
    for r in rows:
        start_l = local(r["scheduled_at"])
        address = ", ".join(x for x in (r["address"], r["postal_code"]) if x) or "—"
        lines.append(f"\n<b>{start_l:%H:%M}</b> ({r['duration_min']} {_t(lang, 'unit.min')}) · #{r['id']}\n"
                     f"{escape(address)}\n{escape(r['client_name'])} · {escape(phones.pretty(r['client_phone']))}\n"
                     f"{_services_text(conn, r['id'], lang)}")
    return "\n".join(lines), _t(lang, "tg.open"), _url("/my")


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
