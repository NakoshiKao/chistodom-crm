"""Миграции: у каждой новой есть файл отката; откат и повторное применение не теряют данные."""
import pytest

from app import db as D
from app.db import connect, migrate, migrate_down


def columns(conn):
    out = {}
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
        out[table] = [(c["name"], c["type"], c["notnull"], c["dflt_value"])
                      for c in conn.execute(f"PRAGMA table_info({table})")]
    return out


def test_every_migration_after_init_has_down_file():
    names = sorted(p.name for p in D.MIGRATIONS_DIR.glob("*.sql"))
    assert names[0] == "001_init.sql"
    missing = [n for n in names[1:] if not (D.DOWN_DIR / n).exists()]
    assert missing == []
    orphans = [p.name for p in D.DOWN_DIR.glob("*.sql") if p.name not in names]
    assert orphans == []


def test_down_then_up_restores_schema_and_keeps_data(tmp_path):
    path = tmp_path / "crm.db"
    migrate(path)
    conn = connect(path)
    before = columns(conn)
    conn.execute("INSERT INTO clients(name, name_search, phone, created_at) VALUES ('A', 'a', '+491', '2026-01-01')")
    conn.execute("INSERT INTO leads(client_id, source, created_at, updated_at, address, preferred_date_to) "
                 "VALUES (1, 'phone', '2026-01-01', '2026-01-01', 'Am Wall 1', '2026-01-05')")
    conn.close()

    done = migrate_down(path, to="001")
    assert done[0] > done[-1] and done[-1] == "002_outbox_markup.sql"
    conn = connect(path)
    cols = [c["name"] for c in conn.execute("PRAGMA table_info(leads)")]
    assert "preferred_date_to" not in cols
    assert conn.execute("SELECT address FROM leads WHERE id = 1").fetchone()[0] == "Am Wall 1"
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1
    conn.close()

    assert migrate(path) == done[::-1]
    conn = connect(path)
    assert columns(conn) == before
    assert conn.execute("SELECT address FROM leads WHERE id = 1").fetchone()[0] == "Am Wall 1"
    conn.close()


def test_steps_and_dry_run(tmp_path):
    path = tmp_path / "crm.db"
    applied = migrate(path)
    last = applied[-1]
    assert migrate_down(path, dry_run=True) == [last]
    assert migrate_down(path, steps=1) == [last]
    assert migrate(path) == [last]


def test_init_cannot_be_rolled_back(tmp_path):
    path = tmp_path / "crm.db"
    migrate(path)
    with pytest.raises(RuntimeError, match="001_init.sql"):
        migrate_down(path, to="000")
    conn = connect(path)
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(list(D.MIGRATIONS_DIR.glob("*.sql")))
    conn.close()


def test_cli_makes_backup_first(app):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["migrate-down", "--steps", "1", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Backup:" in result.output and "Rolled back:" in result.output
    assert list(app.config["BACKUP_DIR"].glob("chistodom-*.tar.gz"))
    nothing = runner.invoke(args=["migrate-down", "--to", "999", "--yes"])
    assert "Nothing to roll back" in nothing.output
