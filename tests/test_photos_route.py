"""Этап 8: фото мастера «до / после» и «Маршрут на день» (CRM, календарь, бот)."""
import io
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from app import messages
from app.domain.maps import ROUTE_MAX_STOPS, day_route
from app.logic import photos as P
from app.timeutil import today_local
from tests.conftest import make_lead
from tests.test_leads import lead_row, schedule

JSON = {"Accept": "application/json"}


def jpeg(size=(1200, 900)):
    buf = io.BytesIO()
    Image.new("RGB", size, (90, 120, 200)).save(buf, "JPEG")
    return buf.getvalue()


def upload(client, lid, kind="before", n=1, data=None, json=False):
    files = [(io.BytesIO(data or jpeg()), f"p{i}.jpg") for i in range(n)]
    return client.post(f"/leads/{lid}/job-photos", data={"kind": kind, "photos": files},
                       content_type="multipart/form-data", headers=JSON if json else {})


def scheduled_lead(app, db, manager, master="master1", phone="+491701000001", day=None, time="10:00"):
    lid = make_lead(app, db, phone=phone)
    day = day or (today_local() + timedelta(days=1)).isoformat()
    assert schedule(manager, app, lid, master=master, date=day, time=time).json["ok"]
    return lid


def visible(db, lid):
    return db.execute("SELECT * FROM lead_photos WHERE lead_id = ? AND removed_at IS NULL ORDER BY id",
                      (lid,)).fetchall()


# ---------- фото ----------

def test_master_uploads_before_and_after(app, db, manager, master1):
    lid = scheduled_lead(app, db, manager)
    resp = upload(master1, lid, "before", n=2)
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/my/lead/{lid}#photos")
    assert upload(master1, lid, "after", json=True).json == {"ok": True, "saved": 1}
    rows = visible(db, lid)
    assert [r["kind"] for r in rows] == ["before", "before", "after"]
    assert all(r["user_id"] == app.ids["master1"] for r in rows)
    assert (app.config["UPLOAD_DIR"] / rows[0]["path"]).is_file()

    page = master1.get(f"/my/lead/{lid}").get_data(as_text=True)
    assert "Vorher <span class=\"muted\">(2)</span>" in page and "Nachher <span class=\"muted\">(1)</span>" in page
    img = master1.get(f"/job-photo/{rows[0]['id']}")
    assert img.status_code == 200 and img.mimetype == "image/jpeg"
    # менеджер видит то же в заявке
    detail = manager.get(f"/leads/{lid}").get_data(as_text=True)
    assert f"/job-photo/{rows[2]['id']}" in detail and 'id="photos"' in detail


def test_photo_access_is_limited_to_own_master(app, db, manager, master1, master2):
    lid = scheduled_lead(app, db, manager)
    upload(master1, lid)
    pid = visible(db, lid)[0]["id"]
    assert upload(master2, lid).status_code == 404
    assert master2.get(f"/job-photo/{pid}").status_code == 404
    assert master2.post(f"/leads/{lid}/job-photos/{pid}/hide").status_code == 404
    # новая заявка без выезда: мастеру её не видно
    other = make_lead(app, db, phone="+491709999999")
    assert upload(master1, other).status_code == 404
    assert manager.get(f"/job-photo/{pid}").status_code == 200


def test_photo_limits_and_bad_files(app, db, manager, master1):
    lid = scheduled_lead(app, db, manager)
    app.config["JOB_PHOTO_MAX_COUNT"] = 3
    r = upload(master1, lid, n=4, json=True)
    assert r.status_code == 400 and "Höchstens 3" in r.json["message"]
    assert upload(master1, lid, n=3, json=True).json["ok"]
    assert upload(master1, lid, json=True).status_code == 400            # больше 3 «до» нельзя
    assert upload(master1, lid, "after", json=True).json["ok"]           # «после» считается отдельно
    r = upload(master1, lid, "after", data=b"not an image", json=True)
    assert r.status_code == 400 and "kein gültiges Foto" in r.json["message"]
    assert upload(master1, lid, "sideways", json=True).status_code == 400
    r = master1.post(f"/leads/{lid}/job-photos", data={"kind": "after"}, headers=JSON)
    assert r.status_code == 400
    assert len(visible(db, lid)) == 4


