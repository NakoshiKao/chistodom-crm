"""Проверка накладок в расписании мастера с запасом времени на дорогу."""
import math
from datetime import datetime, timedelta


def conflicts(start_a: datetime, dur_a: int, start_b: datetime, dur_b: int, buffer_min: int = 0) -> bool:
    """Пересекаются ли два выезда, если между ними нужен запас buffer_min минут.
    Выезды «встык» (10–12 и 12–14) при нулевом запасе пересечением не считаются."""
    buf = timedelta(minutes=max(0, buffer_min))
    end_a = start_a + timedelta(minutes=dur_a)
    end_b = start_b + timedelta(minutes=dur_b)
    return start_a < end_b + buf and start_b < end_a + buf


def default_duration(lines, minimum: int = 30, step: int = 15) -> int:
    """Длительность выезда по услугам: сумма (минуты за единицу × количество),
    округлённая вверх до шага, не меньше минимума. lines: (quantity, duration_min)."""
    total = sum(float(q) * int(d) for q, d in lines)
    total = max(minimum, total)
    return int(math.ceil(total / step) * step)
