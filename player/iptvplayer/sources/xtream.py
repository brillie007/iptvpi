"""Xtream Codes API (server-URL + gebruikersnaam + wachtwoord)."""
import base64
import math
import time
import urllib.parse

from ..net import FetchError, fetch_json
from .base import Source


class XtreamSource(Source):
    type = "xtream"

    def __init__(self, cfg):
        super().__init__(cfg)
        url = cfg["url"].strip().rstrip("/")
        # Gebruikers plakken soms een volledige get.php-link; haal daar de basis uit.
        p = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(p.query)
        self.base = f"{p.scheme}://{p.netloc}"
        self.user = cfg.get("username") or (q.get("username") or [""])[0]
        self.pwd = cfg.get("password") or (q.get("password") or [""])[0]
        self.live_ext = cfg.get("live_format", "ts")  # ts of m3u8

    def _api(self, action=None, **params):
        q = {"username": self.user, "password": self.pwd}
        if action:
            q["action"] = action
        q.update(params)
        return fetch_json(f"{self.base}/player_api.php?{urllib.parse.urlencode(q)}", timeout=120)

    def sync(self):
        auth = self._api()
        info = auth.get("user_info", {}) if isinstance(auth, dict) else {}
        if str(info.get("auth", "1")) == "0":
            raise FetchError("Xtream-login geweigerd (controleer gebruikersnaam/wachtwoord)")
        cats, items = [], []
        for kind, cat_action, list_action, id_field in (
            ("live", "get_live_categories", "get_live_streams", "stream_id"),
            ("movie", "get_vod_categories", "get_vod_streams", "stream_id"),
            ("series", "get_series_categories", "get_series", "series_id"),
        ):
            try:
                c_list = self._api(cat_action) or []
                s_list = self._api(list_action) or []
            except FetchError:
                if kind == "live":
                    raise
                continue  # sommige accounts hebben geen VOD/series
            known = set()
            for c in c_list:
                cid = str(c.get("category_id"))
                known.add(cid)
                cats.append({"ext_id": cid, "kind": kind, "name": c.get("category_name") or cid, "loaded": 1})
            for i, s in enumerate(s_list):
                cid = str(s.get("category_id"))
                if cid not in known:
                    known.add(cid)
                    cats.append({"ext_id": cid, "kind": kind, "name": "Overig", "loaded": 1})
                num = s.get("num")
                items.append({
                    "ext_id": str(s.get(id_field)), "kind": kind, "cat": cid,
                    "name": s.get("name") or "?",
                    "logo": s.get("stream_icon") or s.get("cover"),
                    "number": int(num) if str(num).isdigit() and kind == "live" else None,
                    "epg_id": s.get("epg_channel_id") or None,
                    "ref": str(s.get(id_field)),
                    "extra": {"ext": s.get("container_extension"), "rating": s.get("rating"),
                              "plot": s.get("plot"), "year": s.get("year") or s.get("releaseDate"),
                              "genre": s.get("genre"),
                              # terugkijken: aantal dagen dat de provider deze zender bewaart
                              "archive": _archive_days(s) if kind == "live" else 0},
                })
        return cats, items

    def resolve(self, item, episode=None):
        u, p = urllib.parse.quote(self.user), urllib.parse.quote(self.pwd)
        subs = []
        if item["kind"] == "live" and episode and episode.get("archive"):
            # Terugkijken: /timeshift/<user>/<pass>/<minuten>/<JJJJ-MM-DD:UU-MM>/<zender>.ts
            a = episode["archive"]
            minutes = max(1, math.ceil((int(a["stop"]) - int(a["start"])) / 60))
            url = f"{self.base}/timeshift/{u}/{p}/{minutes}/{a['start_str']}/{item['ref']}.ts"
        elif item["kind"] == "live":
            url = f"{self.base}/live/{u}/{p}/{item['ref']}.{self.live_ext}"
        elif item["kind"] == "movie":
            ext = (item.get("extra") or {}).get("ext") or "mp4"
            try:
                info = self._api("get_vod_info", vod_id=item["ref"])
                md = (info or {}).get("movie_data") or {}
                ext = md.get("container_extension") or ext
                subs = _subtitle_urls((info or {}).get("info") or {})
            except FetchError:
                pass
            url = f"{self.base}/movie/{u}/{p}/{item['ref']}.{ext}"
        else:
            if not episode:
                raise FetchError("Kies eerst een aflevering")
            ext = episode.get("ext") or "mp4"
            url = f"{self.base}/series/{u}/{p}/{episode['id']}.{ext}"
            subs = episode.get("subtitles") or []
        return {"url": url, "headers": {}, "user_agent": None, "subtitles": subs}

    def details(self, item):
        if item["kind"] == "movie":
            data = self._api("get_vod_info", vod_id=item["ref"]) or {}
        elif item["kind"] == "series":
            data = self._api("get_series_info", series_id=item["ref"]) or {}
        else:
            return {}
        return _details_from_info((data or {}).get("info") or {})

    def series_info(self, item):
        data = self._api("get_series_info", series_id=item["ref"]) or {}
        eps = data.get("episodes") or {}
        if isinstance(eps, list):  # sommige panels geven een lijst van lijsten
            eps = {str(i + 1): v for i, v in enumerate(eps)}
        seasons = []
        for snum in sorted(eps.keys(), key=lambda s: int(s) if str(s).isdigit() else 999):
            episodes = []
            for e in eps[snum]:
                info = e.get("info") or {}
                episodes.append({
                    "id": str(e.get("id")),
                    "name": e.get("title") or f"Aflevering {e.get('episode_num')}",
                    "num": e.get("episode_num"),
                    "ext": e.get("container_extension") or "mp4",
                    "plot": info.get("plot"),
                    "duration": info.get("duration"),
                    "subtitles": _subtitle_urls(info),
                })
            seasons.append({"name": f"Seizoen {snum}", "num": snum, "episodes": episodes})
        info = data.get("info") or {}
        out = _details_from_info(info)
        out.update({"seasons": seasons, "plot": out.get("plot") or info.get("plot"), "cover": info.get("cover")})
        return out

    def _server_offset(self):
        """Verschil (seconden) tussen de klok van de server en UTC; voor de starttijd in het timeshift-adres."""
        try:
            info = (self._api() or {}).get("server_info") or {}
            now_txt = str(info.get("time_now") or "")
            if len(now_txt) >= 16:
                srv = time.mktime(time.strptime(now_txt[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")) - time.timezone
                off = round((srv - time.time()) / 900) * 900          # op een kwartier afronden
                if abs(off) <= 14 * 3600:
                    return off
        except (FetchError, ValueError, OverflowError):
            pass
        return None

    def archive_epg(self, item):
        """Programma's die terug te kijken zijn (en wat er nu speelt), oudste eerst."""
        days = int((item.get("extra") or {}).get("archive") or 0)
        now = time.time()
        oldest = now - max(days, 1) * 86400
        try:
            data = self._api("get_simple_data_table", stream_id=item["ref"]) or {}
        except FetchError:
            data = {}
        rows = data.get("epg_listings") if isinstance(data, dict) else data if isinstance(data, list) else None
        rows = [r for r in rows or [] if isinstance(r, dict)]
        # Sommige panels vullen 'has_archive' niet in: dan alles binnen de bewaartermijn tonen
        use_flag = any(str(r.get("has_archive", "")) == "1" for r in rows)
        offset = None
        out = []
        for r in rows:
            start, stop = _ts(r.get("start_timestamp")), _ts(r.get("stop_timestamp") or r.get("end_timestamp"))
            if start is None or stop is None:
                continue
            playing = start <= now < stop
            if start > now or stop < oldest:
                continue
            if use_flag and not (str(r.get("has_archive", "0")) == "1" or playing):
                continue
            start_str = _server_time(r.get("start"), None)
            if not start_str:
                if offset is None:
                    offset = self._server_offset() or 0
                start_str = time.strftime("%Y-%m-%d:%H-%M", time.gmtime(start + offset))
            out.append({"start": start, "stop": stop, "now": playing, "start_str": start_str,
                        "title": _b64(r.get("title")) or "Programma", "descr": _b64(r.get("description"))})
        if not out and item.get("epg_id"):
            # Geen terugkijkgids van de provider: de gewone tv-gids gebruiken
            from .. import epg
            past = epg.past(item["epg_id"], int(oldest))
            if past:
                offset = self._server_offset()
                for p in past:
                    st = int(p["start"])
                    ss = time.strftime("%Y-%m-%d:%H-%M", time.gmtime(st + offset)) if offset is not None \
                        else time.strftime("%Y-%m-%d:%H-%M", time.localtime(st))
                    out.append({"start": st, "stop": int(p["stop"]), "now": st <= now < int(p["stop"]),
                                "start_str": ss, "title": p["title"] or "Programma", "descr": p["descr"] or ""})
        out.sort(key=lambda x: x["start"])
        return out

    def epg_urls(self):
        urls = super().epg_urls()
        if urls:
            return urls
        q = urllib.parse.urlencode({"username": self.user, "password": self.pwd})
        return [f"{self.base}/xmltv.php?{q}"]


def _archive_days(s: dict) -> int:
    if str(s.get("tv_archive", "0")) != "1":
        return 0
    try:
        return max(1, int(float(s.get("tv_archive_duration") or 1)))
    except (TypeError, ValueError):
        return 1


def _b64(v):
    if not v:
        return ""
    try:
        return base64.b64decode(v).decode("utf-8", "replace").strip()
    except (ValueError, TypeError):
        return str(v)


def _server_time(start_text, ts):
    """'2026-12-12 20:30:00' -> '2026-12-12:20-30' (zelfde tijdzone als de server)."""
    t = str(start_text or "").strip()
    if len(t) >= 16 and t[4] == "-" and t[10] in " T":
        return f"{t[:10]}:{t[11:13]}-{t[14:16]}"
    return time.strftime("%Y-%m-%d:%H-%M", time.localtime(ts)) if ts else None


def _ts(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _subtitle_urls(info: dict) -> list:
    """Sommige panels sturen externe ondertitels mee; neem ze over als ze er zijn."""
    out = []
    subs = info.get("subtitles") or info.get("subtitle") or []
    if isinstance(subs, str):
        subs = [subs]
    for s in subs:
        if isinstance(s, dict):
            s = s.get("url") or s.get("file")
        if isinstance(s, str) and s.startswith(("http://", "https://")):
            out.append(s)
    return out


def _first(info: dict, *keys):
    for k in keys:
        v = info.get(k)
        if isinstance(v, list):
            v = next((x for x in v if x), None)
        if v not in (None, "", "0", 0, "N/A"):
            return str(v).strip()
    return None


def _details_from_info(info: dict) -> dict:
    """Xtream 'info'-blok (get_vod_info / get_series_info) naar vaste velden."""
    if not isinstance(info, dict):
        return {}
    rating = _first(info, "rating", "rating_imdb")
    try:
        rating = f"{float(rating):.1f}" if rating else None
        if rating == "0.0":
            rating = None
    except ValueError:
        pass
    dur = _first(info, "duration")
    if not dur and str(info.get("episode_run_time") or "").isdigit():
        dur = f"{info['episode_run_time']} min"
    if dur and ":" in dur:  # 01:52:00 -> 1 u 52 min
        try:
            h, m = (int(x) for x in dur.split(":")[:2])
            dur = f"{h} u {m} min" if h else f"{m} min"
        except ValueError:
            pass
    year = _first(info, "year", "releasedate", "releaseDate", "release_date")
    if year and len(year) >= 4 and year[:4].isdigit():
        year = year[:4]
    out = {
        "plot": _first(info, "plot", "description"),
        "rating": rating,
        "year": year,
        "genre": _first(info, "genre"),
        "duration": dur,
        "director": _first(info, "director"),
        "cast": _first(info, "cast", "actors"),
        "country": _first(info, "country"),
        "backdrop": _first(info, "backdrop_path"),
        "poster": _first(info, "movie_image", "cover_big", "cover"),
        "tmdb_id": _first(info, "tmdb_id", "tmdb"),
    }
    return {k: v for k, v in out.items() if v}
