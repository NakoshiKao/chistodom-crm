"""Карточка на доске: аватары, быстрые действия, PLZ, даты; список «Wieder melden»."""
from datetime import UTC, date, datetime, timedelta

from app.domain import people
from tests.conftest import make_lead
from tests.test_leads import schedule, status


def test_initials_and_colors():
    assert people.initials("Mira Meister") == "MM"
    assert people.initials("Anna-Lena von Berg") == "AB"
    assert people.initials("Max") == "MA"
    assert people.initials("") == "?"
    assert people.avatar_color(3) == people.avatar_color(3)
    assert len({people.avatar_color(i) for i in range(1, 9)}) == 8        # у первых восьми — разные цвета


def test_wa_url():
    assert people.wa_url("+491761234567") == "https://wa.me/491761234567"
    assert people.wa_url(None) == "" and people.wa_url("+49") == ""


def test_relative_and_months():
    now = datetime(2026, 12, 9, 12, tzinfo=UTC)
    assert people.relative(now - timedelta(days=13), now) is None
    assert people.relative(now - timedelta(days=21), now) == ("weeks", 3)
    assert people.relative(now - timedelta(days=95), now) == ("months", 3)
    assert people.relative(datetime(2025, 11, 1, tzinfo=UTC), now) == ("years", 1)
    assert people.minus_months(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert people.minus_months(date(2026, 1, 15), 12) == date(2025, 1, 15)


def test_card_shows_people_actions_plz_and_dates(app, db, manager):
    lid = make_lead(app, db, name="Klara Kunde", phone="+491761234567")
    status(manager, lid, to="contacted")
    old = make_lead(app, db, phone="+491769876543")
    db.execute("UPDATE leads SET created_at = datetime('now', '-21 days') WHERE id = ?", (old,))
    ancient = make_lead(app, db, phone="+491765555555")
    db.execute("UPDATE leads SET created_at = '2024-03-05 10:00:00' WHERE id = ?", (ancient,))
    html = manager.get("/leads/board").get_data(as_text=True)
    assert 'class="avatar av-' in html and 'title="Verantwortlich: Max Manager"' in html and ">MM</span>" in html
    assert 'href="tel:+491761234567"' in html and 'href="https://wa.me/491761234567"' in html
    assert "google.com/maps/dir/" in html and "Am+Wall+1" in html
    assert "PLZ 28195" in html
    assert "vor 3 Wochen" in html
    assert "05.03.2024" in html
    assert 'class="kcard-line kcard-services" title="Sofa' in html


def test_master_avatar_when_scheduled(app, db, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid, master="master1")
    html = manager.get("/leads/board").get_data(as_text=True)
    assert 'title="Techniker: Mira Meister"' in html


def paid(db, lid, when):
    db.execute("UPDATE leads SET status = 'paid', paid_cents = 9000, paid_method = 'cash', paid_at = ? WHERE id = ?",
               (when, lid))


def test_repeat_list(app, db, manager, admin):
    due = make_lead(app, db, name="Fällig Frau", phone="+491700000001")
    paid(db, due, "2025-10-01 10:00:00")
    db.execute("UPDATE leads SET created_at = '2025-09-20 10:00:00' WHERE id = ?", (due,))
    recent = make_lead(app, db, name="Frisch Herr", phone="+491700000002")
    paid(db, recent, "2026-08-01 10:00:00")
    db.execute("UPDATE leads SET created_at = '2026-07-20 10:00:00' WHERE id = ?", (recent,))
    came_back = make_lead(app, db, name="Wieder Da", phone="+491700000003")
    paid(db, came_back, "2025-09-01 10:00:00")
    db.execute("UPDATE leads SET created_at = '2025-08-20 10:00:00' WHERE id = ?", (came_back,))
    make_lead(app, db, name="Wieder Da", phone="+491700000003")          # новая заявка после оплаты

    page = manager.get("/clients/repeat").get_data(as_text=True)
    assert "Fällig Frau" in page and "Frisch Herr" not in page and "Wieder Da" not in page
    assert "bezahlt am 01.10.2025" in page and "vor 1 Jahr" in page
    cid = db.execute("SELECT client_id FROM leads WHERE id = ?", (due,)).fetchone()[0]
    assert f"/leads/new?client_id={cid}" in page
    assert "Wieder melden" in manager.get("/clients").get_data(as_text=True)

    # порог из Настроек: 4 месяца — попадает и «Frisch Herr»
    db.execute("INSERT INTO settings(key, value) VALUES ('repeat_after_months', '4')")
    assert "Frisch Herr" in manager.get("/clients/repeat").get_data(as_text=True)

    # обезличенный клиент из списка пропадает
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    assert "Fällig Frau" not in manager.get("/clients/repeat").get_data(as_text=True)


def test_repeat_page_staff_only(app, master1):
    assert master1.get("/clients/repeat").status_code in (302, 403)
