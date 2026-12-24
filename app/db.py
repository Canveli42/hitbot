from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from .config import settings

SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_CURVE = {1:0.283,2:0.152,3:0.099,4:0.071,5:0.055,6:0.044,7:0.036,8:0.030,9:0.026,10:0.023,11:0.010,12:0.005}

def connect():
    settings.ensure_dirs()
    c = sqlite3.connect(settings.db_path, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=10000")
    return c

@contextmanager
def get_db():
    c = connect()
    try: yield c
    finally: c.close()

@contextmanager
def tx():
    c = connect()
    try:
        c.execute("BEGIN IMMEDIATE"); yield c; c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK"); raise
    finally: c.close()

def log(level, message, scope=None):
    with get_db() as c:
        c.execute("INSERT INTO events(level, scope, message) VALUES (?,?,?)", (level, scope, message))

def migrate():
    with get_db() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(keywords)")}
        if "daily_cap" not in cols:
            c.execute("ALTER TABLE keywords ADD COLUMN daily_cap INTEGER")
        c.execute("UPDATE settings SET value='300' WHERE key='session_timeout_s' "
                  "AND CAST(value AS INTEGER) < 120")

def init_db():
    settings.ensure_dirs()
    with get_db() as c:
        c.executescript(SCHEMA.read_text(encoding="utf-8"))
    migrate()
    with tx() as c:
        for b, v in DEFAULT_CURVE.items():
            c.execute("INSERT OR IGNORE INTO ctr_curve(bucket, ctr, source) VALUES (?,?,'default')", (b, v))

def get_setting(key, default=None):
    with get_db() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default

def set_setting(key, value):
    with tx() as c:
        c.execute("INSERT INTO settings(key,value,updated_at) VALUES (?,?,datetime('now')) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
                  (key, value))
