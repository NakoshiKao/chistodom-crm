"""Клиенты и DSGVO, импорт из Excel, переводы, админка."""
import io
import json
import re
from pathlib import Path

from openpyxl import Workbook

from app.i18n import load
from tests.conftest import make_lead
from tests.test_leads import schedule


# ---------- DSGVO ----------

def test_anonymize_keeps_numbers(app, db, admin, manager):
    lid = make_lead(app, db, name="Erika Muster", phone="+491761231231")
    photo = app.config["UPLOAD_DIR"] / "leads" / "x.jpg"
    photo.parent.mkdir(parents=True, exist_ok=True)
    photo.write_bytes(b"jpg")
    db.execute("UPDATE leads SET photos = ?, comment = 'Hund', total_cents = 5000 WHERE id = ?",
               (json.dumps(["leads/x.jpg"]), lid))
    cid = db.execute("SELECT client_id FROM leads WHERE id = ?", (lid,)).fetchone()[0]
    assert manager.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"}).status_code == 403
    assert admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"}).status_code == 302
    c = db.execute("SELECT * FROM clients WHERE id = ?", (cid,)).fetchone()
    assert c["phone"] is None and "Erika" not in c["name"] and c["anonymized_at"]
    lead = db.execute("SELECT * FROM leads WHERE id = ?", (lid,)).fetchone()
    assert lead["address"] is None and lead["comment"] is None and lead["photos"] == "[]"
    assert lead["total_cents"] == 5000 and lead["status"] == "new"
    assert not photo.exists()
    # Номер освободился — новый клиент с ним создаётся заново
    make_lead(app, db, name="Erika Muster", phone="+491761231231")
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 2


def test_client_card_shows_sum(app, db, manager):
    lid = make_lead(app, db)
    manager.post(f"/leads/{lid}/status", json={"to": "paid", "master_id": app.ids["master1"], "date": "2026-12-10",
                                               "time": "10:00", "duration": 60, "amount": "123,45", "method": "cash"},
                 headers={"Accept": "application/json"})
    cid = db.execute("SELECT client_id FROM leads WHERE id = ?", (lid,)).fetchone()[0]
    page = manager.get(f"/clients/{cid}").get_data(as_text=True)
    assert "123,45" in page and f"#{lid}" in page


def test_client_phone_unique(app, db, manager):
    make_lead(app, db, phone="+491761111111")
    r = manager.post("/clients/new", data={"name": "X", "phone": "0176 1111111"})
    assert r.status_code == 200 and db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 1


# ---------- импорт ----------

