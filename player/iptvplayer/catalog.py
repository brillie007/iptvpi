"""Bronnen synchroniseren naar de catalogus en de catalogus doorzoeken."""
import hashlib
import json
import logging
import threading
import time

from . import config, db, epg
from .net import FetchError
from .sources import make_source

log = logging.getLogger("catalog")

_sources = {}         # source_id -> (signature, Source)
_sync_lock = threading.Lock()
status = {"running": False, "message": "", "last": 0, "errors": {}}


SOURCE_SCHEMA = 3  # ophogen als bronnen anders gaan laden: dan wordt alles één keer opnieuw opgehaald


def _signature(cfg: dict) -> str:
    return hashlib.sha256((json.dumps(cfg, sort_keys=True) + f"|{SOURCE_SCHEMA}").encode()).hexdigest()[:16]


def current_source_cfgs() -> list:
    state = config.load_state()
    cfgs = state.get("sources") or []
    if not cfgs and not config.PORTAL_URL:
        cfgs = config.local_sources()
    out = []
    for i, c in enumerate(cfgs):
        c = dict(c)
        c.setdefault("id", f"s{i + 1}")
        c["id"] = str(c["id"])
        if c.get("enabled", True):
            out.append(c)
    return out


def get_source(source_id: str):
    for cfg in current_source_cfgs():
        if cfg["id"] == source_id:
            sig = _signature(cfg)
            cached = _sources.get(source_id)
            if cached and cached[0] == sig:
                return cached[1]
            src = make_source(cfg)
            _sources[source_id] = (sig, src)
            return src
    raise FetchError("Bron bestaat niet meer")


def _store(source_id, cats, items):
    c = db.conn()
    c.execute("DELETE FROM categories WHERE source_id=?", (source_id,))
    c.execute("DELETE FROM items WHERE source_id=?", (source_id,))
    c.executemany(
        "INSERT OR REPLACE INTO categories(id,source_id,kind,name,ext_id,sort,loaded) VALUES(?,?,?,?,?,?,?)",
        [(f"{source_id}:{k['kind']}:{k['ext_id']}", source_id, k["kind"], k["name"], k["ext_id"], i,
          k.get("loaded", 1)) for i, k in enumerate(cats)])
    _insert_items(source_id, items)


def _insert_items(source_id, items):
    db.conn().executemany(
        "INSERT OR REPLACE INTO items(id,source_id,kind,category_id,name,logo,number,epg_id,ref,extra,sort) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        [(f"{source_id}:{it['kind']}:{it['ext_id']}", source_id, it["kind"],
          f"{source_id}:{_cat_kind(it)}:{it['cat']}", it["name"], it.get("logo"), it.get("number"),
          it.get("epg_id"), it.get("ref"), json.dumps(it.get("extra") or {}), i) for i, it in enumerate(items)])


def _cat_kind(it):
    # Bij Stalker kan een serie in een film-categorie staan; categorie-soort volgt de categorie.
    return it.get("cat_kind") or it["kind"]


def sync_all(force=False):
    """Haalt alle bronnen op die gewijzigd of verouderd zijn, daarna de EPG."""
    if not _sync_lock.acquire(blocking=False):
        return False
    try:
        status.update(running=True, message="Bronnen bijwerken…", errors={})
        cfgs = current_source_cfgs()
        src_hours, _ = refresh_hours()
        ids = {c["id"] for c in cfgs}
        c = db.conn()
        # Opruimen van verwijderde bronnen
        for r in db.rows("SELECT source_id FROM sources_meta"):
            if r["source_id"] not in ids:
                for t in ("categories", "items", "sources_meta"):
                    c.execute(f"DELETE FROM {t} WHERE source_id=?", (r["source_id"],))
        c.commit()
        changed = False
        for cfg in cfgs:
            sig = _signature(cfg)
            meta = db.one("SELECT * FROM sources_meta WHERE source_id=?", (cfg["id"],))
            fresh = meta and meta["signature"] == sig and meta["status"] == "ok" and \
                time.time() - (meta["last_sync"] or 0) < src_hours * 3600
            if fresh and not force:
                continue
            status["message"] = f"Laden: {cfg.get('name') or cfg['id']}"
            try:
                src = get_source(cfg["id"])
                cats, items = src.sync()
                # Stalker: categorie-soort meegeven voor items die als serie in een VOD-categorie staan
                _store(cfg["id"], cats, items)
                c.execute("INSERT OR REPLACE INTO sources_meta VALUES(?,?,?,?)",
                          (cfg["id"], sig, int(time.time()), "ok"))
                c.commit()
                changed = True
                log.info("Bron %s: %d categorieën, %d items", cfg["id"], len(cats), len(items))
            except Exception as e:  # noqa: BLE001
                c.rollback()
                log.warning("Bron %s mislukt: %s", cfg["id"], e)
                status["errors"][cfg["id"]] = str(e)
                c.execute("INSERT OR REPLACE INTO sources_meta VALUES(?,?,?,?)",
                          (cfg["id"], sig, int(time.time()), f"fout: {e}"))
                c.commit()
        if changed or force or _epg_stale():
            status["message"] = "Gids (EPG) bijwerken…"
            urls = []
            for cfg in cfgs:
                try:
                    urls += get_source(cfg["id"]).epg_urls()
                except Exception:  # noqa: BLE001
                    pass
            epg.refresh(list(dict.fromkeys(urls)), epg.guide_urls(config.load_state().get("settings")))
            _epg_mark()
        status.update(message="Klaar", last=int(time.time()))
        return True
    finally:
        status["running"] = False
        _sync_lock.release()