def test_failed_batch_leaves_no_files(app, db, manager, master1):
    lid = scheduled_lead(app, db, manager)
    files = [(io.BytesIO(jpeg()), "ok.jpg"), (io.BytesIO(b"broken"), "bad.jpg")]
    r = master1.post(f"/leads/{lid}/job-photos", data={"kind": "before", "photos": files},
                     content_type="multipart/form-data", headers=JSON)
    assert r.status_code == 400 and visible(db, lid) == []
    leads_dir = app.config["UPLOAD_DIR"] / "leads"
    assert not leads_dir.exists() or not any(p.is_file() for p in leads_dir.rglob("*"))


def test_hide_keeps_row_and_file(app, db, manager, master1, master2):
    lid = scheduled_lead(app, db, manager)
    upload(master1, lid)
    upload(manager, lid, "after")
    mine, managers = visible(db, lid)
    # мастер не может убрать чужое фото
    assert master1.post(f"/leads/{lid}/job-photos/{managers['id']}/hide").status_code == 403
    assert master1.post(f"/leads/{lid}/job-photos/{mine['id']}/hide").status_code == 302
    row = db.execute("SELECT * FROM lead_photos WHERE id = ?", (mine["id"],)).fetchone()
    assert row["removed_at"] and row["removed_by"] == app.ids["master1"]
    assert (app.config["UPLOAD_DIR"] / row["path"]).is_file()                 # файл не удалён
    assert master1.get(f"/job-photo/{mine['id']}").status_code == 404
    assert manager.post(f"/leads/{lid}/job-photos/{managers['id']}/hide").status_code == 302
    assert visible(db, lid) == []


def test_master_cannot_hide_after_paid(app, db, manager, master1):
    lid = scheduled_lead(app, db, manager)
    upload(master1, lid)
    pid = visible(db, lid)[0]["id"]
    db.execute("UPDATE leads SET status = 'paid', paid_cents = 100, paid_at = datetime('now') WHERE id = ?", (lid,))
    assert master1.post(f"/leads/{lid}/job-photos/{pid}/hide").status_code == 403
    assert 'class="jp-hide"' not in master1.get(f"/my/lead/{lid}").get_data(as_text=True)


def test_anonymize_removes_job_photos(app, db, manager, admin, master1):
    lid = scheduled_lead(app, db, manager)
    upload(master1, lid)
    path = app.config["UPLOAD_DIR"] / visible(db, lid)[0]["path"]
    cid = lead_row(db, lid)["client_id"]
    admin.post(f"/clients/{cid}/anonymize", data={"confirm": "yes"})
    assert not path.exists()
    assert db.execute("SELECT COUNT(*) FROM lead_photos WHERE lead_id = ?", (lid,)).fetchone()[0] == 0


def test_job_photos_helper_groups_by_kind(app, db, manager):
    lid = scheduled_lead(app, db, manager)
    upload(manager, lid, "after")
    upload(manager, lid, "before")
    got = P.job_photos(db, lid)
    assert len(got["before"]) == 1 and len(got["after"]) == 1 and got["after"][0]["user_name"]


# ---------- маршрут на день ----------

def stop(address, plz="28195"):
    return {"address": address, "postal_code": plz}


