"""Что пишем клиенту: подтверждение выезда (+ .ics), напоминание накануне, счёт PDF, тестовое письмо.
Тексты — в i18n (mail.*), язык — clients.lang (из формы на сайте или карточки клиента), по умолчанию немецкий."""
import json
from datetime import timedelta
from urllib.parse import urlsplit

from flask import current_app

from app import mailer
from app import settings_store as S
from app.domain import money
from app.i18n import translate
from app.timeutil import from_db, local, now_utc


def _lead(conn, lead_id):
    return conn.execute(
        "SELECT l.*, c.name AS client_name, c.email AS client_email, c.lang AS client_lang, c.anonymized_at "
        "FROM leads l JOIN clients c ON c.id = l.client_id WHERE l.id = ?", (lead_id,)).fetchone()


def _lang(lead) -> str:
    return lead["client_lang"] if lead["client_lang"] in ("de", "ru") else "de"


def _slot(lead, lang) -> str:
    start = local(lead["scheduled_at"])
    end = start + timedelta(minutes=lead["duration_min"] or 0)
    day = translate(f"weekday.long.{start.isoweekday()}", lang)
    return translate("mail.slot", lang, day=day, date=f"{start:%d.%m.%Y}", start=f"{start:%H:%M}", end=f"{end:%H:%M}")


def _address(lead) -> str:
    return ", ".join(x for x in (lead["address"], lead["postal_code"]) if x)


def _services(conn, lead_id) -> str:
    rows = conn.execute("SELECT s.title, ls.quantity FROM lead_services ls JOIN services s ON s.id = ls.service_id "
                        "WHERE ls.lead_id = ? ORDER BY ls.id", (lead_id,)).fetchall()
    return ", ".join(f"{r['title']} × {float(r['quantity']):g}".replace(".", ",") for r in rows)


def _signature(conn, lang) -> str:
    lines = [translate("mail.thanks", lang), S.get(conn, "co_name")]
    lines += [x for x in (S.get(conn, "co_phone"), S.get(conn, "co_email")) if x]
    return "\n".join(lines)


def _ref(lead) -> str:
    return f"{lead['scheduled_at']}|{lead['duration_min']}"


# ---------- календарный файл .ics ----------