def refresh_hours():
    """(bronnen, gids) in uren: hoe vaak de zenderlijst en de tv-gids opnieuw worden opgehaald."""
    r = config.load_state().get("refresh") or {}
    try:
        src = float(r.get("sources") or config.SOURCE_REFRESH_HOURS)
        gids = float(r.get("epg") or config.EPG_REFRESH_HOURS)
    except (TypeError, ValueError):
        src, gids = config.SOURCE_REFRESH_HOURS, config.EPG_REFRESH_HOURS
    return max(1.0, min(src, 24 * 14)), max(1.0, min(gids, 24 * 7))


def set_refresh_hours(sources=None, gids=None):
    state = config.load_state()
    r = state.setdefault("refresh", {})
    if sources is not None:
        r["sources"] = max(1, min(int(sources), 24 * 14))
    if gids is not None:
        r["epg"] = max(1, min(int(gids), 24 * 7))
    config.save_state(state)


def refresh_info():
    src_h, epg_h = refresh_hours()
    last = [r["last_sync"] for r in db.rows("SELECT last_sync FROM sources_meta WHERE status='ok'") if r["last_sync"]]
    return {"sources_hours": src_h, "epg_hours": epg_h, "running": bool(status.get("running")),
            "message": status.get("message"), "errors": status.get("errors") or {},
            "last_sources": min(last) if last else None, "last_epg": _epg_time() or None}


def _epg_time():
    try:
        return float(config.load_state().get("epg_last") or 0)
    except (TypeError, ValueError):
        return 0.0


def _epg_stale():
    return time.time() - _epg_time() > refresh_hours()[1] * 3600


def _epg_mark():
    state = config.load_state()
    state["epg_last"] = int(time.time())
    config.save_state(state)


def sync_async(force=False):
    threading.Thread(target=sync_all, kwargs={"force": force}, daemon=True).start()


# ---------- opvragen ----------

def _decode(item):
    if item and isinstance(item.get("extra"), str):
        try:
            item["extra"] = json.loads(item["extra"])
        except ValueError:
            item["extra"] = {}
    return item


def categories(kind: str):
    if kind == "favorites":
        return []
    return db.rows(
        "SELECT c.id, c.name, c.source_id, c.loaded, "
        "(SELECT COUNT(*) FROM items i WHERE i.category_id=c.id) AS count "
        "FROM categories c WHERE c.kind=? ORDER BY c.source_id, c.sort", (kind,))


def ensure_loaded(category_id: str):
    cat = db.one("SELECT * FROM categories WHERE id=?", (category_id,))
    if not cat or cat["loaded"]:
        return
    src = get_source(cat["source_id"])
    items = src.load_category(cat["kind"], cat["ext_id"])
    for it in items:
        it["cat_kind"] = cat["kind"]
    _insert_items(cat["source_id"], items)
    db.conn().execute("UPDATE categories SET loaded=1 WHERE id=?", (category_id,))
    db.conn().commit()


