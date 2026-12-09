"""Публичная форма /anfrage: заявка, привязка к клиенту, антиспам, фото, уведомление в группу."""
import io
import json
import re

from PIL import Image

from tests.conftest import make_lead


def token(client):
    page = client.get("/anfrage").get_data(as_text=True)
    return re.search(r'name="token" value="([^"]+)"', page).group(1)


def submit(client, app, **over):
    data = {"token": token(client), "name": "Lena Lang", "phone": "0176 5550001", "postal_code": "28203",
            "services": [str(app.svc["sofa"]), str(app.svc["carpet"])], "comment": "Katze", "consent": "1"}
    data.update(over)
    return client.post("/anfrage", data=data, content_type="multipart/form-data")


def test_form_creates_lead_and_notifies_group(app, db):
    c = app.test_client()
    r = submit(c, app)
    assert r.status_code == 302 and "/anfrage/danke" in r.headers["Location"]
    lead = db.execute("SELECT * FROM leads").fetchone()
    assert lead["source"] == "website" and lead["status"] == "new" and lead["postal_code"] == "28203"
    assert db.execute("SELECT COUNT(*) FROM lead_services WHERE lead_id = ?", (lead["id"],)).fetchone()[0] == 2
    hist = db.execute("SELECT * FROM status_history WHERE lead_id = ?", (lead["id"],)).fetchone()
    assert hist["to_status"] == "new" and hist["user_id"] is None
    out = db.execute("SELECT * FROM outbox WHERE target = 'group'").fetchone()
    assert "Lena Lang" in out["text"] and out["button_url"] == f"https://crm.example.test/leads/{lead['id']}"
    assert "Spasibo" not in c.get(r.headers["Location"]).get_data(as_text=True)


def test_thanks_text(app):
    page = app.test_client().get("/anfrage/danke?lang=ru").get_data(as_text=True)
    assert "Спасибо, перезвоним в течение 15 минут" in page


def test_existing_phone_links_client(app, db):
    make_lead(app, db, name="Lena Lang", phone="+491765550001")
    submit(app.test_client(), app, phone="+49 176 555 0001", name="L. Lang")
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(DISTINCT client_id) FROM leads").fetchone()[0] == 1


def test_consent_required(app, db):
    r = submit(app.test_client(), app, consent="")
    assert r.status_code == 400
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0


def test_validation_errors(app, db):
    r = submit(app.test_client(), app, phone="12", services=[], postal_code="")
    assert r.status_code == 400
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0


def test_honeypot_silently_drops(app, db):
    r = submit(app.test_client(), app, website="http://spam.example")
    assert r.status_code == 302
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0


def test_rate_limit_3_per_10_min(app, db):
    c = app.test_client()
    for i in range(3):
        assert submit(c, app, phone=f"0176 555000{i}").status_code == 302
    assert submit(c, app, phone="0176 5550009").status_code == 429
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 3


def test_too_fast_or_forged_token(app, db):
    app.config["FORM_MIN_SECONDS"] = 60
    assert submit(app.test_client(), app).status_code == 400
    app.config["FORM_MIN_SECONDS"] = 0
    assert submit(app.test_client(), app, token="forged").status_code == 400


def _image_bytes(fmt="JPEG", size=(3000, 2000)):
    img = Image.new("RGB", size, (200, 100, 50))
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "GeoCamera"   # Make
    img.save(buf, fmt, exif=exif.tobytes()) if fmt == "JPEG" else img.save(buf, fmt)
    return buf.getvalue()


def test_photos_saved_resized_without_exif(app, db, manager):
    c = app.test_client()
    data = {"photos": [(io.BytesIO(_image_bytes()), "a.jpg"), (io.BytesIO(_image_bytes("PNG", (400, 300))), "b.png")]}
    r = submit(c, app, **data)
    assert r.status_code == 302
    lead = db.execute("SELECT * FROM leads").fetchone()
    photos = json.loads(lead["photos"])
    assert len(photos) == 2
    img = Image.open(app.config["UPLOAD_DIR"] / photos[0])
    assert max(img.size) == 2000 and not img.getexif()
    # Менеджер видит фото, аноним — нет
    assert manager.get(f"/photo/{lead['id']}/0").status_code == 200
    assert app.test_client().get(f"/photo/{lead['id']}/0").status_code == 302


def test_photo_limits(app, db):
    c = app.test_client()
    four = {"photos": [(io.BytesIO(_image_bytes("PNG", (10, 10))), f"{i}.png") for i in range(4)]}
    assert submit(c, app, **four).status_code == 400
    fake = {"photos": [(io.BytesIO(b"not an image at all"), "x.jpg")]}
    assert submit(c, app, **fake).status_code == 400
    big = {"photos": [(io.BytesIO(b"\xff" * (5 * 1024 * 1024 + 10)), "big.jpg")]}
    assert submit(c, app, **big).status_code == 400
    assert db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0
    assert not list((app.config["UPLOAD_DIR"]).rglob("*.jpg"))


def test_embed_and_languages(app):
    c = app.test_client()
    page = c.get("/anfrage?embed=1&lang=ru").get_data(as_text=True)
    assert "Заявка на химчистку" in page and 'name="embed" value="1"' in page
    page = c.get("/anfrage", headers={"Accept-Language": "de-DE,de;q=0.9"}).get_data(as_text=True)
    assert "Reinigung anfragen" in page


def test_old_form_address_redirects(app, db):
    c = app.test_client()
    r = c.get("/zayavka?embed=1&lang=ru")
    assert r.status_code == 301 and r.headers["Location"].endswith("/anfrage?embed=1&lang=ru")
    assert c.get("/zayavka/danke?lang=de").headers["Location"].endswith("/anfrage/danke?lang=de")
    r = c.post("/zayavka", data={})
    assert r.status_code == 308 and r.headers["Location"].endswith("/anfrage")     # POST не теряется
