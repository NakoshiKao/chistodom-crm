"""Ссылка на маршрут в Google Maps (открывается в приложении «Карты» на телефоне)."""
from urllib.parse import quote_plus

CITY = "Bremen"


def maps_url(lead) -> str:
    """Адрес выезда + индекс + город. Пустая строка, если адреса нет."""
    parts = [p for p in (lead["address"], lead["postal_code"]) if p]
    if not parts:
        return ""
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote_plus(", ".join(parts) + ", " + CITY)
