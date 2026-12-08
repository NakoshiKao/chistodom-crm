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


def button_url_ok(url: str) -> bool:
    """Telegram принимает в кнопке IP-адрес (в том числе 127.0.0.1) и обычный домен,
    но отклоняет `localhost` и имена без точки («Wrong HTTP URL»). Проверено 05.12.2026."""
    parts = urlparse(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." in host and not host.endswith((".local", ".localhost"))


def clean_markup(markup: dict | None) -> dict | None:
    """Убирает кнопки со ссылками, которые Telegram не примет (иначе не уйдёт всё сообщение)."""
    if not markup:
        return None
    rows = []
    for row in markup.get("inline_keyboard", []):
        row = [b for b in row if "url" not in b or button_url_ok(b["url"])]
        if row:
            rows.append(row)
    return {"inline_keyboard": rows} if rows else None


def send_message(token: str, chat_id, text: str, button_text: str | None = None, button_url: str | None = None,
                 reply_markup: dict | None = None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    markup = clean_markup(reply_markup)
    if markup:
        payload["reply_markup"] = markup
    elif button_url:
        if button_url_ok(button_url):
            payload["reply_markup"] = {"inline_keyboard": [[{"text": button_text or "CRM", "url": button_url}]]}
        else:
            payload["text"] = f"{text}\n\n{escape(button_text or '')}: {escape(button_url)}"
    return call(token, "sendMessage", payload)


def edit_message(token: str, chat_id, message_id: int, text: str, reply_markup: dict | None = None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    markup = clean_markup(reply_markup)
    if markup:
        payload["reply_markup"] = markup
    try:
        return call(token, "editMessageText", payload)
    except TelegramError as exc:
        if "message is not modified" in str(exc):      # нажали тот же период ещё раз
            return None
        raise
