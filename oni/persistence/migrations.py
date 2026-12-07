"""Forward-only SQLite schema migrations.

Each migration is idempotent and advances exactly one version. The version row is
written only after the migration step succeeds, so a failed upgrade is retried on
the next start instead of being silently marked as applied.
"""
import sqlite3
from collections.abc import Callable

Migration = Callable[[sqlite3.Connection], None]


def _v1_baseline(conn: sqlite3.Connection) -> None:
    """v1 is the original document-table schema created by Database."""


def _v2_agentic_tables(conn: sqlite3.Connection) -> None:
    """v2 tables are created defensively by Database with IF NOT EXISTS."""


def _v3_mcp_servers(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS mcp_servers (id TEXT PRIMARY KEY, data TEXT NOT NULL)")


MIGRATIONS: dict[int, Migration] = {
    1: _v1_baseline,
    2: _v2_agentic_tables,
    3: _v3_mcp_servers,
}
LATEST_VERSION = max(MIGRATIONS)


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_info (k TEXT PRIMARY KEY, v TEXT)")
    row = conn.execute("SELECT v FROM schema_info WHERE k='version'").fetchone()
    return int(row[0]) if row else 1


def run_migrations(conn: sqlite3.Connection) -> int:
    current = current_version(conn)
    if current > LATEST_VERSION:
        raise RuntimeError(
            f"database is newer (v{current}) than this ONI build (v{LATEST_VERSION}); upgrade ONI"
        )
    for version in range(current + 1, LATEST_VERSION + 1):
        MIGRATIONS[version](conn)
        conn.execute("INSERT OR REPLACE INTO schema_info VALUES('version', ?)", (str(version),))
        conn.commit()
    return LATEST_VERSION
