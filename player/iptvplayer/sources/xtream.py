"""Xtream Codes API (server-URL + gebruikersnaam + wachtwoord)."""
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
                              "plot": s.get("plot"), "year": s.get("year") or s.get("releaseDate")},
                })
        return cats, items

    def resolve(self, item, episode=None):
        u, p = urllib.parse.quote(self.user), urllib.parse.quote(self.pwd)
        subs = []
        if item["kind"] == "live":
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
        return {"seasons": seasons, "plot": info.get("plot"), "cover": info.get("cover")}

    def epg_urls(self):
        urls = super().epg_urls()
        if urls:
            return urls
        q = urllib.parse.urlencode({"username": self.user, "password": self.pwd})
        return [f"{self.base}/xmltv.php?{q}"]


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
