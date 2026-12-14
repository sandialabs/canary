# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Durability and transactional behaviour of the workspace DB."""

import sqlite3
from pathlib import Path

import pytest

from _canary.persistence import database as dbmod
from _canary.persistence.database import SCHEMA_VERSION
from _canary.persistence.database import DatabaseVersionError
from _canary.persistence.database import WorkspaceDatabase
from _canary.util import layout


def db_file(root: Path) -> Path:
    """The database file of a workspace at *root*, its directory made."""
    path = root / layout.DATABASE
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _pragma(db: WorkspaceDatabase, name: str):
    return db.connection.execute(f"PRAGMA {name}").fetchone()[0]


def test_journal_mode_is_durable(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        assert str(_pragma(db, "journal_mode")).upper() not in ("MEMORY", "OFF")
        # synchronous: 0=OFF, 1=NORMAL, 2=FULL
        assert int(_pragma(db, "synchronous")) >= 1
        assert int(_pragma(db, "foreign_keys")) == 1
    finally:
        db.close()


def test_journal_mode_never_memory_even_if_requested(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CANARY_DB_JOURNAL_MODE", "MEMORY")
    db = WorkspaceDatabase.create(tmp_path)
    try:
        assert str(_pragma(db, "journal_mode")).upper() == "DELETE"
        assert int(_pragma(db, "synchronous")) == 2
    finally:
        db.close()


def test_network_filesystems_use_rollback_journal(monkeypatch):
    monkeypatch.delenv("CANARY_DB_JOURNAL_MODE", raising=False)
    monkeypatch.setattr(dbmod, "_filesystem_type", lambda p: "nfs4")
    assert dbmod._journal_mode_for(Path("/x/y.sqlite3")) == "DELETE"
    monkeypatch.setattr(dbmod, "_filesystem_type", lambda p: "gpfs")
    assert dbmod._journal_mode_for(Path("/x/y.sqlite3")) == "DELETE"
    monkeypatch.setattr(dbmod, "_filesystem_type", lambda p: "ext4")
    assert dbmod._journal_mode_for(Path("/x/y.sqlite3")) == "WAL"


def test_schema_version_recorded(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        assert _pragma(db, "user_version") == SCHEMA_VERSION
    finally:
        db.close()


def test_newer_schema_is_refused(tmp_path: Path):
    conn = sqlite3.connect(db_file(tmp_path))
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(DatabaseVersionError):
        WorkspaceDatabase.load(tmp_path).connect()


def test_transaction_rolls_back_on_error(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            with db.transaction():
                db.connection.execute("INSERT INTO specs VALUES ('a', '{}')")
                # violates FOREIGN KEY (dep_id) REFERENCES specs
                db.connection.execute("INSERT INTO spec_deps VALUES ('a', 'missing')")
        assert db.connection.execute("SELECT COUNT(*) FROM specs").fetchone()[0] == 0
        assert not db.connection.in_transaction
    finally:
        db.close()


def test_transaction_rolls_back_on_keyboard_interrupt(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        with pytest.raises(KeyboardInterrupt):
            with db.transaction():
                db.connection.execute("INSERT INTO specs VALUES ('a', '{}')")
                raise KeyboardInterrupt
        assert db.connection.execute("SELECT COUNT(*) FROM specs").fetchone()[0] == 0
    finally:
        db.close()


def test_nested_transactions_join_outer(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        with pytest.raises(RuntimeError):
            with db.transaction():
                db.connection.execute("INSERT INTO specs VALUES ('a', '{}')")
                with db.transaction():
                    db.connection.execute("INSERT INTO specs VALUES ('b', '{}')")
                raise RuntimeError
        assert db.connection.execute("SELECT COUNT(*) FROM specs").fetchone()[0] == 0
    finally:
        db.close()


def test_temp_table_does_not_leak_after_error(tmp_path: Path):
    db = WorkspaceDatabase.create(tmp_path)
    try:
        with pytest.raises(RuntimeError):
            with db._temp_ids(["a", "b"]):
                raise RuntimeError
        # Previously: "table _ids already exists" on every later call.
        assert db.get_upstream_ids(["a"]) == set()
        assert db.get_downstream_ids(["a"]) == set()
    finally:
        db.close()


def test_opening_a_current_database_does_not_wait_for_a_writer(tmp_path: Path, monkeypatch):
    WorkspaceDatabase.create(tmp_path).close()
    writer = sqlite3.connect(db_file(tmp_path), isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # a running session mid-write
    real_connect = sqlite3.connect
    monkeypatch.setattr(
        dbmod.sqlite3, "connect", lambda *a, **kw: real_connect(*a, **{**kw, "timeout": 0.1})
    )
    db = WorkspaceDatabase.load(tmp_path)
    try:
        db.connect()
        assert db.get_results() == {}
    finally:
        db.close()
        writer.rollback()
        writer.close()
