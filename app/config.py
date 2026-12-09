"""Настройки приложения: берутся из переменных среды и файла .env."""
import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _flag(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _secret_key(data_dir: Path) -> str:
    key = os.environ.get("SECRET_KEY", "").strip()
    if key:
        return key
    # Для локальной разработки: ключ создаётся один раз и лежит в папке данных.
    key_file = data_dir / ".secret_key"
    if key_file.exists():
        return key_file.read_text(encoding="ascii").strip()
    data_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    key_file.write_text(key, encoding="ascii")
    return key


def load_config(overrides: dict | None = None) -> dict:
    overrides = overrides or {}
    data_dir = Path(overrides.get("DATA_DIR") or os.environ.get("DATA_DIR") or BASE_DIR / "data")
    cfg = {
        "DATA_DIR": data_dir,
        "DATABASE": data_dir / "crm.db",
        "UPLOAD_DIR": data_dir / "uploads",
        "BACKUP_DIR": data_dir / "backups",
        "LOG_DIR": data_dir / "logs",
        "TMP_DIR": data_dir / "tmp",
        "BASE_URL": os.environ.get("BASE_URL", "http://127.0.0.1:5000").rstrip("/"),
        "TELEGRAM_BOT_TOKEN": os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        # Письма клиентам. Пока почтовый ящик не выбран — пусто, и письма не отправляются и не копятся.
        # MAIL_BACKEND=log — вместо отправки писать в logs/mail.log (для проверки на своём компьютере).
        "SMTP_HOST": os.environ.get("SMTP_HOST", "").strip(),
        "SMTP_PORT": int(os.environ.get("SMTP_PORT", "587") or 587),
        "SMTP_SECURITY": os.environ.get("SMTP_SECURITY", "starttls").strip().lower(),   # starttls / ssl
        "SMTP_USER": os.environ.get("SMTP_USER", "").strip(),
        "SMTP_PASSWORD": os.environ.get("SMTP_PASSWORD", ""),
        "MAIL_FROM": os.environ.get("MAIL_FROM", "").strip(),        # «ChistoDom <info@example.de>»
        "MAIL_REPLY_TO": os.environ.get("MAIL_REPLY_TO", "").strip(),
        "MAIL_BACKEND": os.environ.get("MAIL_BACKEND", "smtp").strip().lower(),
        "BEHIND_PROXY": _flag("BEHIND_PROXY"),
        "SESSION_COOKIE_SECURE": _flag("SESSION_COOKIE_SECURE"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_REFRESH_EACH_REQUEST": True,
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=12),
        "SESSION_IDLE_SECONDS": 12 * 3600,
        "LOGIN_MAX_FAILS": 5,            # неудачных попыток для одного email
        "LOGIN_IP_MAX_FAILS": 20,        # неудачных попыток с одного IP по любым email
        "LOGIN_LOCK_MIN": 15,            # на сколько минут закрывается вход
        "LOGIN_CODE_SECONDS": 300,       # сколько ждём код из приложения после пароля
        "MAX_CONTENT_LENGTH": 20 * 1024 * 1024,   # форма: 3 фото по 5 МБ + поля; импорт Excel
        "PHOTO_MAX_BYTES": 5 * 1024 * 1024,
        "PHOTO_MAX_COUNT": 3,
        "JOB_PHOTO_MAX_BYTES": 12 * 1024 * 1024,   # фото мастера «до/после»; браузер обычно уменьшает их сам
        "JOB_PHOTO_MAX_COUNT": 12,                 # на заявку, отдельно «до» и «после»
        "FORM_RATE_LIMIT": 3,
        "FORM_RATE_WINDOW_MIN": 10,
        "FORM_MIN_SECONDS": 2,                    # быстрее человек форму не заполнит
        "WTF_CSRF_TIME_LIMIT": None,              # токен живёт столько же, сколько сессия
        "PAGE_SIZE": 50,
    }
    cfg.update(overrides)
    for key in ("DATA_DIR", "DATABASE", "UPLOAD_DIR", "BACKUP_DIR", "LOG_DIR", "TMP_DIR"):
        cfg[key] = Path(cfg[key])
    if "SECRET_KEY" not in cfg:
        cfg["SECRET_KEY"] = _secret_key(cfg["DATA_DIR"])
    return cfg
