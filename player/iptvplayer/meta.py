"""Genres (en jaar/score) per film en serie, voor het genrefilter.

Providers zetten genres niet in de categorienaam maar bij elke film. Daarom haalt
een rustige achtergrondtaak per film de gegevens op (Xtream: get_vod_info), één
verzoek per ~1,5 seconde, en bewaart ze. De lijst met genres groeit zo vanzelf.
Wat de gebruiker filtert (gekozen land) wordt eerst bekeken.
"""
import json
import logging
import re
import threading
import time

from . import db

log = logging.getLogger("meta")

SCHEMA = """
CREATE TABLE IF NOT EXISTS item_meta (
    item_id TEXT PRIMARY KEY,
    genres TEXT,          -- '|Drama|Thriller|'
    year TEXT,
    rating TEXT,
    fetched INTEGER,
    ok INTEGER
);
"""

GENRES = {
    "action": ["Actie"], "actie": ["Actie"], "adventure": ["Avontuur"], "avontuur": ["Avontuur"],
    "action & adventure": ["Actie", "Avontuur"], "action and adventure": ["Actie", "Avontuur"],
    "animation": ["Animatie"], "animatie": ["Animatie"], "anime": ["Animatie"], "tekenfilm": ["Animatie"],
    "comedy": ["Komedie"], "komedie": ["Komedie"], "comedie": ["Komedie"], "humor": ["Komedie"],
    "crime": ["Misdaad"], "misdaad": ["Misdaad"], "documentary": ["Documentaire"], "documentaire": ["Documentaire"],
    "drama": ["Drama"], "family": ["Familie"], "familie": ["Familie"], "fantasy": ["Fantasy"],
    "history": ["Geschiedenis"], "historisch": ["Geschiedenis"], "geschiedenis": ["Geschiedenis"],
    "horror": ["Horror"], "music": ["Muziek"], "muziek": ["Muziek"], "musical": ["Muziek"],
    "mystery": ["Mysterie"], "mysterie": ["Mysterie"], "romance": ["Romantiek"], "romantiek": ["Romantiek"],
    "romantisch": ["Romantiek"], "romantic": ["Romantiek"],
    "science fiction": ["Sciencefiction"], "sciencefiction": ["Sciencefiction"], "sci-fi": ["Sciencefiction"],
    "scifi": ["Sciencefiction"], "sf": ["Sciencefiction"],
    "sci-fi & fantasy": ["Sciencefiction", "Fantasy"], "sci-fi and fantasy": ["Sciencefiction", "Fantasy"],
    "thriller": ["Thriller"], "spanning": ["Thriller"], "suspense": ["Thriller"],
    "war": ["Oorlog"], "oorlog": ["Oorlog"], "war & politics": ["Oorlog"], "western": ["Western"],
    "kids": ["Kinderen"], "kinderen": ["Kinderen"], "jeugd": ["Kinderen"], "children": ["Kinderen"],
    "reality": ["Reality"], "tv movie": ["Tv-film"], "tv-film": ["Tv-film"], "tv film": ["Tv-film"],
    "biography": ["Biografie"], "biografie": ["Biografie"], "sport": ["Sport"], "sports": ["Sport"],
    "news": ["Nieuws"], "nieuws": ["Nieuws"], "talk": ["Talkshow"], "talkshow": ["Talkshow"], "soap": ["Soap"],
    "erotiek": [], "erotic": [], "adult": [],
}
_SPLIT = re.compile(r"\s*(?:,|/|\||;|\s-\s)\s*")


def normalize_genres(text) -> list:
    """'Action & Adventure, Drama' -> ['Actie', 'Avontuur', 'Drama'] (Nederlandse namen, vaste lijst)."""
    if not text:
        return []
    if isinstance(text, list):
        text = ", ".join(str(t) for t in text)
    out = []
    for part in _SPLIT.split(str(text)):
        p = part.strip().strip(".").lower()
        if not p:
            continue
        if p in GENRES:
            out += GENRES[p]
        elif " & " in p or " en " in p or " and " in p:
            for sub in re.split(r"\s+(?:&|en|and)\s+", p):
                out += GENRES.get(sub.strip(), [])
    return list(dict.fromkeys(out))


def _ensure():
    db.conn().executescript(SCHEMA)


