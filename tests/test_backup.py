"""Бэкап восстанавливается на «чистом сервере» (пустая папка) и CRM с ним работает."""
import os
import time

import pytest

from app import create_app
from scripts.backup import make_backup, rotate
from scripts.restore import restore
from tests.conftest import login, make_lead


def test_backup_and_restore_on_clean_dir(app, db, tmp_path_factory):
    make_lead(app, db)
    photo = app.config["UPLOAD_DIR"] / "leads" / "2026" / "12" / "a.jpg"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"\xff\xd8photo")
    archive = make_backup(app.config["DATABASE"], app.config["UPLOAD_DIR"], app.config["BACKUP_DIR"])
    assert archive.exists()

    clean = tmp_path_factory.mktemp("clean_server")
    result = restore(archive, clean)
    assert result == {"integrity": "ok", "leads": 1, "clients": 1, "photos": 1}

    app2 = create_app({"DATA_DIR": clean, "SECRET_KEY": "x", "TESTING": True, "WTF_CSRF_ENABLED": False})
    c = login(app2.test_client(), "manager@t.de")
    assert "Klara Kunde" in c.get("/leads/board").get_data(as_text=True)


def test_restore_refuses_to_overwrite(app, db):
    archive = make_backup(app.config["DATABASE"], app.config["UPLOAD_DIR"], app.config["BACKUP_DIR"])
    with pytest.raises(SystemExit):
        restore(archive, app.config["DATA_DIR"])


def test_rotation_keeps_14_days(tmp_path):
    old = tmp_path / "chistodom-20260101-030000.tar.gz"
    new = tmp_path / "chistodom-20261201-030000.tar.gz"
    other = tmp_path / "keep-me.txt"
    for f in (old, new, other):
        f.write_bytes(b"x")
    past = time.time() - 15 * 86400
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert rotate(tmp_path, 14) == [old]
    assert new.exists() and other.exists()
