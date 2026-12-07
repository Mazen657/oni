import sqlite3

import pytest

from oni.db import Database, Repo
from oni.persistence import DocumentRepository, LATEST_VERSION, current_version, run_migrations


def test_fresh_database_records_latest_version():
    db = Database()
    assert current_version(db.conn) == LATEST_VERSION
    assert db.conn.execute("SELECT v FROM schema_info WHERE k='version'").fetchone()["v"] == str(LATEST_VERSION)


def test_migrations_are_idempotent():
    db = Database()
    assert run_migrations(db.conn) == LATEST_VERSION
    assert run_migrations(db.conn) == LATEST_VERSION


def test_legacy_database_data_is_preserved(tmp_path):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE kv (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    conn.execute("INSERT INTO kv VALUES('a', '{\"id\":\"a\",\"value\":1}')")
    conn.commit()
    conn.close()

    db = Database(str(path))
    assert Repo(db, "kv").get("a")["value"] == 1
    assert current_version(db.conn) == LATEST_VERSION


def test_newer_database_is_rejected(tmp_path):
    path = tmp_path / "future.db"
    db = Database(str(path))
    db.conn.execute("UPDATE schema_info SET v='99' WHERE k='version'")
    db.conn.commit()

    with pytest.raises(RuntimeError, match="newer"):
        Database(str(path))


def test_sqlite_repository_satisfies_contract():
    assert isinstance(Repo(Database(), "kv"), DocumentRepository)