def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_import_preview_and_apply(app, db, admin):
    make_lead(app, db, phone="+491761234567")
    file = xlsx([
        ["Kunde", "Telefon", "E-Mail", "Adresse", "PLZ"],
        ["Neu Eins", "0176 9990001", "a@b.de", "Weg 1", "28195"],
        ["Schon Da", "+49 176 1234567", "", "", ""],
        ["Doppelt", "01769990001", "", "", ""],
        ["", "0176 9990002", "", "", ""],
        ["Excel Zahl", 1769990003, "", "", ""],
        [None, None, None, None, None],
        ["Kaputt", "12", "", "", ""],
    ])
    r = admin.post("/import", data={"file": (file, "kunden.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    page = admin.get("/import/preview").get_data(as_text=True)
    assert "Neu Eins" in page and "Excel Zahl" in page
    r = admin.post("/import/preview")
    assert r.status_code == 302
    names = {row["name"] for row in db.execute("SELECT name FROM clients")}
    assert {"Neu Eins", "Excel Zahl"} <= names and "Doppelt" not in names and "Kaputt" not in names
    assert db.execute("SELECT phone FROM clients WHERE name = 'Excel Zahl'").fetchone()[0] == "+491769990003"
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 3


def test_import_bad_file(app, admin):
    r = admin.post("/import", data={"file": (io.BytesIO(b"nope"), "x.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    r = admin.post("/import", data={"file": (xlsx([["A", "B"], ["1", "2"]]), "x.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302 and "/import" in r.headers["Location"]


def test_sample_file_imports(app, db, admin):
    sample = Path(__file__).resolve().parent.parent / "samples" / "kunden_import_beispiel.xlsx"
    r = admin.post("/import", data={"file": (io.BytesIO(sample.read_bytes()), "s.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    admin.post("/import/preview")
    assert db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] >= 10


# ---------- админка ----------

def test_services_crud(app, db, admin):
    r = admin.post("/services", data={"title": "Autositz", "price": "29,90", "unit": "piece", "duration_min": "20"})
    assert r.status_code == 302
    row = db.execute("SELECT * FROM services WHERE title = 'Autositz'").fetchone()
    assert row["price_cents"] == 2990
    admin.post(f"/services/{row['id']}", data={"title": "Autositz", "price": "35", "unit": "piece",
                                               "duration_min": "20"})   # без is_active → отключена
    row = db.execute("SELECT * FROM services WHERE id = ?", (row["id"],)).fetchone()
    assert row["price_cents"] == 3500 and row["is_active"] == 0
    assert "Autositz" not in app.test_client().get("/zayavka").get_data(as_text=True)


def test_users_admin(app, db, admin):
    r = admin.post("/users", data={"name": "Neu", "email": "neu@t.de", "role": "manager", "password": "abcdefgh1"})
    assert r.status_code == 302
    uid = db.execute("SELECT id FROM users WHERE email = 'neu@t.de'").fetchone()[0]
    admin.post(f"/users/{uid}", data={"name": "Neu", "email": "neu@t.de", "role": "manager", "lang": "ru"})
    assert tuple(db.execute("SELECT is_active, lang FROM users WHERE id = ?", (uid,)).fetchone()) == (0, "ru")
    # Себя отключить нельзя
    admin.post(f"/users/{app.ids['admin']}", data={"name": "A", "email": "admin@t.de", "role": "manager", "is_active": "1"})
    assert db.execute("SELECT role FROM users WHERE id = ?", (app.ids["admin"],)).fetchone()[0] == "admin"


def test_master_with_jobs_cannot_be_deactivated(app, db, admin, manager):
    lid = make_lead(app, db)
    schedule(manager, app, lid)
    admin.post(f"/users/{app.ids['master1']}", data={"name": "M", "email": "m1@t.de", "role": "master"})
    assert db.execute("SELECT is_active FROM users WHERE id = ?", (app.ids["master1"],)).fetchone()[0] == 1


def test_settings_save(app, db, admin):
    admin.post("/settings", data={"work_days": ["1", "2", "3"], "work_start": "09:00", "work_end": "18:00",
                                  "travel_buffer_min": "15", "reminder_min": "20", "tg_group_lang": "ru"})
    s = dict(db.execute("SELECT key, value FROM settings").fetchall())
    assert s["work_days"] == "1,2,3" and s["travel_buffer_min"] == "15" and s["tg_group_lang"] == "ru"
    page = admin.get("/settings").get_data(as_text=True)
    assert "zayavka?embed=1" in page


# ---------- переводы ----------

def test_translation_files_have_same_keys():
    de, ru = load("de"), load("ru")
    assert set(de) == set(ru), set(de) ^ set(ru)
    for key in de:
        assert set(re.findall(r"{(\w+)}", de[key])) == set(re.findall(r"{(\w+)}", ru[key])), key


def test_all_used_keys_exist():
    root = Path(__file__).resolve().parent.parent
    de = load("de")
    used = set()
    for f in list((root / "templates").rglob("*.html")):
        used |= set(re.findall(r"""\bt\(\s*['"]([a-z_]+\.[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)*)['"]\s*[,)]""", f.read_text("utf-8")))
    for f in (root / "app").rglob("*.py"):
        text = f.read_text("utf-8")
        used |= set(re.findall(r"""\b(?:tr|flash_t|translate|_t)\(\s*(?:lang,\s*)?['"]([a-z_]+\.[a-zA-Z0-9_.]+)['"]\s*[,)]""", text))
        used |= set(re.findall(r"""ValueError\(\s*['"](err\.[a-z_]+)['"]""", text))
        used |= {"err." + c for c in re.findall(r"""LeadError\(\s*['"]([a-z_]+)['"]""", text)}
        used |= {"err." + c for c in re.findall(r"""ClientError\(\s*['"]([a-z_]+)['"]""", text)}
        used |= {"form.err_" + c for c in re.findall(r"""PhotoError\(\s*['"]([a-z_]+)['"]""", text)}
    missing = sorted(k for k in used if k not in de)
    assert not missing, missing


def test_pwa_files_public(app):
    client = app.test_client()
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.mimetype == "application/manifest+json"
    data = m.get_json()
    assert data["display"] == "standalone" and data["start_url"].startswith("/")
    assert {i["purpose"] for i in data["icons"]} == {"any", "maskable"}
    for icon in data["icons"]:
        assert client.get(icon["src"]).status_code == 200, icon["src"]
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and sw.mimetype == "application/javascript"
    assert "no-cache" in sw.headers["Cache-Control"]
    assert client.get("/static/offline.html").status_code == 200


def test_pages_link_manifest(manager):
    page = manager.get("/board").get_data(as_text=True)
    assert 'rel="manifest"' in page and "apple-touch-icon" in page


def test_hsts_only_over_https(app):
    c = app.test_client()
    assert "Strict-Transport-Security" not in c.get("/login").headers
    assert "max-age" in c.get("/login", base_url="https://crm.example.test").headers["Strict-Transport-Security"]
