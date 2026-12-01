from flask import Blueprint, abort, current_app, g, redirect, send_file, url_for

from app.auth import home_url, require
from app.db import get_db
from app.logic.photos import photo_path

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(home_url(g.user))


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
