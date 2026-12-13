"""SQLite-catalogus: zenders, films, series, categorieën, EPG en favorieten."""
import sqlite3
import threading

from .config import DB_PATH

_local = threading.local()

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,          -- "<bron>:<soort>:<extern id>"
    source_id TEXT NOT NULL,
    kind TEXT NOT NULL,           -- live | movie | series
    name TEXT NOT NULL,
    ext_id TEXT,
    sort INTEGER DEFAULT 0,
    loaded INTEGER DEFAULT 1      -- 0 = items nog niet opgehaald (Stalker laadt per categorie)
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
    descr TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_epg ON epg(epg_id, start);
CREATE TABLE IF NOT EXISTS epg_map (      -- zender -> extra tv-gids (gekoppeld op naam)
    item_id TEXT PRIMARY KEY,
    epg_key TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    item_id TEXT PRIMARY KEY,
    added INTEGER
);
CREATE TABLE IF NOT EXISTS progress (
    item_id TEXT PRIMARY KEY,     -- verder kijken bij films/afleveringen
    position REAL,
    duration REAL,
    updated INTEGER
);
CREATE TABLE IF NOT EXISTS sources_meta (
    source_id TEXT PRIMARY KEY,
    signature TEXT,
    last_sync INTEGER,
    status TEXT
);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        _local.conn = c
    return c


def rows(sql, params=()):
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def one(sql, params=()):
    r = conn().execute(sql, params).fetchone()
    return dict(r) if r else None