def test_day_route_url():
    assert day_route([]) is None
    assert day_route([stop("Am Wall 1")]) is None                      # одна точка — хватает обычной ссылки
    assert day_route([stop("Am Wall 1"), stop(None, None)]) is None     # без адреса не считается
    r = day_route([stop("Am Wall 1"), stop(None, None), stop("Hafenstr. 3", "28217"), stop("Ostertor 5")])
    q = parse_qs(urlsplit(r["url"]).query)
    assert r["stops"] == 3 and r["skipped"] == 0
    assert q["destination"] == ["Ostertor 5, 28195, Bremen"]
    assert q["waypoints"] == ["Am Wall 1, 28195, Bremen|Hafenstr. 3, 28217, Bremen"]
    assert "origin" not in q and q["travelmode"] == ["driving"]
    r = day_route([stop("A 1"), stop("B 2")], origin="  Lager, Weserstr. 9 ")
    assert parse_qs(urlsplit(r["url"]).query)["origin"] == ["Lager, Weserstr. 9"]
    many = day_route([stop(f"Str. {i}") for i in range(13)])
    assert many["stops"] == ROUTE_MAX_STOPS and many["skipped"] == 3
    assert len(parse_qs(urlsplit(many["url"]).query)["waypoints"][0].split("|")) == ROUTE_MAX_STOPS - 1


def two_jobs(app, db, manager, day):
    a = scheduled_lead(app, db, manager, phone="+491701000001", day=day, time="09:00")
    b = scheduled_lead(app, db, manager, phone="+491701000002", day=day, time="13:00")
    db.execute("UPDATE leads SET address = 'Hafenstr. 3', postal_code = '28217' WHERE id = ?", (b,))
    return a, b


def test_route_on_master_page_and_calendar(app, db, manager, master1, admin):
    day = today_local() + timedelta(days=1)
    a, b = two_jobs(app, db, manager, day.isoformat())
    page = master1.get("/my?period=tomorrow").get_data(as_text=True)
    assert "Route für den Tag · 2 Stopps" in page and "waypoints=Am+Wall+1" in page
    cal = manager.get(f"/schedule?date={day.isoformat()}").get_data(as_text=True)
    assert 'class="cal-route"' in cal and "🗺 2" in cal
    # выполненный выезд из маршрута уходит — остаётся одна точка, кнопки нет
    db.execute("UPDATE leads SET status = 'done' WHERE id = ?", (a,))
    assert "Route für den Tag" not in master1.get("/my?period=tomorrow").get_data(as_text=True)
    # стартовая точка из настроек
    db.execute("UPDATE leads SET status = 'scheduled' WHERE id = ?", (a,))
    s = admin.get("/settings").get_data(as_text=True)
    assert 'name="route_start"' in s
    form = {"work_days": ["1", "2", "3", "4", "5", "6"], "work_start": "08:00", "work_end": "20:00",
            "travel_buffer_min": "30", "reminder_min": "15", "sig_new_warn_hours": "2", "sig_new_alert_hours": "24",
            "sig_followup_days": "2", "sig_payment_days": "3", "repeat_after_months": "12",
            "route_start": "  Lager   Weserstr. 9  ", "tg_group_lang": "de"}
    assert admin.post("/settings", data=form).status_code == 302
    page = master1.get("/my?period=tomorrow").get_data(as_text=True)
    assert "origin=Lager+Weserstr.+9" in page


def test_route_button_in_bot(app, db, manager):
    a, b = two_jobs(app, db, manager, "2026-12-11")
    with app.app_context():
        text, markup = messages.master_jobs(db, app.ids["master1"], "today", date(2026, 12, 11), "de")
        first = markup["inline_keyboard"][0][0]
        assert first["text"] == "🗺 Route für den Tag · 2 Stopps" and "waypoints=" in first["url"]
        _, markup = messages.master_jobs(db, app.ids["master1"], "week", date(2026, 12, 11), "de")
        assert "Route für den Tag" not in str(markup)                   # в недельном виде — нет
        digest = messages.master_digest(db, app.ids["master1"], date(2026, 12, 11), "ru")
        assert digest[3]["inline_keyboard"][0][0]["text"] == "🗺 Маршрут на день · остановок: 2"
        _, markup = messages.master_jobs(db, app.ids["master2"], "today", date(2026, 12, 11), "de")
        assert "Route" not in str(markup)