COUNTRIES = {
    "NL": "Nederland", "BE": "België", "EN": "Engelstalig", "UK": "Verenigd Koninkrijk", "GB": "Verenigd Koninkrijk",
    "US": "Verenigde Staten", "USA": "Verenigde Staten", "DE": "Duitsland", "FR": "Frankrijk", "ES": "Spanje",
    "IT": "Italië", "PT": "Portugal", "TR": "Turkije", "PL": "Polen", "AR": "Arabisch", "MA": "Marokko",
    "IN": "India", "PK": "Pakistan", "NO": "Noorwegen", "SE": "Zweden", "DK": "Denemarken", "FI": "Finland",
    "GR": "Griekenland", "RO": "Roemenië", "BG": "Bulgarije", "RU": "Rusland", "UA": "Oekraïne", "AL": "Albanië",
    "HR": "Kroatië", "RS": "Servië", "BA": "Bosnië", "CZ": "Tsjechië", "HU": "Hongarije", "CA": "Canada",
    "AU": "Australië", "BR": "Brazilië", "MX": "Mexico", "LAT": "Latijns-Amerika", "EXYU": "Ex-Joegoslavië",
    "KU": "Koerdisch", "SO": "Somalië", "SU": "Suriname", "AF": "Afrika", "IR": "Iran", "CN": "China",
    "JP": "Japan", "KR": "Korea", "PH": "Filipijnen", "TH": "Thailand", "VN": "Vietnam", "IL": "Israël",
    "CH": "Zwitserland", "AT": "Oostenrijk", "IE": "Ierland", "SI": "Slovenië", "SK": "Slowakije", "MK": "Macedonië",
}
COUNTRY_WORDS = {
    "NEDERLAND": "NL", "NEDERLANDS": "NL", "DUTCH": "NL", "HOLLAND": "NL", "BELGIE": "BE", "BELGIË": "BE",
    "BELGIUM": "BE", "VLAAMS": "BE", "ENGLISH": "EN", "ENGELS": "EN", "GERMAN": "DE", "DEUTSCH": "DE",
    "DUITS": "DE", "FRENCH": "FR", "FRANCE": "FR", "FRANS": "FR", "SPANISH": "ES", "ESPANA": "ES",
    "ITALIAN": "IT", "ITALIA": "IT", "TURKISH": "TR", "TURK": "TR", "TURKIYE": "TR", "ARABIC": "AR",
    "ARAB": "AR", "POLSKA": "PL", "POLISH": "PL", "PORTUGAL": "PT", "INDIAN": "IN", "HINDI": "IN",
    "EX-YU": "EXYU", "BALKAN": "EXYU", "KURDISH": "KU", "SURINAME": "SU", "AFRICA": "AF", "AFRIKA": "AF",
}
NOISE = {"VOD", "FILMS", "FILM", "MOVIES", "MOVIE", "SERIES", "SERIE", "TV", "HD", "FHD", "SD", "4K", "UHD",
         "HEVC", "H265", "VIP", "NEW", "NIEUW", "ALL", "ALLE"}
_SEP = __import__("re").compile(r"[|:\-\[\]()•»#★*_/]+")


def parse_category(name: str):
    """'NL | Actie', '|EN| Comedy 4K', 'Nederland - Kids', 'Kids NL' -> (land-code, landnaam, genre).
    Geen herkenbaar land: (None, None, genre)."""
    raw = (name or "").strip().replace("EX-YU", "EXYU").replace("Ex-Yu", "EXYU")
    tokens = [t for t in _SEP.sub(" ", raw).split() if t]
    code = None
    keep = []
    for i, t in enumerate(tokens):
        up = t.upper().strip(".,")
        word = COUNTRY_WORDS.get(up)
        found = word or (up if up in COUNTRIES and t == t.upper() else None)
        # alleen aan het begin of eind van de naam (niet 'IN the news' midden in een titel)
        if found and not code and (i <= 1 or i == len(tokens) - 1):
            code = found
            continue
        if found and code == found:
            continue
        keep.append(t)
    words = [w for w in keep if w.upper().strip(".,") not in NOISE]
    genre = " ".join(words).strip(" .,-")
    if genre.isupper():
        genre = genre.capitalize()
    genre = genre[:1].upper() + genre[1:]
    return code, COUNTRIES.get(code) if code else None, genre or "Algemeen"


