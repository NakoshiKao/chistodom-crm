"""Фото из формы: проверяем, что это картинка, уменьшаем, сохраняем JPG без EXIF (там бывает геометка)."""
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()      # фото с iPhone (HEIC)
except ImportError:             # pragma: no cover
    pass

Image.MAX_IMAGE_PIXELS = 60_000_000
MAX_SIDE = 2000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "MPO"}


class PhotoError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def save_photo(stream, upload_dir: Path, max_bytes: int) -> str:
    """Сохраняет загруженный файл. Возвращает путь относительно upload_dir."""
    data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise PhotoError("photo_too_big")
    if not data:
        raise PhotoError("photo_bad")
    from io import BytesIO
    try:
        with Image.open(BytesIO(data)) as img:
            if img.format not in ALLOWED_FORMATS:
                raise PhotoError("photo_bad")
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            rel = Path("leads") / datetime.now().strftime("%Y/%m") / f"{uuid.uuid4().hex}.jpg"
            target = upload_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            img.save(target, "JPEG", quality=85, optimize=True)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise PhotoError("photo_bad") from exc
    return rel.as_posix()


def photo_path(upload_dir: Path, rel: str) -> Path | None:
    """Безопасный путь к файлу фото (без выхода за пределы папки)."""
    path = (upload_dir / rel).resolve()
    if upload_dir.resolve() not in path.parents or not path.is_file():
        return None
    return path


def delete_photos(upload_dir: Path, rels) -> None:
    for rel in rels:
        path = photo_path(upload_dir, rel)
        if path:
            path.unlink(missing_ok=True)

# ---------- фото мастера «до / после» (таблица lead_photos) ----------

PHOTO_KINDS = ("before", "after")


def job_photos(conn, lead_id: int) -> dict:
    """{'before': [...], 'after': [...]} — только не скрытые, по порядку загрузки."""
    out = {k: [] for k in PHOTO_KINDS}
    for r in conn.execute("SELECT p.*, u.name AS user_name FROM lead_photos p LEFT JOIN users u ON u.id = p.user_id "
                          "WHERE p.lead_id = ? AND p.removed_at IS NULL ORDER BY p.id", (lead_id,)):
        out[r["kind"]].append(r)
    return out


def add_job_photos(conn, lead_id: int, kind: str, streams, *, upload_dir: Path, max_bytes: int, max_count: int,
                   user_id: int | None) -> int:
    """Сохраняет файлы и пишет их в lead_photos. Всё или ничего: при ошибке уже сохранённые файлы стираются."""
    from app.db import transaction
    from app.timeutil import now_db
    if kind not in PHOTO_KINDS:
        raise PhotoError("photo_kind")
    streams = list(streams)
    if not streams:
        raise PhotoError("photo_none")
    have = conn.execute("SELECT COUNT(*) FROM lead_photos WHERE lead_id = ? AND kind = ? AND removed_at IS NULL",
                        (lead_id, kind)).fetchone()[0]
    if have + len(streams) > max_count:
        raise PhotoError("photo_count")
    saved = []
    try:
        for stream in streams:
            saved.append(save_photo(stream, upload_dir, max_bytes))
        with transaction(conn):
            now = now_db()
            for rel in saved:
                conn.execute("INSERT INTO lead_photos(lead_id, kind, path, user_id, created_at) VALUES (?, ?, ?, ?, ?)",
                             (lead_id, kind, rel, user_id, now))
    except Exception:
        delete_photos(upload_dir, saved)
        raise
    return len(saved)


def hide_job_photo(conn, photo_id: int, user_id: int | None) -> None:
    """Ошибочное фото скрывается, файл и запись остаются."""
    from app.timeutil import now_db
    conn.execute("UPDATE lead_photos SET removed_at = ?, removed_by = ? WHERE id = ? AND removed_at IS NULL",
                 (now_db(), user_id, photo_id))
