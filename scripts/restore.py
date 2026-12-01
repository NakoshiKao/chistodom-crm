"""Восстановление из архива scripts/backup.py.

    python scripts/restore.py data/backups/chistodom-20261201-030000.tar.gz
    python scripts/restore.py архив.tar.gz --data-dir /var/lib/chistodom --force

Без --force не трогает существующую базу. С --force текущие crm.db и uploads/ не удаляются,
а переименовываются в *.before-restore-<время>. Перед восстановлением остановите CRM и worker.
"""
import argparse
import sqlite3
import sys
import tarfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def restore(archive: Path, data_dir: Path, force: bool = False) -> dict:
    data_dir.mkdir(parents=True, exist_ok=True)
    db = data_dir / "crm.db"
    uploads = data_dir / "uploads"
    if db.exists() and not force:
        raise SystemExit(f"{db} уже есть. Добавьте --force (старые файлы будут переименованы, не удалены).")
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        for m in members:
            if not (m.name == "crm.db" or m.name == "uploads" or m.name.startswith("uploads/")):
                raise SystemExit(f"Неожиданный файл в архиве: {m.name}")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for p in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm"), uploads):
            if p.exists():
                p.rename(p.with_name(f"{p.name}.before-restore-{stamp}"))
        tar.extractall(data_dir, members=members, filter="data")
    conn = sqlite3.connect(str(db))
    try:
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        leads = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        clients = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    finally:
        conn.close()
    photos = sum(1 for _ in uploads.rglob("*.jpg")) if uploads.exists() else 0
    return {"integrity": ok, "leads": leads, "clients": clients, "photos": photos}


def main():
    from app.config import load_config
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    data_dir = args.data_dir or load_config()["DATA_DIR"]
    result = restore(args.archive, data_dir, args.force)
    print(f"Восстановлено в {data_dir}: {result}")
    if result["integrity"] != "ok":
        sys.exit(1)


if __name__ == "__main__":
    main()