def items(kind=None, category=None, q=None, offset=0, limit=200, categories=None, genre=None):
    sql = ("SELECT i.id,i.kind,i.name,i.logo,i.number,i.epg_id,i.category_id,i.extra,"
           "(f.item_id IS NOT NULL) AS fav FROM items i LEFT JOIN favorites f ON f.item_id=i.id")
    where, params = [], []
    if kind == "favorites":
        where.append("f.item_id IS NOT NULL")
    elif kind:
        where.append("i.category_id IN (SELECT id FROM categories WHERE kind=?)")
        params.append(kind)
    if category:
        ensure_loaded(category)
        where.append("i.category_id=?")
        params.append(category)
    elif categories:
        cats = [c for c in categories if c][:300]
        for c in cats:
            ensure_loaded(c)
        where.append(f"i.category_id IN ({','.join('?' * len(cats))})")
        params += cats
    if q:
        where.append("i.name LIKE ?")
        params.append(f"%{q}%")
    if genre:
        from . import meta
        meta._ensure()
        where.append("i.id IN (SELECT item_id FROM item_meta WHERE genres LIKE ?)")
        params.append(f"%|{genre}|%")
    if where:
        sql += " WHERE " + " AND ".join(where)
    order = "f.added" if kind == "favorites" else "i.source_id, COALESCE(i.number, 999999), i.sort"
    sql += f" ORDER BY {order} LIMIT ? OFFSET ?"
    params += [limit, offset]
    out = [_decode(r) for r in db.rows(sql, params)]
    for r in out:
        if r["kind"] == "live":
            r["now"] = (epg.now_next(epg.mapped_key(r["id"], r["epg_id"]), 1) or [None])[0]
    return out


def guide_grid(frm, to, category=None, categories=None, favorites=False, q=None, cursor=0, limit=30, only_epg=True):
    """Tv-gids-overzicht: zenders met hun programma's tussen frm en to.

    Zenders zonder gidsgegevens in die periode worden overgeslagen (only_epg), daarom wordt er
    per blok doorgezocht tot er genoeg rijen zijn; 'next' is waar het volgende blok begint."""
    frm, to = int(frm), int(to)
    limit = max(1, min(int(limit), 80))
    cursor = max(0, int(cursor))
    rows, scanned = [], 0
    while len(rows) < limit and scanned < 3000:
        batch = items(kind="favorites" if favorites else "live", category=category, categories=categories,
                      q=q, offset=cursor, limit=150)
        if not batch:
            cursor = None
            break
        for i, it in enumerate(batch):
            if it["kind"] != "live":
                continue
            key = epg.mapped_key(it["id"], it.get("epg_id"))
            progs = db.rows("SELECT start, stop, title, descr FROM epg WHERE epg_id=? AND start<? AND stop>? "
                            "ORDER BY start", (key, to, frm)) if key else []
            if progs or not only_epg:
                rows.append({"id": it["id"], "name": it["name"], "logo": it.get("logo"), "number": it.get("number"),
                             "fav": it.get("fav"), "archive": int((it.get("extra") or {}).get("archive") or 0),
                             "programs": progs})
                if len(rows) >= limit:
                    cursor += i + 1
                    break
        else:
            cursor += len(batch)
            scanned += len(batch)
            if len(batch) < 150:
                cursor = None
                break
            continue
        break
    return {"rows": rows, "next": cursor}


def get_item(item_id: str):
    return _decode(db.one("SELECT * FROM items WHERE id=?", (item_id,)))


_details_cache: dict = {}


def item_details(item_id: str):
    """Item met omschrijving, score, genre enz. (1 dag in het geheugen bewaard)."""
    it = get_item(item_id)
    if not it:
        return None
    it["resume"] = get_progress(it["id"])
    ex = it.get("extra") or {}
    det = {k: ex[k] for k in ("plot", "year", "rating", "genre", "director", "cast", "country", "duration")
           if ex.get(k) not in (None, "", "0")}
    if it["kind"] in ("movie", "series"):
        hit = _details_cache.get(it["id"])
        if hit and time.time() - hit[0] < 86400:
            det.update(hit[1])
        else:
            try:
                more = get_source(it["source_id"]).details(it) or {}
                _details_cache[it["id"]] = (time.time(), more)
                det.update(more)
            except Exception as e:  # noqa: BLE001  (gegevens zijn een extraatje)
                log.info("Geen details voor %s: %s", it["name"], e)
    it["details"] = det
    return it