def save(item_id, genres, year=None, rating=None, ok=1):
    _ensure()
    g = "|" + "|".join(genres) + "|" if genres else ""
    db.conn().execute("INSERT OR REPLACE INTO item_meta(item_id,genres,year,rating,fetched,ok) VALUES(?,?,?,?,?,?)",
                      (item_id, g, year, rating, int(time.time()), ok))
    db.conn().commit()


def seed_from_items():
    """Genres die al in de lijst zaten (series bij Xtream, MAG-portalen) direct overnemen."""
    _ensure()
    rows = db.rows("SELECT i.id, i.extra FROM items i LEFT JOIN item_meta m ON m.item_id=i.id "
                   "WHERE i.kind IN ('movie','series') AND m.item_id IS NULL AND i.extra LIKE '%genre%'")
    n = 0
    for r in rows:
        try:
            ex = json.loads(r["extra"] or "{}")
        except ValueError:
            continue
        g = normalize_genres(ex.get("genre"))
        if g:
            save(r["id"], g, ex.get("year"), ex.get("rating"))
            n += 1
    return n


def genre_counts(kind, categories=None):
    _ensure()
    where, params = ["i.kind=?"], [kind]
    if categories:
        where.append(f"i.category_id IN ({','.join('?' * len(categories))})")
        params += categories
    w = " AND ".join(where)
    total = db.one(f"SELECT COUNT(*) AS n FROM items i WHERE {w}", params)["n"]
    done = db.one(f"SELECT COUNT(*) AS n FROM items i JOIN item_meta m ON m.item_id=i.id WHERE {w}", params)["n"]
    counts = {}
    for r in db.rows(f"SELECT m.genres FROM items i JOIN item_meta m ON m.item_id=i.id WHERE {w} AND m.genres<>''",
                     params):
        for g in r["genres"].strip("|").split("|"):
            if g:
                counts[g] = counts.get(g, 0) + 1
    genres = sorted(({"genre": g, "count": c} for g, c in counts.items()), key=lambda x: x["genre"])
    return {"genres": genres, "done": done, "total": total}


# ---------------- achtergrondtaak ----------------

_focus: list = []
_focus_lock = threading.Lock()
_wake = threading.Event()


def set_focus(categories):
    """Categorieën die de gebruiker nu bekijkt: die eerst."""
    with _focus_lock:
        _focus[:] = list(categories or [])[:300]
    _wake.set()


def _next_batch(limit=40):
    with _focus_lock:
        focus = list(_focus)
    base = ("SELECT i.* FROM items i LEFT JOIN item_meta m ON m.item_id=i.id "
            "WHERE i.kind IN ('movie','series') AND m.item_id IS NULL")
    if focus:
        rows = db.rows(base + f" AND i.category_id IN ({','.join('?' * len(focus))}) LIMIT ?", focus + [limit])
        if rows:
            return rows
    return db.rows(base + " ORDER BY i.kind='series' DESC, i.sort LIMIT ?", [limit])


def run(get_source, is_playing, delay=1.5):
    """Draait voor altijd in een eigen thread."""
    _ensure()
    time.sleep(60)  # eerst de rest laten opstarten
    try:
        seed_from_items()
    except Exception as e:  # noqa: BLE001
        log.info("Genres overnemen mislukt: %s", e)
    errors = 0
    while True:
        try:
            batch = _next_batch()
        except Exception as e:  # noqa: BLE001  (bijv. database bezig met verversen)
            log.info("Genre-index wacht: %s", e)
            time.sleep(60)
            continue
        if not batch:
            _wake.wait(1800)
            _wake.clear()
            try:
                seed_from_items()
            except Exception:  # noqa: BLE001
                pass
            continue
        for it in batch:
            try:
                it["extra"] = json.loads(it.get("extra") or "{}")
            except ValueError:
                it["extra"] = {}
            g = normalize_genres(it["extra"].get("genre"))
            year, rating = it["extra"].get("year"), it["extra"].get("rating")
            if not g:
                try:
                    src = get_source(it["source_id"])
                    det = src.details(it) or {}
                    g = normalize_genres(det.get("genre"))
                    year, rating = det.get("year") or year, det.get("rating") or rating
                    errors = 0
                except Exception as e:  # noqa: BLE001
                    errors += 1
                    if errors >= 5:
                        log.info("Genre-index pauzeert 10 min na fouten (%s)", e)
                        time.sleep(600)
                        errors = 0
                    continue
                time.sleep(delay * (3 if is_playing() else 1))
            save(it["id"], g, year, rating)
            if _wake.is_set():  # focus gewijzigd: opnieuw kiezen
                _wake.clear()
                break
