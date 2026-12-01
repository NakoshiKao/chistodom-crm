"""Общие помощники для страниц."""
from flask import flash, g, jsonify, request

from app.i18n import translate
from app.timeutil import local


def tr(key: str, **kwargs) -> str:
    return translate(key, g.get("lang", "de"), **kwargs)


def wants_json() -> bool:
    return request.is_json or request.accept_mimetypes.best == "application/json"


def lead_error_text(exc) -> str:
    if exc.code == "conflict":
        items = []
        for c in exc.info.get("conflicts", []):
            start = local(c["scheduled_at"])
            items.append(f"#{c['id']} {start:%d.%m. %H:%M} ({c['client_name']})")
        return tr("err.conflict", items=", ".join(items))
    return tr("err." + exc.code)


def fail(exc, status: int = 400):
    """Ответ на ошибку: JSON для fetch, флеш-сообщение для обычной формы."""
    text = lead_error_text(exc)
    if wants_json():
        body = {"ok": False, "code": exc.code, "message": text}
        if "need" in exc.info:
            body["need"] = exc.info["need"]
        return jsonify(body), (409 if exc.code == "conflict" else status)
    flash({"text": text}, "error")
    return None


def form_data() -> dict:
    if request.is_json:
        data = request.get_json(silent=True) or {}
        return {k: (str(v) if v is not None else "") for k, v in data.items()}
    return request.form.to_dict()


def int_arg(name: str, default=None):
    try:
        return int(request.args.get(name, ""))
    except ValueError:
        return default
