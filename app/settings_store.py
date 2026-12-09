"""Настройки, которые владелец меняет в интерфейсе (таблица settings)."""
from app.domain.workhours import WorkHours

DEFAULTS = {
    "work_days": "1,2,3,4,5,6",
    "work_start": "08:00",
    "work_end": "20:00",
    "travel_buffer_min": "30",
    "reminder_min": "15",
    # Сигналы на доске (app/domain/signals.py)
    "sig_new_warn_hours": "2",      # Neu: жёлтая метка «seit N Std.»
    "sig_new_alert_hours": "24",    # Neu: красная
    "sig_followup_days": "2",       # Kontaktiert: «Nachfassen» без контакта больше N дней
    "sig_payment_days": "3",        # Erledigt: «Zahlung offen» больше N дней
    "repeat_after_months": "12",    # «Пора напомнить»: месяцев после оплаты
    "route_start": "",              # «Маршрут на день»: откуда выезжают (пусто — от того места, где телефон)
    # Firmendaten для счетов. Пока это заглушки — на PDF крупно «MUSTER» (app/logic/invoices.py)
    "co_name": "ChistoDom Reinigungsservice (Muster)",
    "co_owner": "Inh. Max Mustermann",
    "co_street": "Musterstraße 1",
    "co_city": "28195 Bremen",
    "co_phone": "+49 421 0000000",
    "co_email": "info@chistodom.example",
    "co_tax_no": "60/000/00000",
    "co_vat_id": "",
    "co_bank": "Musterbank Bremen",
    "co_iban": "DE00 0000 0000 0000 0000 00",
    "co_bic": "",
    "inv_small_business": "0",      # 1 — Kleinunternehmer (§ 19 UStG), без НДС
    "inv_vat_rate": "19",
    "inv_payment_days": "14",
    "inv_note": "Vielen Dank für Ihren Auftrag!",
    "mail_enabled": "0",            # письма клиентам: включает владелец, когда почта настроена
    # Просьба об отзыве (WhatsApp): ссылка на страницу отзывов и текст. {name} — имя клиента, {link} — ссылка
    "review_url": "",
    "review_text_de": "Hallo {name}, vielen Dank für Ihren Auftrag! Wenn Sie mit der Reinigung zufrieden waren, "
                      "würden wir uns sehr über eine kurze Bewertung freuen: {link} – Herzliche Grüße, Ihr ChistoDom-Team",
    "review_text_ru": "Здравствуйте, {name}! Спасибо за заказ. Если вам понравилась чистка, будем очень рады "
                      "короткому отзыву: {link} — С уважением, команда ChistoDom",
    "job_last_client_reminders": "",
    "tg_group_chat_id": "",
    "tg_group_title": "",
    "tg_group_lang": "de",
    "tg_bot_username": "",
    "tg_update_offset": "0",
    "job_last_master_digest": "",
    "job_last_owner_summary": "",
}


def get(conn, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else DEFAULTS.get(key, "")


def get_int(conn, key: str) -> int:
    try:
        return int(get(conn, key))
    except ValueError:
        return int(DEFAULTS[key])


def set_(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def all_(conn) -> dict:
    data = dict(DEFAULTS)
    data.update({r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")})
    return data


def work_hours(conn) -> WorkHours:
    return WorkHours.from_settings(get(conn, "work_days"), get(conn, "work_start"), get(conn, "work_end"))
