"""Сборка Flask-приложения CRM «ЧистоДом»."""
import json
import logging

from flask import Flask, g, render_template, request, session
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from app import db
from app.config import load_config
from app.i18n import DEFAULT_LANG, LANGS, translate
from app.i18n import load as load_lang

csrf = CSRFProtect()


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.update(load_config(overrides))
    for key in ("DATA_DIR", "UPLOAD_DIR", "BACKUP_DIR", "LOG_DIR", "TMP_DIR"):
        app.config[key].mkdir(parents=True, exist_ok=True)

    if app.config["BEHIND_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # APScheduler пишет строку на каждый запуск задачи (раз в 5 с) — в журнале нужны только сбои
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    csrf.init_app(app)
    db.init_app(app)

    from app import auth
    from app.views import (
        clients,
        dashboard,
        importer,
        invoices,
        leads,
        main,
        master,
        profile,
        public,
        reviews,
        schedule,
        services,
        settings,
        users,
    )
    for module in (auth, main, leads, clients, schedule, master, services, users, settings,
                   dashboard, public, importer, profile, invoices, reviews):
        app.register_blueprint(module.bp)

    app.before_request(auth.load_user)
    app.before_request(_pick_lang)
    app.after_request(_security_headers)
    _register_template_helpers(app)
    _register_errors(app)
    _register_cli(app)
    return app


def _pick_lang():
    lang = session.get("lang")
    if g.get("user"):
        lang = g.user["lang"]
    g.lang = lang if lang in LANGS else DEFAULT_LANG


def _security_headers(resp):
    embeddable = getattr(g, "embeddable", False)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.is_secure:      # за nginx с HTTPS (BEHIND_PROXY=1): браузер больше не пробует http
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    frame = "*" if embeddable else "'none'"
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        f"object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors {frame}",
    )
    if not embeddable:
        resp.headers.setdefault("X-Frame-Options", "DENY")
    return resp


def _register_template_helpers(app):
    from app.domain import money, phones
    from app.timeutil import local

    def t(key, **kwargs):
        return translate(key, g.get("lang", DEFAULT_LANG), **kwargs)

    def dt(value, fmt="%d.%m.%Y %H:%M"):
        loc = local(value)
        return loc.strftime(fmt) if loc else ""

    def eur(cents):
        return money.format_eur(cents, g.get("lang", DEFAULT_LANG))

    def qty(value):
        if value is None:
            return ""
        value = float(value)
        text = f"{value:g}" if value != int(value) else str(int(value))
        return text.replace(".", ",")

    def js_texts(*prefixes):
        """Тексты для JavaScript: кладутся в <script type="application/json">."""
        data = load_lang(g.get("lang", DEFAULT_LANG))
        base = load_lang(DEFAULT_LANG)
        merged = {k: data.get(k, v) for k, v in base.items() if k.startswith(prefixes)}
        return json.dumps(merged, ensure_ascii=False).replace("</", "<\\/")

    def reject_label(reason):
        from app.logic.leads import reject_reason_label
        return reject_reason_label(reason, t)

    def wish_text(lead):
        from app.domain import wish
        return wish.describe(lead, translate, g.get("lang", DEFAULT_LANG))

    def audit_value(field, value):
        from app.db import get_db
        from app.logic import audit
        return audit.format_value(get_db(), field, value, t, dt, eur)

    def audit_label(field):
        from app.logic import audit
        return t(audit.LABELS.get(field, field))

    def avatar(user_id, name, label=""):
        """Кружок с инициалами; цвет закреплён за сотрудником."""
        from markupsafe import Markup, escape

        from app.domain import people
        if not user_id:
            return ""
        title = f"{label}: {name}" if label else (name or "")
        return Markup('<span class="avatar av-{}" title="{}" aria-label="{}">{}</span>').format(
            people.avatar_color(user_id), escape(title), escape(title), people.initials(name))

    def card_date(value, with_time=True):
        """Дата на карточке: в этом году без года, в прошлые годы — с годом."""
        from app.timeutil import today_local
        loc = local(value)
        if not loc:
            return ""
        if loc.year != today_local().year:
            return loc.strftime("%d.%m.%Y")
        return loc.strftime("%d.%m. %H:%M" if with_time else "%d.%m.")

    def ago(value):
        """«vor 3 Wochen» для дат старше двух недель, иначе пусто."""
        from app.domain import people
        from app.timeutil import from_db, now_utc
        rel = people.relative(from_db(value) if isinstance(value, str) else value, now_utc())
        if rel is None:
            return ""
        unit, n = rel
        return t(f"rel.{unit}" + ("_one" if n == 1 else ""), n=n)

    def wa_url(phone_value):
        from app.domain import people
        return people.wa_url(phone_value)

    def maps_url(lead):
        from app.domain import maps
        return maps.maps_url(lead)

    def wish_times():
        from app import settings_store as S
        from app.db import get_db
        from app.domain import wish
        wh = S.work_hours(get_db())
        return wish.time_options(wh.start, wh.end)

    app.jinja_env.globals.update(
        wish_text=wish_text, wish_times=wish_times, audit_value=audit_value, audit_label=audit_label,
        avatar=avatar, card_date=card_date, ago=ago, wa_url=wa_url, maps_url=maps_url,
        t=t, reject_label=reject_label, dt=dt, eur=eur, qty=qty, phone=phones.pretty, js_texts=js_texts,
        cents_input=money.cents_to_input, line_total=money.line_total, LANGS=LANGS,
    )


