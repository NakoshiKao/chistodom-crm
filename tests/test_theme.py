"""Тёмная тема: скрипт подключён в CRM, но не в публичной форме; у каждого цвета есть тёмная пара."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "static" / "css" / "style.css").read_text(encoding="utf-8")
SAME_IN_BOTH = {"--radius", "--st-new", "--st-contacted", "--st-scheduled", "--st-done", "--st-paid", "--st-rejected"}


def block(selector):
    start = CSS.index(selector + " {")
    return CSS[start:CSS.index("}", start)]


def names(text):
    return set(re.findall(r"(--[a-z0-9-]+)\s*:", text))


def test_every_light_variable_has_dark_value():
    light, dark = names(block(":root")), names(block(':root[data-theme="dark"]'))
    assert light - SAME_IN_BOTH - dark == set()
    assert dark - light == set()


def test_no_hardcoded_backgrounds_left_in_crm_styles():
    # белый/серый фон, заданный прямо цветом, в тёмной теме дал бы светлое пятно
    body = CSS[CSS.index("/* ---------- Шапка"):CSS.index("/* ---------- Публичная форма")]
    assert re.findall(r"background(?:-color)?:\s*#(?:fff|f[0-9a-f]{5}|e[0-9a-f]{5})\b", body, re.I) == []


def test_crm_pages_load_theme_and_toggle(app, manager):
    html = manager.get("/leads/board").get_data(as_text=True)
    assert "js/theme.js" in html and "data-theme-toggle" in html
    head = html[:html.index("</head>")]
    assert "js/theme.js" in head            # в <head>, чтобы не мигало светлым
    login = app.test_client().get("/login").get_data(as_text=True)
    assert "js/theme.js" in login


def test_profile_has_three_options(manager):
    html = manager.get("/profile").get_data(as_text=True)
    for value in ("auto", "light", "dark"):
        assert f'name="theme" value="{value}"' in html
    assert "Darstellung" in html


def test_public_form_stays_light(app):
    html = app.test_client().get("/anfrage").get_data(as_text=True)
    assert "theme.js" not in html and "data-theme" not in html