def neighbour(item_id: str, step: int):
    """Volgende/vorige zender in dezelfde categorie (voor zappen)."""
    it = db.one("SELECT category_id FROM items WHERE id=?", (item_id,))
    if not it:
        return None
    ids = [r["id"] for r in db.rows(
        "SELECT id FROM items WHERE category_id=? ORDER BY COALESCE(number,999999), sort", (it["category_id"],))]
    if item_id not in ids or len(ids) < 2:
        return None
    return get_item(ids[(ids.index(item_id) + step) % len(ids)])


def toggle_favorite(item_id: str) -> bool:
    c = db.conn()
    if db.one("SELECT 1 AS x FROM favorites WHERE item_id=?", (item_id,)):
        c.execute("DELETE FROM favorites WHERE item_id=?", (item_id,))
        fav = False
    else:
        c.execute("INSERT INTO favorites VALUES(?,?)", (item_id, int(time.time())))
        fav = True
    c.commit()
    return fav


def refresh_guides():
    """Alleen de tv-gidsen opnieuw ophalen (na het wijzigen van de extra gidsen)."""
    if not _sync_lock.acquire(blocking=False):
        return False
    status["running"] = True
    try:
        status["message"] = "Gids (EPG) bijwerken…"
        urls = []
        for cfg in current_source_cfgs():
            try:
                urls += get_source(cfg["id"]).epg_urls()
            except Exception:  # noqa: BLE001
                pass
        epg.refresh(list(dict.fromkeys(urls)), epg.guide_urls(config.load_state().get("settings")))
        _epg_mark()
        status.update(message="Klaar", last=int(time.time()))
        return True
    finally:
        status["running"] = False
        _sync_lock.release()


def item_epg(item_id: str, limit: int = 8):
    it = get_item(item_id)
    if not it:
        return []
    rows = epg.now_next(epg.mapped_key(it["id"], it.get("epg_id")), max(1, min(int(limit), 80)))
    if not rows:
        try:
            rows = get_source(it["source_id"]).short_epg(it) or []
        except Exception:  # noqa: BLE001
            rows = []
    return rows


def archive(item_id: str):
    """Terug te kijken programma's van een zender."""
    it = get_item(item_id)
    if not it or it["kind"] != "live":
        raise ValueError("Onbekende zender")
    days = int((it.get("extra") or {}).get("archive") or 0)
    if not days:
        return {"days": 0, "programs": []}
    # gekoppelde extra gids gebruiken als die er is (voor terugvallen op de tv-gids)
    progs = get_source(it["source_id"]).archive_epg(dict(it, epg_id=epg.mapped_key(it["id"], it.get("epg_id")))) or []
    for p in progs:
        p["resume"] = get_progress(f"{it['id']}#arc{p['start']}")
    return {"days": days, "programs": progs, "channel": it["name"], "logo": it.get("logo")}


def archive_episode(prog: dict) -> dict:
    """Een programma uit de gids als 'aflevering' om af te spelen (spoelen, verder kijken)."""
    lt = time.localtime(int(prog["start"]))
    when = f"{('ma', 'di', 'wo', 'do', 'vr', 'za', 'zo')[lt.tm_wday]} {lt.tm_mday}-{lt.tm_mon} {lt.tm_hour:02d}:{lt.tm_min:02d}"
    return {"id": f"arc{int(prog['start'])}", "name": f"{prog.get('title') or 'Programma'} ({when})",
            "archive": {"start": int(prog["start"]), "stop": int(prog["stop"]), "start_str": prog["start_str"]}}


def series_info(item_id: str):
    it = get_item(item_id)
    if not it:
        raise FetchError("Onbekende serie")
    info = get_source(it["source_id"]).series_info(it)
    info["name"] = it["name"]
    info["logo"] = it.get("logo")
    return info


def save_progress(item_id, pos, dur):
    if not item_id or not dur or dur < 300:
        return
    c = db.conn()
    if pos > dur - 120:  # bijna uitgekeken -> niet meer hervatten
        c.execute("DELETE FROM progress WHERE item_id=?", (item_id,))
    else:
        c.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?)", (item_id, pos, dur, int(time.time())))
    c.commit()


def get_progress(item_id):
    r = db.one("SELECT position FROM progress WHERE item_id=?", (item_id,))
    return r["position"] if r else 0