def _ics_text(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: строки длиннее 75 байт переносятся, продолжение начинается с пробела."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > 75:
            out.append(cur)
            cur = " " + ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n".join(out)


def ics(conn, lead, sequence: int, lang: str) -> str:
    start = from_db(lead["scheduled_at"])
    end = start + timedelta(minutes=lead["duration_min"] or 0)
    host = urlsplit(current_app.config["BASE_URL"]).hostname or "chistodom.local"
    company = S.get(conn, "co_name")

    def z(dt):
        return dt.strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ChistoDom CRM//DE", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:lead-{lead['id']}@{host}",            # один UID на заявку: перенос обновляет событие в календаре
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{z(now_utc())}",
        f"DTSTART:{z(start)}",
        f"DTEND:{z(end)}",
        f"SUMMARY:{_ics_text(translate('mail.ics_summary', lang, company=company))}",
        f"LOCATION:{_ics_text(_address(lead))}",
        f"DESCRIPTION:{_ics_text(_services(conn, lead['id']))}",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


# ---------- письма ----------

def appointment(conn, lead_id: int, user_id=None) -> int | None:
    """Подтверждение выезда или его переноса. Повторный вызов с тем же временем ничего не делает."""
    if not mailer.ready(conn):
        return None
    lead = _lead(conn, lead_id)
    if lead is None or lead["status"] != "scheduled" or lead["anonymized_at"] or not mailer.valid(lead["client_email"]):
        return None
    lang = _lang(lead)
    earlier = conn.execute("SELECT COUNT(*) FROM email_outbox WHERE lead_id = ? AND kind = 'confirm' AND ref != ?",
                           (lead_id, _ref(lead))).fetchone()[0]
    slot = _slot(lead, lang)
    date = local(lead["scheduled_at"]).strftime("%d.%m.%Y")
    lines = [translate("mail.hello", lang, name=lead["client_name"]), "",
             translate("mail.moved_text" if earlier else "mail.confirm_text", lang), "",
             translate("mail.when", lang, slot=slot)]
    if _address(lead):
        lines.append(translate("mail.where", lang, address=_address(lead)))
    services = _services(conn, lead_id)
    if services:
        lines.append(translate("mail.what", lang, services=services))
    if lead["total_cents"]:
        lines.append(translate("mail.price", lang, price=money.format_eur(lead["total_cents"]).replace("\u00a0", " ")))
    lines += ["", translate("mail.ics_hint", lang)]
    phone = S.get(conn, "co_phone")
    if phone:
        lines.append(translate("mail.change_hint", lang, phone=phone))
    lines += ["", _signature(conn, lang)]
    subject = translate("mail.moved_subject" if earlier else "mail.confirm_subject", lang, date=date)
    attachment = {"name": "termin.ics", "mime": "text/calendar", "text": ics(conn, lead, earlier, lang)}
    return mailer.enqueue(conn, kind="confirm", ref=_ref(lead), lead_id=lead_id, to=lead["client_email"],
                          subject=subject, body="\n".join(lines), attachments=[attachment], user_id=user_id)


def reminder(conn, lead_id: int) -> int | None:
    """Напоминание накануне. Не дублирует подтверждение, отправленное меньше суток назад на то же время."""
    lead = _lead(conn, lead_id)
    if lead is None or lead["status"] != "scheduled" or lead["anonymized_at"] or not mailer.valid(lead["client_email"]):
        return None
    fresh = conn.execute("SELECT created_at FROM email_outbox WHERE lead_id = ? AND kind = 'confirm' AND ref = ?",
                         (lead_id, _ref(lead))).fetchone()
    if fresh and mailer.is_recent(fresh["created_at"], 20):
        return None
    lang = _lang(lead)
    lines = [translate("mail.hello", lang, name=lead["client_name"]), "", translate("mail.reminder_text", lang), "",
             translate("mail.when", lang, slot=_slot(lead, lang))]
    if _address(lead):
        lines.append(translate("mail.where", lang, address=_address(lead)))
    phone = S.get(conn, "co_phone")
    if phone:
        lines += ["", translate("mail.change_hint", lang, phone=phone)]
    lines += ["", _signature(conn, lang)]
    subject = translate("mail.reminder_subject", lang, date=local(lead["scheduled_at"]).strftime("%d.%m.%Y"))
    return mailer.enqueue(conn, kind="reminder", ref=_ref(lead), lead_id=lead_id, to=lead["client_email"],
                          subject=subject, body="\n".join(lines))


def invoice(conn, invoice_id: int, user_id=None) -> int | None:
    """Счёт или Storno в PDF — по кнопке менеджера. Можно отправить ещё раз."""
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if inv is None:
        return None
    lead = _lead(conn, inv["lead_id"])
    if lead is None or lead["anonymized_at"] or not mailer.valid(lead["client_email"]):
        return None
    lang = _lang(lead)
    data = json.loads(inv["data"])
    amount = money.format_eur(abs(inv["total_cents"])).replace("\u00a0", " ")
    if inv["kind"] == "storno":
        subject = translate("mail.storno_subject", lang, number=inv["number"])
        text = translate("mail.storno_text", lang, number=inv["number"], orig=data["cancels"]["number"])
    else:
        subject = translate("mail.invoice_subject", lang, number=inv["number"])
        text = translate("mail.invoice_text", lang, number=inv["number"], amount=amount)
    body = "\n".join([translate("mail.hello", lang, name=lead["client_name"]), "", text, "", _signature(conn, lang)])
    att = {"name": f"Rechnung-{inv['number']}.pdf", "mime": "application/pdf", "path": inv["pdf_path"]}
    return mailer.enqueue(conn, kind="invoice", ref=inv["number"], lead_id=inv["lead_id"], to=lead["client_email"],
                          subject=subject, body=body, attachments=[att], user_id=user_id)


def test(conn, to: str, lang: str, user_id=None) -> int | None:
    body = "\n".join([translate("mail.test_text", lang), "", _signature(conn, lang)])
    return mailer.enqueue(conn, kind="test", to=to, subject=translate("mail.test_subject", lang), body=body,
                          user_id=user_id)
