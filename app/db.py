"""Работа с SQLite: подключение, режим WAL, миграции простыми SQL-файлами."""
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
DOWN_DIR = MIGRATIONS_DIR / "down"           # файлы отката: то же имя, что у миграции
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


def _migration_number(name: str) -> int:
    return int(name[:3])


def migrate_down(path, to: str | None = None, steps: int = 1, dry_run: bool = False) -> list[str]:
    """Откатывает применённые миграции файлами migrations/down/<то же имя>.sql, от новых к старым.

    to="003" — откатить всё, что новее 003; иначе откатить последние steps штук.
    Если для какой-то из них нет файла отката, не трогает ничего. Возвращает список откатанных
    (при dry_run — список того, что было бы откатано).
    """
    conn = connect(path)
    try:
        applied = [r["name"] for r in conn.execute("SELECT name FROM schema_migrations")]
        applied.sort(key=_migration_number, reverse=True)
        if to is not None:
            limit = int(to)
            plan = [n for n in applied if _migration_number(n) > limit]
        else:
            plan = applied[:max(steps, 0)]
        missing = [n for n in plan if not (DOWN_DIR / n).exists()]
        if missing:
            raise RuntimeError("No down file for: " + ", ".join(missing))
        if dry_run:
            return plan
        for name in plan:
            sql = (DOWN_DIR / name).read_text(encoding="utf-8")
            conn.executescript(
                "BEGIN;\n" + sql +
                f"\nDELETE FROM schema_migrations WHERE name = '{name}';\nCOMMIT;"
            )
        return plan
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
