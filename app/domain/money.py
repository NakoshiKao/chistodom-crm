"""Деньги: всё в центах (int), округление коммерческое (половина — вверх)."""
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def line_total(quantity: float, unit_price_cents: int) -> int:
    value = Decimal(str(quantity)) * Decimal(unit_price_cents)
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def calc_total(lines, discount_pct: int) -> dict:
    """lines: iterable of (quantity, unit_price_cents). Скидка — целые проценты 0..100."""
    if not 0 <= int(discount_pct) <= 100:
        raise ValueError("discount_pct must be 0..100")
    subtotal = sum(line_total(q, p) for q, p in lines)
    discount = int((Decimal(subtotal) * Decimal(int(discount_pct)) / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return {"subtotal": subtotal, "discount": discount, "total": subtotal - discount}


_EUR_CLEAN = re.compile(r"[\s€ ]|EUR", re.IGNORECASE)


def parse_eur(text) -> int:
    """'1.234,50' / '1234.50' / '80' / '12,5 €' → центы. ValueError при мусоре."""
    if text is None:
        raise ValueError("empty")
    s = _EUR_CLEAN.sub("", str(text))
    if not s:
        raise ValueError("empty")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")      # 1.234,50
        else:
            s = s.replace(",", "")                        # 1,234.50
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") == 1 and len(s.split(".")[1]) == 3:
        s = s.replace(".", "")                            # 1.234 — тысячи по-немецки
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError("bad number") from exc
    if value < 0 or value > Decimal("1000000"):
        raise ValueError("out of range")
    return int((value * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def format_eur(cents, lang: str = "de", symbol: bool = True) -> str:
    if cents is None:
        return "—"
    cents = int(cents)
    sign = "-" if cents < 0 else ""
    euros, rest = divmod(abs(cents), 100)
    sep = "." if lang == "de" else " "
    whole = f"{euros:,}".replace(",", sep)
    text = f"{sign}{whole},{rest:02d}"
    return f"{text} €" if symbol else text


def cents_to_input(cents) -> str:
    """Значение для поля ввода: 1234,50."""
    if cents is None:
        return ""
    return format_eur(cents, "de", symbol=False).replace(".", "")
