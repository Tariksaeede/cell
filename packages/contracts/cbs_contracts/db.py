"""SQLite helpers shared by both backends. Each backend owns its own file."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Iterator


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection in autocommit mode; transactions are explicit."""
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE ... COMMIT, rolling back on any exception."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def migrate(conn: sqlite3.Connection, package: str) -> list[str]:
    """Apply ``<package>/migrations/NNNN_*.sql`` files that have not run yet."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
    folder = resources.files(package).joinpath("migrations")
    names = sorted(p.name for p in folder.iterdir() if p.name.endswith(".sql"))
    ran: list[str] = []
    for name in names:
        if name in applied:
            continue
        sql = folder.joinpath(name).read_text(encoding="utf-8")
        conn.executescript(
            "BEGIN IMMEDIATE;\n" + sql + "\n"
            f"INSERT INTO schema_migrations (name, applied_at) VALUES ('{name}', strftime('%Y-%m-%dT%H:%M:%SZ','now'));\n"
            "COMMIT;"
        )
        ran.append(name)
    return ran
