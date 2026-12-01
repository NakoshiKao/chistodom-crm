"""Прямые запросы к Telegram Bot API (без сторонних обёрток)."""
import ipaddress
from html import escape
from urllib.parse import urlparse

import requests

API = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(Exception):
    pass


def call(token: str, method: str, payload: dict | None = None, timeout: float = 15):
    try:
        resp = requests.post(API.format(token=token, method=method), json=payload or {}, timeout=timeout)
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise TelegramError(type(exc).__name__) from exc   # без текста: в нём может быть URL с токеном
    if not data.get("ok"):
        raise TelegramError(f"{data.get('error_code')}: {data.get('description')}")
    return data["result"]


def is_public_url(url: str) -> bool:
    """Telegram не принимает кнопки со ссылками на localhost и внутренние адреса."""
    host = urlparse(url).hostname or ""
    if host in ("localhost", "") or host.endswith(".local"):
        return False
    try:
        return not ipaddress.ip_address(host).is_private and not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def send_message(token: str, chat_id, text: str, button_text: str | None = None, button_url: str | None = None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if button_url:
        if is_public_url(button_url):
            payload["reply_markup"] = {"inline_keyboard": [[{"text": button_text or "CRM", "url": button_url}]]}
        else:
            payload["text"] = f"{text}\n\n{escape(button_text or '')}: {escape(button_url)}"
    return call(token, "sendMessage", payload)
