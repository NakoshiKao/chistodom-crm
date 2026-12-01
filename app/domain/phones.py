"""Телефоны приводятся к E.164, чтобы «0176 123 45 67» и «+49 176 1234567» были одним клиентом."""
import phonenumbers

DEFAULT_REGION = "DE"


def normalize(raw: str | None, region: str = DEFAULT_REGION) -> str | None:
    if not raw:
        return None
    raw = str(raw).strip()
    if raw.startswith("00"):
        raw = "+" + raw[2:]
    try:
        num = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not (phonenumbers.is_valid_number(num) or
            (phonenumbers.is_possible_number(num) and len(str(num.national_number)) >= 7)):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def pretty(e164: str | None) -> str:
    if not e164:
        return ""
    try:
        num = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return e164
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def search_digits(query: str) -> str:
    """Цифры для поиска по телефону: '0176 12' → '17612' (без ведущего 0 / кода страны)."""
    digits = "".join(ch for ch in query if ch.isdigit())
    if query.strip().startswith("+49") or query.strip().startswith("0049"):
        digits = digits[2:] if query.strip().startswith("+") else digits[4:]
    return digits.lstrip("0")
