"""Публичная форма заявки /anfrage (отдельная страница и iframe для чужого сайта).

Защита: honeypot-поле, не больше 3 заявок с одного IP за 10 минут, подписанный токен формы
(форму нельзя отправить без загрузки страницы или быстрее, чем за 2 секунды).
CSRF-cookie здесь не используем: в iframe на чужом сайте браузеры не передают cookie,
а сама форма анонимная — подделывать за пользователя нечего.
"""
from datetime import timedelta

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app import csrf, mailer
from app import settings_store as S
from app.db import get_db, transaction
from app.domain import phones, wish
from app.i18n import LANGS, pick_lang
from app.logic import leads as L
from app.logic.photos import PhotoError, delete_photos, save_photo
from app.timeutil import now_db, now_utc, to_db, today_local

bp = Blueprint("public", __name__)
HONEYPOT = "website"


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="public-form")


def _form_lang():
    lang = request.args.get("lang") or request.form.get("lang")
    if lang not in LANGS:
        lang = session.get("lang") or pick_lang(request.accept_languages)
    g.lang = lang
    return lang


def _ctx(values=None, errors=None):
    db = get_db()
    return {
        "services": db.execute("SELECT * FROM services WHERE is_active = 1 ORDER BY sort, title").fetchall(),
        "values": values or {}, "errors": errors or [], "embed": request.values.get("embed") == "1",
        "token": _serializer().dumps({"t": now_utc().timestamp()}), "lang": g.lang,
        "checked": set(request.form.getlist("services")), "min_date": today_local().isoformat(),
        "max_photos": current_app.config["PHOTO_MAX_COUNT"],
    }


def _check_token(token) -> bool:
    try:
        data = _serializer().loads(token or "", max_age=6 * 3600)
    except (BadSignature, SignatureExpired):
        return False
    age = now_utc().timestamp() - float(data.get("t", 0))
    return age >= current_app.config["FORM_MIN_SECONDS"]


def _rate_limited(db, ip) -> bool:
    window = to_db(now_utc() - timedelta(minutes=current_app.config["FORM_RATE_WINDOW_MIN"]))
    n = db.execute("SELECT COUNT(*) FROM form_hits WHERE ip = ? AND created_at >= ?", (ip, window)).fetchone()[0]
    return n >= current_app.config["FORM_RATE_LIMIT"]


@bp.route("/anfrage", methods=["GET", "POST"])
@csrf.exempt
def form():
    g.embeddable = True
    _form_lang()
    if request.method == "GET":
        return render_template("public/form.html", **_ctx())

    db = get_db()
    embed = request.form.get("embed") == "1"
    if request.form.get(HONEYPOT):
        # Бот заполнил скрытое поле — делаем вид, что всё прошло
        return redirect(url_for("public.thanks", embed=1 if embed else None, lang=g.lang))

    ip = request.remote_addr or "?"
    if _rate_limited(db, ip):
        abort(429)

    values = request.form.to_dict()
    errors = []
    if not _check_token(values.get("token")):
        errors.append("form.err_token")
    name = values.get("name", "").strip()[:120]
    phone = phones.normalize(values.get("phone"))
    district = values.get("postal_code", "").strip()[:60]
    email = values.get("email", "").strip()[:200]
    comment = values.get("comment", "").strip()[:2000]
    service_ids = [int(s) for s in request.form.getlist("services") if s.isdigit()]
    if not name:
        errors.append("form.err_name")
    if not phone:
        errors.append("form.err_phone")
    if not district:
        errors.append("form.err_district")
    if email and not mailer.valid(email):
        errors.append("form.err_email")
    if not service_ids:
        errors.append("form.err_services")
    try:
        wish_fields = wish.parse(values, today=today_local())
    except wish.WishError as exc:
        errors.append("err." + exc.code)
        wish_fields = {}
    if not values.get("consent"):
        errors.append("form.err_consent")
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if len(files) > current_app.config["PHOTO_MAX_COUNT"]:
        errors.append("form.err_photo_count")
    if errors:
        return render_template("public/form.html", **_ctx(values, errors)), 400

    saved = []
    try:
        for f in files:
            saved.append(save_photo(f.stream, current_app.config["UPLOAD_DIR"], current_app.config["PHOTO_MAX_BYTES"]))
    except PhotoError as exc:
        delete_photos(current_app.config["UPLOAD_DIR"], saved)
        return render_template("public/form.html", **_ctx(values, ["form.err_" + exc.code])), 400

    with transaction(db, immediate=True):
        if _rate_limited(db, ip):          # повторная проверка внутри транзакции
            delete_photos(current_app.config["UPLOAD_DIR"], saved)
            abort(429)
        db.execute("INSERT INTO form_hits(ip, created_at) VALUES (?, ?)", (ip, now_db()))
        client_id, _ = L.find_or_create_client(db, name=name, phone=phone, postal_code=district, email=email or None)
        # на каком языке заполнили форму — на том и письма (если язык ещё не выбран)
        db.execute("UPDATE clients SET lang = COALESCE(lang, ?) WHERE id = ?", (g.lang, client_id))
        L.create_lead(db, client_id=client_id, source="website", services=[(s, 1) for s in service_ids],
                      comment=comment or None, postal_code=district, **wish_fields, photos=saved,
                      notify_group=True, group_lang=S.get(db, "tg_group_lang"))
    return redirect(url_for("public.thanks", embed=1 if embed else None, lang=g.lang))


@bp.route("/anfrage/danke")
def thanks():
    g.embeddable = True
    _form_lang()
    return render_template("public/thanks.html", embed=request.args.get("embed") == "1")


# Старый адрес формы (до 09.12.2026): ссылки и iframe, вставленные раньше, продолжают работать.
# 308 сохраняет POST — форма, открытая до переименования, отправится без ошибки.
@bp.route("/zayavka", methods=["GET", "POST"])
@csrf.exempt
def form_old():
    qs = request.query_string.decode()
    return redirect(url_for("public.form") + (f"?{qs}" if qs else ""), 308 if request.method == "POST" else 301)


@bp.route("/zayavka/danke")
def thanks_old():
    qs = request.query_string.decode()
    return redirect(url_for("public.thanks") + (f"?{qs}" if qs else ""), 301)


@bp.route("/datenschutz")
def privacy():
    g.embeddable = True
    _form_lang()
    return render_template("public/privacy.html", embed=request.args.get("embed") == "1")
