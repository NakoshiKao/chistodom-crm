from flask import Blueprint, abort, current_app, g, jsonify, redirect, send_file, url_for

from app.auth import home_url, require
from app.db import get_db
from app.logic.photos import photo_path

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(home_url(g.user))


# ---------- PWA: CRM устанавливается на телефон как приложение ----------

@bp.route("/manifest.webmanifest")
def manifest():
    """Без входа: браузер запрашивает манифест без cookie."""
    from app.i18n import translate
    lang = g.lang
    resp = jsonify({
        "name": translate("app.name", lang),
        "short_name": translate("app.company", lang),
        "description": translate("auth.subtitle", lang),
        "lang": lang,
        "start_url": "/?source=pwa",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#f4f6f9",
        "theme_color": "#2457d6",
        "icons": [
            {"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": url_for("static", filename="icons/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": url_for("static", filename="icons/maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    })
    resp.mimetype = "application/manifest+json"
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@bp.route("/sw.js")
def service_worker():
    """Отдаём из корня сайта: service worker управляет только страницами в своей папке и ниже."""
    resp = send_file(current_app.static_folder + "/sw.js", mimetype="application/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/healthz")
def healthz():
    get_db().execute("SELECT 1").fetchone()
    return {"ok": True}


@bp.route("/photo/<int:lead_id>/<int:n>")
@require()
def photo(lead_id, n):
    """Фото заявки: видят менеджеры, владелец и мастер этой заявки."""
    import json
    lead = get_db().execute("SELECT master_id, photos FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        abort(404)
    if g.user["role"] == "master" and lead["master_id"] != g.user["id"]:
        abort(404)
    photos = json.loads(lead["photos"] or "[]")
    if not 0 <= n < len(photos):
        abort(404)
    path = photo_path(current_app.config["UPLOAD_DIR"], photos[n])
    if path is None:
        abort(404)
    resp = send_file(path, mimetype="image/jpeg", max_age=0)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp
