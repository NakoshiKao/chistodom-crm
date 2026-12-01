"""Рабочее время: напоминание «15 минут без ответа» и метрика скорости ответа
считаются только в рабочие минуты (по умолчанию Пн–Сб 8:00–20:00, Берлин)."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from app.timeutil import TZ, UTC


@dataclass(frozen=True)
class WorkHours:
    days: frozenset          # ISO-дни недели: 1 = понедельник … 7 = воскресенье
    start: time
    end: time

    @classmethod
    def from_settings(cls, days: str, start: str, end: str) -> "WorkHours":
        day_set = frozenset(int(d) for d in str(days).split(",") if d.strip())
        return cls(day_set, time.fromisoformat(start), time.fromisoformat(end))

    def _window(self, day) -> tuple[datetime, datetime] | None:
        if day.isoweekday() not in self.days or self.start >= self.end:
            return None
        return (datetime.combine(day, self.start, tzinfo=TZ), datetime.combine(day, self.end, tzinfo=TZ))

    def is_open(self, dt: datetime) -> bool:
        loc = dt.astimezone(TZ)
        w = self._window(loc.date())
        return bool(w and w[0] <= loc < w[1])

    def add_minutes(self, dt: datetime, minutes: float) -> datetime:
        """Момент, когда пройдёт `minutes` рабочих минут после dt."""
        cur = dt.astimezone(TZ)
        left = timedelta(minutes=minutes)
        for _ in range(60):  # максимум 60 дней вперёд
            w = self._window(cur.date())
            if w and cur < w[1]:
                start = max(cur, w[0])
                avail = w[1] - start
                if left <= avail:
                    return (start + left).astimezone(UTC)
                left -= avail
            cur = datetime.combine(cur.date() + timedelta(days=1), time(0), tzinfo=TZ)
        return (cur + left).astimezone(UTC)

    def minutes_between(self, a: datetime, b: datetime) -> float:
        """Сколько рабочих минут прошло между a и b."""
        if b <= a:
            return 0.0
        total = timedelta()
        cur = a.astimezone(TZ)
        end = b.astimezone(TZ)
        while cur < end:
            w = self._window(cur.date())
            if w:
                s, e = max(cur, w[0]), min(end, w[1])
                if e > s:
                    total += e - s
            cur = datetime.combine(cur.date() + timedelta(days=1), time(0), tzinfo=TZ)
        return total.total_seconds() / 60
