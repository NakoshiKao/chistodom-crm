"""Тексты интерфейса: app/i18n/de.json (основной) и ru.json. Ключи плоские: 'leads.title'."""
import json
from pathlib import Path

LANGS = ("de", "ru")
DEFAULT_LANG = "de"
_DIR = Path(__file__).resolve().parent
_CACHE: dict[str, dict] = {}


def load(lang: str) -> dict:
    if lang not in _CACHE:
        _CACHE[lang] = json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return _CACHE[lang]


def translate(key: str, lang: str = DEFAULT_LANG, **kwargs) -> str:
    text = load(lang if lang in LANGS else DEFAULT_LANG).get(key)
    if text is None:
        text = load(DEFAULT_LANG).get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def pick_lang(accept_languages) -> str:
    """Язык из заголовка Accept-Language (для публичной формы)."""
    best = accept_languages.best_match(LANGS) if accept_languages else None
    return best or DEFAULT_LANG
