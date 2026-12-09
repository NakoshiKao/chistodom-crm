from flask import Blueprint, abort, current_app, g, jsonify, redirect, request, send_file, url_for

from app.auth import STAFF, flash_t, home_url, require
from app.db import get_db
from app.logic import photos as P
from app.logic.photos import photo_path
from app.views.common import tr, wants_json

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


# ---------- фото мастера «до / после» ----------

def _job_photo_lead(lead_id: int):
    """Менеджеры — любая заявка; мастер — только своя назначенная (чужая выглядит как несуществующая)."""
    lead = get_db().execute("SELECT id, master_id, status FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if lead is None:
        abort(404)
    if g.user["role"] not in STAFF and (
            lead["master_id"] != g.user["id"] or lead["status"] not in ("scheduled", "done", "paid")):
        abort(404)
    return lead


def _photos_back(lead_id: int) -> str:
    if g.user["role"] in STAFF:
        return url_for("leads.detail", lead_id=lead_id) + "#photos"
    return url_for("master.lead", lead_id=lead_id) + "#photos"


@bp.route("/leads/<int:lead_id>/job-photos", methods=["POST"])
@require()
def job_photos_upload(lead_id):
    _job_photo_lead(lead_id)
    cfg = current_app.config
    files = [f.stream for f in request.files.getlist("photos") if f and f.filename]
    try:
        n = P.add_job_photos(get_db(), lead_id, request.form.get("kind", ""), files, upload_dir=cfg["UPLOAD_DIR"],
                             max_bytes=cfg["JOB_PHOTO_MAX_BYTES"], max_count=cfg["JOB_PHOTO_MAX_COUNT"],
                             user_id=g.user["id"])
    except P.PhotoError as exc:
        text = tr("photo.err_" + exc.code, n=cfg["JOB_PHOTO_MAX_COUNT"], mb=cfg["JOB_PHOTO_MAX_BYTES"] // 2**20)
        if wants_json():
            return jsonify({"ok": False, "message": text}), 400
        from flask import flash
        flash({"text": text}, "error")
        return redirect(_photos_back(lead_id))
    if wants_json():
        return jsonify({"ok": True, "saved": n})
    flash_t("photo.saved", n=n)
    return redirect(_photos_back(lead_id))


@bp.route("/leads/<int:lead_id>/job-photos/<int:photo_id>/hide", methods=["POST"])
@require()
def job_photo_hide(lead_id, photo_id):
    lead = _job_photo_lead(lead_id)
    db = get_db()
    photo = db.execute("SELECT * FROM lead_photos WHERE id = ? AND lead_id = ? AND removed_at IS NULL",
                       (photo_id, lead_id)).fetchone()
    if photo is None:
        abort(404)
    # мастер убирает только своё и только пока заказ не оплачен
    if g.user["role"] not in STAFF and (photo["user_id"] != g.user["id"] or lead["status"] == "paid"):
        abort(403)
    P.hide_job_photo(db, photo_id, g.user["id"])
    flash_t("photo.hidden")
    return redirect(_photos_back(lead_id))


@bp.route("/job-photo/<int:photo_id>")
@require()
def job_photo(photo_id):
    photo = get_db().execute("SELECT * FROM lead_photos WHERE id = ? AND removed_at IS NULL",
                             (photo_id,)).fetchone()
    if photo is None:
        abort(404)
    _job_photo_lead(photo["lead_id"])
    path = photo_path(current_app.config["UPLOAD_DIR"], photo["path"])
    if path is None:
        abort(404)
    resp = send_file(path, mimetype="image/jpeg", max_age=0)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp
