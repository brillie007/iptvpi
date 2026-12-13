"""XMLTV-gids downloaden en verwerken.

XMLTV-bestanden kunnen honderden MB zijn. Daarom: streamen naar schijf,
dan met iterparse doorlopen en alleen programma's bewaren voor zenders die
in de catalogus staan, binnen een venster van -3 uur tot +2 dagen.
"""
import gzip
import logging
import shutil
import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

from . import db
from .config import DATA_DIR
from .net import DEFAULT_UA

log = logging.getLogger("epg")

# Extra tv-gidsen (gratis XMLTV van epgshare01), gekoppeld op zendernaam
PRESETS = {
    "nl": ("Nederland – NPO, RTL, SBS, Ziggo Sport, ESPN, Viaplay en meer",
           "https://epgshare01.online/epgshare01/epg_ripper_NL1.xml.gz"),
    "be": ("België – VRT, VTM, Play Sports, Eleven",
           "https://epgshare01.online/epgshare01/epg_ripper_BE2.xml.gz"),
    "de": ("Duitsland – o.a. DAZN 1 en DAZN 2",
           "https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz"),
    "uk": ("Verenigd Koninkrijk – BBC, ITV, Sky Sports, TNT Sports",
           "https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz"),
}
DEFAULT_GUIDES = {"presets": ["nl"], "urls": []}
guide_status = {"time": 0, "results": {}}

_NOISE = re.compile(r"\b(uhd|fhd|hd|sd|hevc|h265|h264|4k|8k|50fps|60fps|1080p?|720p?|backup|raw|vip|live|multi|audio|nl\s*sub)\b")
_PREFIX = re.compile(r"^\s*(\[[^\]]{1,12}\]|\|[^|]{1,12}\||[a-z]{2,4}\s*[:|\-•]\s+|[a-z]{2,4}\s*[:|])\s*")
_COUNTRY_END = re.compile(r"[\s.\-(]+(nl|be|de|uk|gb|fr|es|it|us|tr)\)?$")


def norm_name(name: str) -> str:
    """'NL: Ziggo Sport 2 HD' -> 'ziggosport2'; 'Ziggo.Sport.2.nl' -> 'ziggosport2'."""
    n = (name or "").lower().replace("ᴴᴰ", "").replace("&", "en").replace("+", "plus")
    for _ in range(2):
        n = _PREFIX.sub("", n)
    n = _COUNTRY_END.sub("", n.replace(".", " ").strip())
    n = re.sub(r"\(.*?\)", " ", n)
    n = _NOISE.sub(" ", n)
    return re.sub(r"[^a-z0-9]", "", n)


_COUNTRY_PREFIX = re.compile(r"^\W*([a-z]{2,3})\W*[:|\]\-•]")
_SAME = {"gb": "uk", "en": "uk", "nld": "nl", "ger": "de", "deu": "de", "bel": "be", "vl": "be"}


def name_country(name: str):
    """'NL: Ziggo Sport' -> 'nl'; geen landcode -> None."""
    m = _COUNTRY_PREFIX.match((name or "").lower())
    if not m:
        return None
    cc = _SAME.get(m.group(1), m.group(1))
    return cc if cc in ("nl", "be", "de", "uk", "fr", "es", "it", "us", "tr", "pl", "pt", "at", "ch") else None


def _variants(n: str):
    """Ook 'espn' <-> 'espn1' (Ziggo Sport = Ziggo Sport 1)."""
    yield n
    if n.endswith("1") and not n.endswith("11") and len(n) > 2:
        yield n[:-1]
    elif n and not n[-1].isdigit():
        yield n + "1"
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


