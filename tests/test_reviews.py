"""Этап 12: просьба об отзыве — текст для WhatsApp со ссылкой из Настроек, журнал, список «кого попросить»."""
from urllib.parse import parse_qs, urlsplit

from app.domain.people import wa_url
from app.logic import reviews as R
from tests.conftest import make_lead
from tests.test_leads import lead_row

LINK = "https://g.page/r/chistodom/review"


def paid(db, lid, when="datetime('now', '-3 days')"):
    db.execute(f"UPDATE leads SET status = 'paid', paid_cents = 9000, paid_method = 'cash', paid_at = {when} "
               "WHERE id = ?", (lid,))


def set_link(db, url=LINK):
    db.execute("INSERT INTO settings(key, value) VALUES ('review_url', ?)", (url,))


def requests(db, lid):
    return db.execute("SELECT * FROM review_requests WHERE lead_id = ? ORDER BY id", (lid,)).fetchall()


def test_wa_url_with_text():
    url = wa_url("+491761234567", "Hallo Klara, danke! https://x.de/r?a=1&b=2")
    assert url.startswith("https://wa.me/491761234567?text=")
    assert parse_qs(urlsplit(url).query)["text"] == ["Hallo Klara, danke! https://x.de/r?a=1&b=2"]
    assert wa_url("+491761234567") == "https://wa.me/491761234567"


def test_text_uses_first_name_link_and_language(app, db):
    set_link(db)
    de = R.text_for(db, "Klara Kunde", None)
    assert de.startswith("Hallo Klara, vielen Dank") and LINK in de
    ru = R.text_for(db, "Ivan Petrov", "ru")
    assert ru.startswith("Здравствуйте, Ivan!") and LINK in ru


def test_whatsapp_request_is_recorded_and_redirects(app, db, manager):
    set_link(db)
    lid = make_lead(app, db, name="Klara Kunde", phone="+491761234567")
    paid(db, lid)
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert 'id="review"' in page and "In WhatsApp öffnen" in page and "Hallo Klara" in page
    assert 'href="https://wa.me/491761234567?text=Hallo%20Klara' in page and f'data-review="/leads/{lid}/review"' in page
    r = manager.post(f"/leads/{lid}/review", json={"channel": "whatsapp"}, headers={"Accept": "application/json"})
    assert r.status_code == 200 and r.json == {"ok": True}
    [req] = requests(db, lid)
    assert req["channel"] == "whatsapp" and req["user_id"] == app.ids["manager"]
    page = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "Bereits gefragt" in page and "Max Manager" in page


def test_mark_as_asked_and_errors(app, db, manager, master1):
    lid = make_lead(app, db)
    r = manager.post(f"/leads/{lid}/review", data={"channel": "other"})            # ещё «Neu» — рано
    assert requests(db, lid) == []
    assert "erst nach dem Einsatz" in manager.get(r.headers["Location"]).get_data(as_text=True)
    paid(db, lid)
    r = manager.post(f"/leads/{lid}/review", json={"channel": "whatsapp"}, headers={"Accept": "application/json"})
    assert r.status_code == 400 and "Kein Link zur Bewertungsseite" in r.json["message"]     # ссылки в настройках нет
    assert requests(db, lid) == []
    assert "Link zur Bewertungsseite (z. B. Google)" in manager.get(f"/leads/{lid}").get_data(as_text=True)
    manager.post(f"/leads/{lid}/review", data={"channel": "other"})
    assert [r["channel"] for r in requests(db, lid)] == ["other"]
    assert manager.post(f"/leads/{lid}/review", data={"channel": "sms"}).status_code == 302
    assert len(requests(db, lid)) == 1
    assert master1.post(f"/leads/{lid}/review", data={"channel": "other"}).status_code in (302, 403)
    assert len(requests(db, lid)) == 1


def test_review_list_only_unasked_recent_paid(app, db, manager):
    set_link(db)
    fresh = make_lead(app, db, name="Frisch Bezahlt", phone="+491700000001")
    paid(db, fresh)
    old = make_lead(app, db, name="Lange Her", phone="+491700000002")
    paid(db, old, "datetime('now', '-90 days')")
    asked = make_lead(app, db, name="Schon Gefragt", phone="+491700000003")
    paid(db, asked)
    earlier = make_lead(app, db, name="Schon Gefragt", phone="+491700000003")      # тот же клиент, другой заказ
    paid(db, earlier, "datetime('now', '-200 days')")
    db.execute("INSERT INTO review_requests(lead_id, channel, created_at) VALUES (?, 'other', datetime('now'))",
               (earlier,))
    twice = make_lead(app, db, name="Zweimal Kunde", phone="+491700000004")
    paid(db, twice, "datetime('now', '-10 days')")
    again = make_lead(app, db, name="Zweimal Kunde", phone="+491700000004")
    paid(db, again)
    page = manager.get("/leads/reviews").get_data(as_text=True)
    assert "Frisch Bezahlt" in page and "Lange Her" not in page and "Schon Gefragt" not in page
    assert page.count(">Zweimal Kunde</a>") == 1 and f"#{again}" in page               # одна строка на клиента
    assert 'data-reload-after' in page
    r = manager.post(f"/leads/{fresh}/review", data={"channel": "other", "back": "list"})
    assert r.headers["Location"].endswith("/leads/reviews")
    assert "Frisch Bezahlt" not in manager.get("/leads/reviews").get_data(as_text=True)
    assert "/leads/reviews" in manager.get("/leads/board").get_data(as_text=True)


def test_review_settings(app, db, admin):
    form = {"review_url": LINK, "review_text_de": "Hi {name}! {link}", "review_text_ru": "Привет, {name}! {link}"}
    admin.post("/settings/reviews", data=form)
    assert R.text_for(db, "Klara Kunde", "de") == f"Hi Klara! {LINK}"
    admin.post("/settings/reviews", data={**form, "review_url": "http://unsicher.de"})
    admin.post("/settings/reviews", data={**form, "review_text_de": "ohne Platzhalter"})
    assert R.text_for(db, "Klara Kunde", "de") == f"Hi Klara! {LINK}"                # ошибки не сохранились
    admin.post("/settings/reviews", data={**form, "review_text_ru": ""})            # пусто — вернётся стандартный
    assert R.text_for(db, "Ivan", "ru").startswith("Здравствуйте, Ivan!")
    page = admin.get("/settings").get_data(as_text=True)
    assert 'id="reviews"' in page and LINK in page


def test_anonymized_client_not_asked(app, db, manager, admin):
    set_link(db)
    lid = make_lead(app, db)
    paid(db, lid)
    admin.post(f"/clients/{lead_row(db, lid)['client_id']}/anonymize", data={"confirm": "yes"})
    manager.post(f"/leads/{lid}/review", data={"channel": "whatsapp"})
    assert requests(db, lid) == []
    assert 'id="review"' not in manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert "— #" not in manager.get("/leads/reviews").get_data(as_text=True)
