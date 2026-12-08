"""Пожелание клиента по времени выезда: период дат («со среды по пятницу») и окно по времени («с 15 до 17»).
Все части необязательные. Чистая логика без Flask."""
from datetime import date, datetime, time, timedelta

FIELDS = ("preferred_date", "preferred_date_to", "preferred_time_from", "preferred_time_to")
MAX_SPAN_DAYS = 31
STEP_MIN = 30


class WishError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code          # ключ перевода: err.<code>


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise WishError("wish_date") from None


def _time(value):
    if not value:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise WishError("wish_time") from None


def parse(data, today: date | None = None) -> dict:
    """Поля формы → значения для базы. today задан (публичная форма) — дата не может быть в прошлом."""
    raw = {k: (data.get(k) or "").strip() for k in FIELDS}
    d_from, d_to = _date(raw["preferred_date"]), _date(raw["preferred_date_to"])
    t_from, t_to = _time(raw["preferred_time_from"]), _time(raw["preferred_time_to"])
    if d_to and not d_from:
        d_from = d_to
    if d_from and d_to:
        if d_to < d_from:
            raise WishError("wish_date_order")
        if (d_to - d_from).days > MAX_SPAN_DAYS:
            raise WishError("wish_date_span")
        if d_to == d_from:
            d_to = None
    if today and d_from and d_from < today:
        raise WishError("wish_date_past")
    if t_from and t_to and t_to <= t_from:
        raise WishError("wish_time_order")
    return {
        "preferred_date": d_from.isoformat() if d_from else None,
        "preferred_date_to": d_to.isoformat() if d_to else None,
        "preferred_time_from": t_from.strftime("%H:%M") if t_from else None,
        "preferred_time_to": t_to.strftime("%H:%M") if t_to else None,
    }


def _get(lead, key):
    try:
        return lead[key]
    except (KeyError, IndexError):
        return None


def describe(lead, translate, lang) -> str:
    """«Ср, 09.12. – Пт, 11.12. · 15:00–17:00». Пустая строка, если пожелания нет."""
    def day(iso):
        d = date.fromisoformat(iso)
        return f"{translate(f'weekday.short.{d.isoweekday()}', lang)}, {d:%d.%m.}"

    d_from, d_to = _get(lead, "preferred_date"), _get(lead, "preferred_date_to")
    t_from, t_to = _get(lead, "preferred_time_from"), _get(lead, "preferred_time_to")
    parts = []
    if d_from:
        parts.append(day(d_from) + (f" – {day(d_to)}" if d_to else ""))
    if t_from and t_to:
        times = f"{t_from}–{t_to}"
    elif t_from:
        times = translate("wish.after", lang, time=t_from)
    elif t_to:
        times = translate("wish.before", lang, time=t_to)
    else:
        times = ""
    if times:
        parts.append(times if d_from else f"{translate('wish.any_day', lang)}, {times}")
    return " · ".join(parts)


def time_options(start: time, end: time, step: int = STEP_MIN) -> list[str]:
    """Варианты для выпадающих списков «с / до»: рабочее время с шагом 30 минут."""
    out, cur = [], datetime.combine(date.min, start)
    stop = datetime.combine(date.min, end)
    while cur <= stop:
        out.append(cur.strftime("%H:%M"))
        cur += timedelta(minutes=step)
    return out
