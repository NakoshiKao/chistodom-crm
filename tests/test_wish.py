"""Пожелание клиента по времени: период дат и окно «с … до …»."""
import re
from datetime import date, time, timedelta

import pytest

from app.domain import wish
from app.i18n import translate
from app.timeutil import today_local
from tests.conftest import make_lead
from tests.test_public_form import submit


# ---------- чистая логика ----------

def test_parse_full_window():
    w = wish.parse({"preferred_date": "2026-12-09", "preferred_date_to": "2026-12-11",
                    "preferred_time_from": "15:00", "preferred_time_to": "17:00"})
    assert w == {"preferred_date": "2026-12-09", "preferred_date_to": "2026-12-11",
                 "preferred_time_from": "15:00", "preferred_time_to": "17:00"}


def test_parse_everything_optional():
    assert wish.parse({}) == dict.fromkeys(wish.FIELDS)


def test_parse_normalizes():
    # только «по» → один день; «по» = «с» → один день
    assert wish.parse({"preferred_date_to": "2026-12-11"})["preferred_date"] == "2026-12-11"
    w = wish.parse({"preferred_date": "2026-12-11", "preferred_date_to": "2026-12-11"})
    assert w["preferred_date_to"] is None


@pytest.mark.parametrize("data, code", [
    ({"preferred_date": "2026-12-11", "preferred_date_to": "2026-12-09"}, "wish_date_order"),
    ({"preferred_date": "2026-12-01", "preferred_date_to": "2027-01-15"}, "wish_date_span"),
    ({"preferred_time_from": "17:00", "preferred_time_to": "15:00"}, "wish_time_order"),
    ({"preferred_time_from": "15:00", "preferred_time_to": "15:00"}, "wish_time_order"),
    ({"preferred_date": "11.12.2026"}, "wish_date"),
    ({"preferred_time_from": "abends"}, "wish_time"),
])
def test_parse_errors(data, code):
    with pytest.raises(wish.WishError) as exc:
        wish.parse(data)
    assert exc.value.code == code


def test_parse_past_only_for_public_form():
    data = {"preferred_date": "2026-12-01"}
    assert wish.parse(data)["preferred_date"] == "2026-12-01"           # менеджер — можно
    with pytest.raises(wish.WishError):
        wish.parse(data, today=date(2026, 12, 8))                         # клиент — нельзя


@pytest.mark.parametrize("lead, de, ru", [
    ({"preferred_date": "2026-12-09", "preferred_date_to": "2026-12-11",
      "preferred_time_from": "15:00", "preferred_time_to": "17:00"},
     "Mi, 09.12. – Fr, 11.12. · 15:00–17:00", "Ср, 09.12. – Пт, 11.12. · 15:00–17:00"),
    ({"preferred_date": "2026-12-09"}, "Mi, 09.12.", "Ср, 09.12."),
    ({"preferred_time_from": "15:00"}, "jeder Tag, ab 15:00", "любой день, с 15:00"),
    ({"preferred_date": "2026-12-09", "preferred_time_to": "12:00"}, "Mi, 09.12. · bis 12:00", "Ср, 09.12. · до 12:00"),
    ({}, "", ""),
])
def test_describe(lead, de, ru):
    assert wish.describe(lead, translate, "de") == de
    assert wish.describe(lead, translate, "ru") == ru


def test_time_options():
    opts = wish.time_options(time(8, 0), time(10, 0))
    assert opts == ["08:00", "08:30", "09:00", "09:30", "10:00"]


# ---------- форма на сайте ----------

def _future(days):
    return (today_local() + timedelta(days=days)).isoformat()


def test_public_form_saves_window_and_notifies(app, db):
    r = submit(app.test_client(), app, preferred_date=_future(1), preferred_date_to=_future(3),
               preferred_time_from="15:00", preferred_time_to="17:00")
    assert r.status_code == 302
    lead = db.execute("SELECT * FROM leads").fetchone()
    assert (lead["preferred_date"], lead["preferred_date_to"]) == (_future(1), _future(3))
    assert (lead["preferred_time_from"], lead["preferred_time_to"]) == ("15:00", "17:00")
    text = db.execute("SELECT text FROM outbox WHERE target = 'group'").fetchone()["text"]
    assert "🕒" in text and "15:00–17:00" in text


@pytest.mark.parametrize("over, msg", [
    ({"preferred_date": "2020-01-01"}, "Vergangenheit"),
    ({"preferred_date": "{d3}", "preferred_date_to": "{d1}"}, "„bis“"),
    ({"preferred_time_from": "17:00", "preferred_time_to": "15:00"}, "Uhrzeit „bis“"),
])
def test_public_form_window_errors(app, db, over, msg):
    over = {k: v.format(d1=_future(1), d3=_future(3)) for k, v in over.items()}
    r = submit(app.test_client(), app, **over)
    assert r.status_code == 400 and msg in r.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0


def test_public_form_shows_time_selects_from_work_hours(app):
    page = app.test_client().get("/zayavka").get_data(as_text=True)
    times = re.findall(r'<option value="(\d\d:\d\d)"', page)
    assert times[0] == "08:00" and times[-1] == "20:00" and "15:30" in times


# ---------- менеджер ----------

def test_manager_edits_window_and_sees_it(app, db, manager):
    lid = make_lead(app, db)
    r = manager.post(f"/leads/{lid}/details", data={
        "source": "phone", "postal_code": "28195", "preferred_date": "2026-12-16",
        "preferred_date_to": "2026-12-18", "preferred_time_from": "15:00", "preferred_time_to": "17:00"})
    assert r.status_code == 302
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "Mi, 16.12. – Fr, 18.12. · 15:00–17:00" in page
    assert 'name="time" step="900" required value="15:00"' in page          # время выезда по умолчанию


def test_manager_window_error_not_saved(app, db, manager):
    lid = make_lead(app, db)
    manager.post(f"/leads/{lid}/details", data={"source": "phone", "preferred_time_from": "18:00",
                                                "preferred_time_to": "09:00"})
    assert db.execute("SELECT preferred_time_from FROM leads WHERE id = ?", (lid,)).fetchone()[0] is None


def test_manager_new_lead_with_window(app, db, manager):
    r = manager.post("/leads/new", data={"name": "Neu Kunde", "phone": "0176 5559999", "source": "phone",
                                         "preferred_time_from": "09:00", "preferred_time_to": "12:00"})
    assert r.status_code == 302
    lead = db.execute("SELECT preferred_time_from, preferred_time_to FROM leads").fetchone()
    assert tuple(lead) == ("09:00", "12:00")
