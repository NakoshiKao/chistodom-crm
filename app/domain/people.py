"""Мелочи для карточек: инициалы и цвет сотрудника, ссылка WhatsApp, «vor 3 Wochen»."""
import calendar
from datetime import date, datetime

AVATAR_COLORS = 8          # классы .av-0 … .av-7 в style.css


def initials(name: str | None) -> str:
    parts = [p for p in (name or "").replace("-", " ").split() if p[:1].isalpha()]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def avatar_color(user_id) -> int:
    """Свой цвет у каждого сотрудника, один и тот же на всех страницах."""
    return (int(user_id or 0) * 5) % AVATAR_COLORS


def wa_url(phone: str | None, text: str | None = None) -> str:
    """wa.me открывает чат WhatsApp с номером (в приложении на телефоне, WhatsApp Web на компьютере).
    text — готовое сообщение: оно уже стоит в поле ввода, остаётся нажать «Отправить»."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) < 8:
        return ""
    url = f"https://wa.me/{digits}"
    if text:
        from urllib.parse import quote
        url += "?text=" + quote(text, safe="")
    return url


def months_between(earlier: date, later: date) -> int:
    months = (later.year - earlier.year) * 12 + later.month - earlier.month
    if later.day < earlier.day:
        months -= 1
    return max(0, months)


def relative(when: datetime | None, now: datetime) -> tuple[str, int] | None:
    """Давность для подписи «vor 3 Wochen»: (единица, число). Для последних 2 недель — None
    (там понятнее дата и время)."""
    if when is None:
        return None
    days = (now - when).days
    if days < 14:
        return None
    if days < 60:
        return "weeks", days // 7
    months = months_between(when.date(), now.date())
    if months < 12:
        return "months", months
    return "years", months // 12


def minus_months(d: date, months: int) -> date:
    """Та же дата N месяцев назад (31 марта − 1 месяц = 28/29 февраля)."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    last = calendar.monthrange(y, m + 1)[1]
    return date(y, m + 1, min(d.day, last))
