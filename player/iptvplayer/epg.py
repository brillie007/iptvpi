"""XMLTV-gids downloaden en verwerken.

XMLTV-bestanden kunnen honderden MB zijn. Daarom: streamen naar schijf,
dan met iterparse doorlopen en alleen programma's bewaren voor zenders die
in de catalogus staan, binnen een venster van -3 uur tot +2 dagen.
"""
import gzip
import logging
import shutil
import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

from . import db
from .config import DATA_DIR
from .net import DEFAULT_UA

log = logging.getLogger("epg")
WINDOW_BEFORE = 3 * 3600
WINDOW_AFTER = 48 * 3600


def _parse_time(s: str) -> int | None:
    s = (s or "").strip()
    try:
        if " " in s:
            return int(datetime.strptime(s[:20], "%Y%m%d%H%M%S %z").timestamp())
        return int(datetime.strptime(s[:14], "%Y%m%d%H%M%S").timestamp())
    except ValueError:
        return None


def _download(url: str, dest):
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=180) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f, length=1 << 20)


def _open(path):
    with open(path, "rb") as f:
        magic = f.read(2)
    return gzip.open(path, "rb") if magic == b"\x1f\x8b" else open(path, "rb")


def import_xmltv(url: str, wanted) -> int:
    """Importeert één XMLTV-bron. Geeft het aantal opgeslagen programma's terug."""
    tmp = DATA_DIR / "epg_download.tmp"
    _download(url, tmp)
    now = time.time()
    hi = now + WINDOW_AFTER
    # per zender hoe ver terug we bewaren (zenders met terugkijken: hun aantal dagen)
    keep = wanted if isinstance(wanted, dict) else {w: WINDOW_BEFORE for w in wanted}
    wanted_lower = {w.lower(): w for w in keep}
    batch, count, seen = [], 0, set()
    c = db.conn()
    try:
        with _open(tmp) as fh:
            for _, el in ET.iterparse(fh, events=("end",)):
                if el.tag != "programme":
                    if el.tag == "channel":
                        el.clear()
                    continue
                ch = el.get("channel") or ""
                key = wanted_lower.get(ch.lower())
                if key:
                    start, stop = _parse_time(el.get("start")), _parse_time(el.get("stop"))
                    if start and stop and stop > now - keep[key] and start < hi:
                        title = el.findtext("title") or ""
                        desc = el.findtext("desc") or ""
                        batch.append((key, start, stop, title, desc[:600]))
                        seen.add(key)
                el.clear()
                if len(batch) >= 2000:
                    _flush(c, batch, seen)
                    count += len(batch)
                    batch = []
        if batch:
            _flush(c, batch, seen)
            count += len(batch)
        c.commit()
    finally:
        tmp.unlink(missing_ok=True)
    return count


_cleared = set()


def _flush(c, batch, seen):
    # Oude gegevens van een zender pas weggooien als er nieuwe binnenkomen.
    for key in seen - _cleared:
        c.execute("DELETE FROM epg WHERE epg_id=?", (key,))
        _cleared.add(key)
    c.executemany("INSERT OR REPLACE INTO epg(epg_id,start,stop,title,descr) VALUES(?,?,?,?,?)", batch)


def _keep_windows() -> dict:
    """epg_id -> hoeveel seconden terug bewaren (meer voor zenders met terugkijken)."""
    keep = {}
    for r in db.rows("SELECT epg_id, extra FROM items WHERE kind='live' AND epg_id IS NOT NULL"):
        days = 0
        try:
            days = int((json.loads(r["extra"] or "{}") or {}).get("archive") or 0)
        except (ValueError, TypeError, AttributeError):
            pass
        keep[r["epg_id"]] = max(keep.get(r["epg_id"], WINDOW_BEFORE), min(days, 14) * 86400 or WINDOW_BEFORE)
    return keep


def refresh(urls: list) -> dict:
    wanted = _keep_windows()
    result = {}
    if not wanted:
        return result
    _cleared.clear()
    for url in urls:
        try:
            result[url] = import_xmltv(url, wanted)
        except Exception as e:  # noqa: BLE001 - EPG mag nooit de app laten crashen
            log.warning("EPG mislukt: %s", e)
            result[url] = f"fout: {e}"
    now = int(time.time())
    long_keep = [k for k, v in wanted.items() if v > WINDOW_BEFORE]
    db.conn().execute("DELETE FROM epg WHERE stop < ?", (now - 14 * 86400,))
    if long_keep:
        db.conn().execute("CREATE TEMP TABLE IF NOT EXISTS epg_keep(epg_id TEXT PRIMARY KEY)")
        db.conn().execute("DELETE FROM epg_keep")
        db.conn().executemany("INSERT OR IGNORE INTO epg_keep VALUES(?)", [(k,) for k in long_keep])
        db.conn().execute("DELETE FROM epg WHERE stop < ? AND epg_id NOT IN (SELECT epg_id FROM epg_keep)", (now - WINDOW_BEFORE,))
    else:
        db.conn().execute("DELETE FROM epg WHERE stop < ?", (now - WINDOW_BEFORE,))
    db.conn().commit()
    return result


def past(epg_id: str, since: int):
    """Uitgezonden (en lopende) programma's sinds 'since' (voor terugkijken)."""
    if not epg_id:
        return []
    return db.rows("SELECT start, stop, title, descr FROM epg WHERE epg_id=? AND stop>? AND start<=? ORDER BY start",
                   (epg_id, since, int(time.time())))


def now_next(epg_id: str, limit=6):
    if not epg_id:
        return []
    now = int(time.time())
    return db.rows("SELECT start, stop, title, descr FROM epg WHERE epg_id=? AND stop>? ORDER BY start LIMIT ?",
                   (epg_id, now, limit))
