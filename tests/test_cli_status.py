"""`jiro status` must read the configured database, not a guessed path."""

from __future__ import annotations

import sqlite3

from jiro.cli import _storage_summary


def _make_db(path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE memories (id TEXT PRIMARY KEY);
        CREATE TABLE memory_facts (id TEXT PRIMARY KEY);
        CREATE TABLE cache (key TEXT PRIMARY KEY);
        CREATE TABLE watch_rules (id TEXT PRIMARY KEY, enabled INTEGER);
        """
    )
    conn.execute("INSERT INTO memories (id) VALUES ('m1')")
    conn.execute("INSERT INTO memories (id) VALUES ('m2')")
    conn.execute("INSERT INTO memory_facts (id) VALUES ('f1')")
    conn.execute("INSERT INTO cache (key) VALUES ('k1')")
    conn.execute("INSERT INTO watch_rules (id, enabled) VALUES ('w1', 1)")
    conn.execute("INSERT INTO watch_rules (id, enabled) VALUES ('w2', 0)")
    conn.commit()
    conn.close()


def test_storage_summary_counts_rows(tmp_path) -> None:
    db = tmp_path / "jiro.db"
    _make_db(db)
    counts = _storage_summary(str(db))
    assert counts["memories"] == 2
    assert counts["facts"] == 1
    assert counts["cache_entries"] == 1
    assert counts["watch_rules"] == 2
    assert counts["watches"] == 1


def test_storage_summary_tolerates_an_older_schema(tmp_path) -> None:
    db = tmp_path / "old.db"
    sqlite3.connect(db).close()
    counts = _storage_summary(str(db))
    assert counts["memories"] == 0
    assert counts["threads"] == 0


def test_storage_summary_never_creates_the_database(tmp_path) -> None:
    db = tmp_path / "missing.db"
    counts = _storage_summary(str(db))
    assert counts == {}
    assert not db.exists()
