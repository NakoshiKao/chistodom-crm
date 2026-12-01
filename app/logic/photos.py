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
