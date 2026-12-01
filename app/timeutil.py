"""Время: в базе — UTC, на экране — Europe/Berlin."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
UTC = timezone.utc
DB_FMT = "%Y-%m-%d %H:%M:%S"


def now_utc() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def now_db() -> str:
    return to_db(now_utc())


def to_db(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("naive datetime")
    return dt.astimezone(UTC).strftime(DB_FMT)


def from_db(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.strptime(value, DB_FMT).replace(tzinfo=UTC)


def local(dt: datetime | str | None) -> datetime | None:
    if isinstance(dt, str):
        dt = from_db(dt)
    return dt.astimezone(TZ) if dt else None


def today_local() -> date:
    return now_utc().astimezone(TZ).date()


def local_to_utc(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=TZ).astimezone(UTC)


def day_start_utc(d: date) -> datetime:
    return local_to_utc(d, time(0, 0))


def range_utc(d_from: date, d_to: date) -> tuple[str, str]:
    """Полуинтервал [начало d_from, начало d_to+1) в UTC-строках для запросов."""
    return to_db(day_start_utc(d_from)), to_db(day_start_utc(d_to + timedelta(days=1)))


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def parse_time(value: str | None) -> time | None:
    if not value:
        return None
    try:
        return time.fromisoformat(value.strip())
    except ValueError:
        return None
