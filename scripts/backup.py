"""Резервная копия базы и фото в один архив; архивы старше 14 дней удаляются.

    python scripts/backup.py                    # в DATA_DIR/backups
    python scripts/backup.py --keep-days 14 --out /var/backups/chistodom

На сервере запускается ежедневно (deploy/chistodom-backup.timer). База копируется через
SQLite backup API — это безопасно, даже когда CRM в этот момент работает.
"""
import argparse
import sqlite3
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PREFIX = "chistodom-"


def make_backup(db_path: Path, upload_dir: Path, out_dir: Path, keep_days: int = 14) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = out_dir / f"{PREFIX}{stamp}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "crm.db"
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(copy))
        try:
            src.backup(dst)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            src.close()
            dst.close()
        if ok != "ok":
            raise RuntimeError(f"integrity_check: {ok}")
        part = archive.with_suffix(".part")
        with tarfile.open(part, "w:gz") as tar:
            tar.add(copy, arcname="crm.db")
            if upload_dir.exists():
                tar.add(upload_dir, arcname="uploads")
        part.rename(archive)
    rotate(out_dir, keep_days)
    return archive


def rotate(out_dir: Path, keep_days: int) -> list[Path]:
    limit = time.time() - keep_days * 86400
    removed = []
    for f in out_dir.glob(f"{PREFIX}*.tar.gz"):
        if f.stat().st_mtime < limit:
            f.unlink()
            removed.append(f)
    return removed


def main():
    from app.config import load_config
    cfg = load_config()
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=cfg["BACKUP_DIR"])
    parser.add_argument("--keep-days", type=int, default=14)
    args = parser.parse_args()
    archive = make_backup(cfg["DATABASE"], cfg["UPLOAD_DIR"], args.out, args.keep_days)
    print(f"{archive} ({archive.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
