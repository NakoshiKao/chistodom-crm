"""Сигналы на карточках доски: что ждёт слишком долго.

Чистая логика без базы и Flask: на входе строка заявки, текущее время и пороги из Настроек.

- Neu: сколько ждёт с момента поступления («seit 5 Std.»); жёлтый с 2 ч, красный после 24 ч.
- Kontaktiert: «Nachfassen», если с последнего контакта прошло больше N дней (по умолчанию 2)
  или наступила дата «связаться снова», назначенная в журнале контактов.
- Termin vereinbart: «Termin vorbei», если выезд уже закончился (начало + длительность), а статус не сменили.
- Erledigt: «Zahlung offen seit X Tagen», если выполнено больше N дней назад (по умолчанию 3) и не оплачено.

Время считается по часам (не рабочим), от момента, когда заявка встала в текущий статус.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.timeutil import from_db

WARN = "warn"
DANGER = "danger"


@dataclass(frozen=True)
class Thresholds:
    new_warn_hours: int = 2
    new_alert_hours: int = 24
    followup_days: int = 2
    payment_due_days: int = 3

    @classmethod
    def from_settings(cls, get_int) -> "Thresholds":
        return cls(get_int("sig_new_warn_hours"), get_int("sig_new_alert_hours"),
                   get_int("sig_followup_days"), get_int("sig_payment_days"))


@dataclass(frozen=True)
class Signal:
    kind: str            # waiting | followup | followup_planned | appointment_over | payment_open
    level: str | None    # warn | danger | None (просто информация)
    hours: int = 0
    days: int = 0
    on: date | None = None


def _get(lead, key):
    try:
        return lead[key]
    except (KeyError, IndexError):
        return None


def since(lead) -> datetime | None:
    """Когда заявка встала в текущий статус (у старых записей без поля — дата создания)."""
    return from_db(_get(lead, "status_changed_at")) or from_db(_get(lead, "created_at"))


def for_lead(lead, now: datetime, today: date, th: Thresholds) -> Signal | None:
    status = _get(lead, "status")
    if status == "new":
        start = from_db(_get(lead, "created_at")) or since(lead)
        if start is None:
            return None
        waited = now - start
        hours = int(waited.total_seconds() // 3600)
        if waited < timedelta(hours=th.new_warn_hours):
            return None
        level = DANGER if waited > timedelta(hours=th.new_alert_hours) else WARN
        return Signal("waiting", level, hours=hours, days=hours // 24)

    if status == "contacted":
        planned = _get(lead, "next_contact_on")
        if planned:
            planned_on = date.fromisoformat(planned)
            if today >= planned_on:
                return Signal("followup", WARN, on=planned_on, days=(today - planned_on).days)
            return Signal("followup_planned", None, on=planned_on)
        times = [t for t in (from_db(_get(lead, "last_contact_at")), since(lead)) if t]
        if not times:
            return None
        quiet = now - max(times)
        if quiet > timedelta(days=th.followup_days):
            return Signal("followup", WARN, days=quiet.days)
        return None

    if status == "scheduled":
        start = from_db(_get(lead, "scheduled_at"))
        if start is None:
            return None
        end = start + timedelta(minutes=_get(lead, "duration_min") or 0)
        if now > end:
            return Signal("appointment_over", DANGER, hours=int((now - end).total_seconds() // 3600))
        return None

    if status == "done":
        done_at = from_db(_get(lead, "completed_at")) or since(lead)
        if done_at is None:
            return None
        open_for = now - done_at
        if open_for > timedelta(days=th.payment_due_days):
            return Signal("payment_open", DANGER, days=open_for.days)
        return None
    return None
