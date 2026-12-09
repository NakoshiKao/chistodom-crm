"""Ссылка на маршрут в Google Maps (открывается в приложении «Карты» на телефоне)."""
from urllib.parse import quote_plus, urlencode

CITY = "Bremen"


def maps_url(lead) -> str:
    """Адрес выезда + индекс + город. Пустая строка, если адреса нет."""
    parts = [p for p in (lead["address"], lead["postal_code"]) if p]
    if not parts:
        return ""
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote_plus(", ".join(parts) + ", " + CITY)

ROUTE_MAX_STOPS = 10     # Google Maps: цель + до 9 промежуточных точек


def _place(row) -> str:
    parts = [p for p in (row["address"], row["postal_code"]) if p]
    return ", ".join(parts) + ", " + CITY if parts else ""


def day_route(rows, origin: str = "") -> dict | None:
    """Маршрут на день через все выезды по порядку (rows уже отсортированы по времени).
    Выезды без адреса пропускаем. Начало — origin (например, склад) или, если пусто, где сейчас телефон.
    Возвращает {'url', 'stops', 'skipped'} или None, если адресов меньше двух — тогда хватает обычной ссылки."""
    places = [p for p in (_place(r) for r in rows) if p]
    if len(places) < 2:
        return None
    skipped = max(0, len(places) - ROUTE_MAX_STOPS)
    places = places[:ROUTE_MAX_STOPS]
    params = {"api": "1", "destination": places[-1], "travelmode": "driving"}
    if origin.strip():
        params["origin"] = origin.strip()
    params["waypoints"] = "|".join(places[:-1])
    return {"url": "https://www.google.com/maps/dir/?" + urlencode(params), "stops": len(places), "skipped": skipped}
