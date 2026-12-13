"""SQLite database helpers and schema initialization."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from app.config import settings


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def init_db(db_path: Path | None = None, schema_path: Path | None = None) -> None:
    """Create database tables and indexes from schema.sql if they do not exist."""
    target_db = db_path or settings.db_path
    target_schema = schema_path or settings.schema_path
    target_db.parent.mkdir(parents=True, exist_ok=True)
    schema_sql = target_schema.read_text(encoding="utf-8")
    with sqlite3.connect(target_db) as conn:
        conn.executescript(schema_sql)


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with foreign keys enabled and dict-like rows."""
    target_db = db_path or settings.db_path
    conn = sqlite3.connect(target_db, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
