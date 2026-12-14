import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    uid          TEXT PRIMARY KEY,
    scope        TEXT NOT NULL,
    source       TEXT NOT NULL,
    company      TEXT NOT NULL,
    title        TEXT NOT NULL,
    url          TEXT,
    locations    TEXT,
    description  TEXT,
    posted_ts    REAL,
    first_seen   REAL NOT NULL,
    closed_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_listings_first_seen ON listings(first_seen);
CREATE INDEX IF NOT EXISTS idx_listings_scope ON listings(scope);

CREATE TABLE IF NOT EXISTS matches (
    uid       TEXT NOT NULL,
    search    TEXT NOT NULL,
    notified  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, search)
);

CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT
);

CREATE TABLE IF NOT EXISTS scopes (
    scope           TEXT PRIMARY KEY,
    initialized_at  REAL NOT NULL
);
"""


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_meta(conn, key, default=None):
    r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta(key,value) VALUES (?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    conn.commit()