def _register_errors(app):
    def page(code, key):
        return render_template("errors/error.html", code=code, key=key), code

    app.register_error_handler(403, lambda e: page(403, "error.403"))
    app.register_error_handler(404, lambda e: page(404, "error.404"))
    app.register_error_handler(413, lambda e: page(413, "error.413"))
    app.register_error_handler(429, lambda e: page(429, "error.429"))
    app.register_error_handler(CSRFError, lambda e: page(400, "error.csrf"))


def _register_cli(app):
    import click

    from app.auth import create_user, password_ok

    @app.cli.command("create-admin")
    @click.option("--name", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_admin(name, email, password):
        """Создать владельца (admin)."""
        if not password_ok(password):
            raise click.ClickException("Password must be at least 8 characters")
        conn = db.connect(app.config["DATABASE"])
        try:
            create_user(conn, name, email, password, "admin")
        finally:
            conn.close()
        click.echo("OK")

    @app.cli.command("reset-2fa")
    @click.argument("email")
    def reset_2fa(email):
        """Выключить вход в два шага и снять блокировку (если потерян телефон)."""
        conn = db.connect(app.config["DATABASE"])
        try:
            cur = conn.execute("UPDATE users SET totp_secret = NULL, totp_last_step = NULL WHERE email = ?",
                               (email.strip().lower(),))
            conn.execute("DELETE FROM login_failures WHERE email = ?", (email.strip().lower(),))
        finally:
            conn.close()
        if not cur.rowcount:
            raise click.ClickException("No such user")
        click.echo("OK")

    @app.cli.command("migrate-down")
    @click.option("--to", "to", default=None, help="Roll back everything newer than this number, e.g. 003")
    @click.option("--steps", default=1, show_default=True, help="How many latest migrations to roll back")
    @click.option("--yes", is_flag=True, help="Do not ask for confirmation")
    def migrate_down_cmd(to, steps, yes):
        """Откатить миграции. Перед откатом делается резервная копия базы и фото."""
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(app.root_path).parent))
        from scripts.backup import make_backup

        path = app.config["DATABASE"]
        try:
            plan = db.migrate_down(path, to=to, steps=steps, dry_run=True)
        except (RuntimeError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
        if not plan:
            click.echo("Nothing to roll back")
            return
        click.echo("Will roll back: " + ", ".join(plan))
        if not yes:
            click.confirm("Continue?", abort=True)
        archive = make_backup(path, app.config["UPLOAD_DIR"], app.config["BACKUP_DIR"])
        click.echo(f"Backup: {archive}")
        done = db.migrate_down(path, to=to, steps=steps)
        click.echo("Rolled back: " + ", ".join(done))
        click.echo("Note: starting the CRM with the current code applies them again - deploy the older code first.")
