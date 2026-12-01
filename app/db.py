"""Работа с SQLite: подключение, режим WAL, миграции простыми SQL-файлами."""
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
_MIGRATION_NAME = re.compile(r"^\d{3}_[a-z0-9_]+\.sql$")


def connect(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; транзакции явно
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, immediate: bool = False):
    """BEGIN IMMEDIATE сразу берёт блокировку записи — нужно там, где проверка и запись
    должны идти без вмешательства других запросов (например, проверка накладок)."""
    if conn.in_transaction:          # вложенный вызов — работаем внутри внешней транзакции
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def migrate(path) -> list[str]:
    """Применяет новые файлы из migrations/ по порядку. Возвращает список применённых."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
        applied = []
        for file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if file.name in done:
                continue
            if not _MIGRATION_NAME.match(file.name):
                raise RuntimeError(f"Bad migration file name: {file.name}")
            sql = file.read_text(encoding="utf-8")
            conn.executescript(
                "BEGIN;\n" + sql +
                f"\nINSERT INTO schema_migrations(name, applied_at) VALUES ('{file.name}', datetime('now'));\nCOMMIT;"
            )
            applied.append(file.name)
        return applied
    finally:
        conn.close()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app):
    migrate(app.config["DATABASE"])
    app.teardown_appcontext(close_db)
