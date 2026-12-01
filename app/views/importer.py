"""Импорт клиентов из Excel с предпросмотром (только владелец)."""
import json
import secrets

from flask import Blueprint, current_app, redirect, render_template, request, send_from_directory, session, url_for

from app.auth import flash_t, require
from app.config import BASE_DIR
from app.db import get_db
from app.logic import importer as I

bp = Blueprint("importer", __name__)


def _tmp(token: str):
    return current_app.config["TMP_DIR"] / f"import_{token}.json"


@bp.route("/import", methods=["GET", "POST"])
@require("admin")
def index():
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename.lower().endswith(".xlsx"):
            flash_t("err.import_bad_file", "error")
            return redirect(url_for("importer.index"))
        try:
            result = I.parse(get_db(), file.stream)
        except I.ImportError_ as exc:
            flash_t("err." + exc.code, "error")
            return redirect(url_for("importer.index"))
        token = secrets.token_hex(16)
        _tmp(token).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        session["import_token"] = token
        return redirect(url_for("importer.preview"))
    return render_template("admin/import.html")


@bp.route("/import/preview", methods=["GET", "POST"])
@require("admin")
def preview():
    token = session.get("import_token")
    path = _tmp(token) if token else None
    if not path or not path.exists():
        return redirect(url_for("importer.index"))
    result = json.loads(path.read_text(encoding="utf-8"))
    if request.method == "POST":
        added = I.apply(get_db(), result["rows"])
        path.unlink(missing_ok=True)
        session.pop("import_token", None)
        flash_t("msg.imported", n=added)
        return redirect(url_for("clients.index"))
    return render_template("admin/import_preview.html", result=result)


@bp.route("/import/sample.xlsx")
@require("admin")
def sample():
    return send_from_directory(BASE_DIR / "samples", "kunden_import_beispiel.xlsx", as_attachment=True)
