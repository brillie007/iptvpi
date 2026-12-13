"""SQLite-opslag voor catalogus, EPG, favorieten en kijkvoortgang."""
import sqlite3
import threading

from .config import DATA_DIR

_local = threading.local()
DB_PATH = DATA_DIR / "catalog.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,          -- "<bron>:<soort>:<extern id>"
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,           -- live | movie | series
    ext_id TEXT NOT NULL,
    name TEXT NOT NULL,
    sort INTEGER DEFAULT 0,
    loaded INTEGER DEFAULT 1      -- 0 = items nog op te halen (Stalker, lazy)
);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,          -- "<bron>:<soort>:<extern id>"
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    category_id TEXT,
    name TEXT NOT NULL,
    logo TEXT,
    number INTEGER,
    epg_id TEXT,
    ref TEXT,                     -- stream-URL of bron-specifieke verwijzing
    extra TEXT,                   -- JSON met overige velden
    sort INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_items_cat ON items(category_id, sort);
CREATE INDEX IF NOT EXISTS ix_items_kind ON items(kind, source_id);
CREATE INDEX IF NOT EXISTS ix_items_name ON items(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS epg (
    epg_id TEXT NOT NULL,
    start INTEGER NOT NULL,
    stop INTEGER NOT NULL,
    title TEXT,
    descr TEXT,
    PRIMARY KEY (epg_id, start)
);
CREATE TABLE IF NOT EXISTS epg_map (      -- zender -> extra tv-gids (gekoppeld op naam)
    item_id TEXT PRIMARY KEY,
    epg_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    item_id TEXT PRIMARY KEY,
    added INTEGER
);
CREATE TABLE IF NOT EXISTS progress (
    key TEXT PRIMARY KEY,         -- item_id of item_id#episode_id
    position REAL,
    duration REAL,
    updated INTEGER
);
CREATE TABLE IF NOT EXISTS sources_meta (
    source_id TEXT PRIMARY KEY,
    signature TEXT,
    synced INTEGER,
    status TEXT
);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.executescript(SCHEMA)
        _local.conn = c
    return c


def rows(sql, params=()):
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def one(sql, params=()):
    r = conn().execute(sql, params).fetchone()
    return dict(r) if r else None