def import_named(url: str, todo: dict, keep: dict, assigned: dict) -> tuple:
    """Extra tv-gids: zenders koppelen op naam en programma's bewaren onder 'g:<gids-id>'.
    todo: item_id -> genormaliseerde naam; keep: item_id -> seconden terug.
    assigned wordt aangevuld met item_id -> epg_key. Geeft (programma's, gekoppelde zenders)."""
    tmp = DATA_DIR / "epg_download.tmp"
    _download(url, tmp)
    try:
        # 1e ronde: alleen de zenders van de gids lezen
        index = {}
        with _open(tmp) as fh:
            for _, el in ET.iterparse(fh, events=("end",)):
                if el.tag == "channel":
                    cid = el.get("id") or ""
                    for nm in [cid] + [d.text or "" for d in el.findall("display-name")]:
                        for v in _variants(norm_name(nm)):
                            if v and v not in index:
                                index[v] = cid
                    el.clear()
                elif el.tag == "programme":
                    el.clear()
        # koppelen: exacte naam, dan 'begint met' als dat maar één gids-zender oplevert
        prefixes = {}
        for k, cid in index.items():
            for i in range(6, len(k) + 1):
                prefixes.setdefault(k[:i], set()).add(cid)
        chan_keep, matched = {}, set()
        for item_id, (n, cc) in todo.items():
            if item_id in assigned or not n:
                continue
            cid = next((index[v] for v in _variants(n) if v in index), None)
            if not cid and len(n) >= 6 and len(prefixes.get(n, ())) == 1:
                cid = next(iter(prefixes[n]))
            if cid and cc:
                gc = _SAME.get(cid.rsplit(".", 1)[-1].lower(), cid.rsplit(".", 1)[-1].lower()) if "." in cid else None
                if gc and len(gc) == 2 and gc != cc:
                    cid = None          # 'UK: ESPN' niet aan de Nederlandse ESPN-gids koppelen
            if cid:
                assigned[item_id] = "g:" + cid
                matched.add(cid)
                chan_keep[cid] = max(chan_keep.get(cid, WINDOW_BEFORE), keep.get(item_id, WINDOW_BEFORE))
        # 2e ronde: programma's van de gekoppelde zenders bewaren
        now = time.time()
        hi = now + WINDOW_AFTER
        batch, count, seen = [], 0, set()
        c = db.conn()
        if matched:
            with _open(tmp) as fh:
                for _, el in ET.iterparse(fh, events=("end",)):
                    if el.tag != "programme":
                        if el.tag == "channel":
                            el.clear()
                        continue
                    cid = el.get("channel") or ""
                    if cid in matched:
                        start, stop = _parse_time(el.get("start")), _parse_time(el.get("stop"))
                        if start and stop and stop > now - chan_keep.get(cid, WINDOW_BEFORE) and start < hi:
                            key = "g:" + cid
                            batch.append((key, start, stop, el.findtext("title") or "", (el.findtext("desc") or "")[:600]))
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
    return count, len([1 for v in assigned.values() if v[2:] in matched])


def guide_urls(settings: dict) -> list:
    g = (settings or {}).get("extra_epg") or DEFAULT_GUIDES
    urls = [PRESETS[k][1] for k in g.get("presets", []) if k in PRESETS]
    urls += [u.strip() for u in g.get("urls", []) if str(u).strip().startswith(("http://", "https://"))]
    return list(dict.fromkeys(urls))


def refresh_extra(urls: list) -> dict:
    """Extra gidsen ophalen en zenders er op naam aan koppelen."""
    result = {}
    live = db.rows("SELECT id, name, extra FROM items WHERE kind='live'")
    todo, keep = {}, {}
    for r in live:
        todo[r["id"]] = (norm_name(r["name"]), name_country(r["name"]))
        try:
            days = int((json.loads(r["extra"] or "{}") or {}).get("archive") or 0)
        except (ValueError, TypeError, AttributeError):
            days = 0
        keep[r["id"]] = min(days, 14) * 86400 or WINDOW_BEFORE
    assigned, failed = {}, False
    for url in urls:
        try:
            n, m = import_named(url, todo, keep, assigned)
            result[url] = {"programs": n, "channels": m}
        except Exception as e:  # noqa: BLE001
            log.warning("Extra gids mislukt (%s): %s", url, e)
            result[url] = {"error": str(e)}
            failed = True
    c = db.conn()
    if not failed or assigned:
        if not failed:
            c.execute("DELETE FROM epg_map")
        c.executemany("INSERT OR REPLACE INTO epg_map(item_id, epg_key) VALUES(?,?)", list(assigned.items()))
        c.commit()
    _map_cache.clear()
    guide_status.update(time=int(time.time()), results=result)
    return result


_map_cache = {}


def mapped_key(item_id: str, own: str | None):
    """Welke gids bij een zender hoort: de extra gids als die gekoppeld is, anders die van de provider."""
    if not _map_cache:
        _map_cache.update({r["item_id"]: r["epg_key"] for r in db.rows("SELECT item_id, epg_key FROM epg_map")})
        _map_cache.setdefault("__loaded__", "")
    return _map_cache.get(item_id) or own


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


def refresh(urls: list, extra_urls=None) -> dict:
    wanted = _keep_windows()
    result = {}
    _cleared.clear()
    for url in (urls if wanted else []):
        try:
            result[url] = import_xmltv(url, wanted)
        except Exception as e:  # noqa: BLE001 - EPG mag nooit de app laten crashen
            log.warning("EPG mislukt: %s", e)
            result[url] = f"fout: {e}"
    if extra_urls:
        result.update(refresh_extra(extra_urls))
    elif extra_urls is not None:
        db.conn().execute("DELETE FROM epg_map")
        _map_cache.clear()
    now = int(time.time())
    long_keep = [k for k, v in wanted.items() if v > WINDOW_BEFORE]
    for r in db.rows("SELECT m.epg_key, i.extra FROM epg_map m JOIN items i ON i.id=m.item_id"):
        try:
            if int((json.loads(r["extra"] or "{}") or {}).get("archive") or 0):
                long_keep.append(r["epg_key"])
        except (ValueError, TypeError, AttributeError):
            pass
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
