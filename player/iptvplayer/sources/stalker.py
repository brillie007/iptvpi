"""Stalker / Ministra / MAG-portalen (portal-URL + MAC-adres).

De app doet zich voor als een MAG-kastje: juiste User-Agent, MAC in een cookie,
handshake -> token -> get_profile. Portalen verschillen onderling; deze client
volgt het gangbare protocol en probeert de bekende API-paden.
"""
import hashlib
import threading
import time
import urllib.parse

from ..config import TIMEZONE
from ..net import FetchError, fetch_json
from .base import Source

MAG_UA = ("Mozilla/5.0 (QtEmbedded; U; Linux; C) AppleWebKit/533.3 "
          "(KHTML, like Gecko) MAG200 stbapp ver: 2 rev: 250 Safari/533.3")
PAGE_LIMIT = 60  # max pagina's per VOD-categorie (beschermt tegen eindeloos laden)


class StalkerSource(Source):
    type = "stalker"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.portal = cfg["url"].strip()
        self.mac = (cfg.get("mac") or "").strip().upper()
        if not self.mac:
            raise FetchError("MAG-portaal heeft een MAC-adres nodig")
        h = hashlib.sha256(self.mac.encode()).hexdigest().upper()
        self.sn = h[:13]
        self.device_id = h
        self.device_id2 = hashlib.sha256((self.mac + "2").encode()).hexdigest().upper()
        self.token = None
        self.token_time = 0
        self.api = None
        self._lock = threading.Lock()

    # ---------- verbinding ----------

    def _candidates(self):
        p = urllib.parse.urlsplit(self.portal if "://" in self.portal else "http://" + self.portal)
        root = f"{p.scheme}://{p.netloc}"
        path = p.path.rstrip("/")
        cands = []
        if path.endswith(".php"):
            cands.append(root + path)
        if path.endswith("/c"):
            cands.append(root + path[:-2] + "/portal.php")
            cands.append(root + path[:-2] + "/server/load.php")
        cands += [root + "/portal.php", root + "/stalker_portal/server/load.php",
                  root + "/server/load.php", root + "/c/portal.php"]
        seen, out = set(), []
        for c in cands:
            if c not in seen:
                seen.add(c)
                out.append(c)
        return out, root + (path if path.endswith("/c") else "/c") + "/"

    def _headers(self, with_token=True):
        _, referer = self._candidates()
        h = {
            "User-Agent": MAG_UA,
            "X-User-Agent": "Model: MAG250; Link: WiFi",
            "Referer": referer,
            "Cookie": f"mac={urllib.parse.quote(self.mac)}; stb_lang=en; timezone={urllib.parse.quote(TIMEZONE)}",
            "Accept": "*/*",
        }
        if with_token and self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _call(self, api, params, with_token=True):
        params = dict(params)
        params["JsHttpRequest"] = "1-xml"
        url = f"{api}?{urllib.parse.urlencode(params)}"
        data = fetch_json(url, headers=self._headers(with_token), timeout=40)
        if not isinstance(data, dict):
            raise FetchError("Onverwacht antwoord van portaal")
        return data.get("js")

    def connect(self, force=False):
        with self._lock:
            if self.token and not force and time.time() - self.token_time < 3000:
                return
            errors = []
            cands, _ = self._candidates()
            if self.api:
                cands = [self.api] + [c for c in cands if c != self.api]
            for api in cands:
                try:
                    self.token = None
                    js = self._call(api, {"type": "stb", "action": "handshake", "token": "",
                                          "prehash": "0"}, with_token=False)
                    tok = (js or {}).get("token") if isinstance(js, dict) else None
                    if not tok:
                        errors.append(f"{api}: geen token")
                        continue
                    self.token = tok
                    self.api = api
                    prof = self._call(api, {
                        "type": "stb", "action": "get_profile", "hd": "1",
                        "ver": "ImageDescription: 0.2.18-r23-250; ImageDate: Thu Sep 13 11:31:16 EEST 2018; "
                               "PORTAL version: 5.6.2; API Version: JS API version: 343; STB API version: 146; "
                               "Player Engine version: 0x58c",
                        "num_banks": "2", "sn": self.sn, "stb_type": "MAG250", "client_type": "STB",
                        "image_version": "218", "video_out": "hdmi", "device_id": self.device_id,
                        "device_id2": self.device_id2, "signature": "", "auth_second_step": "1",
                        "hw_version": "1.7-BD-00", "not_valid_token": "0",
                        "timestamp": str(int(time.time())), "api_signature": "262",
                    })
                    if isinstance(prof, dict) and prof.get("status") == 2:
                        raise FetchError("Portaal weigert dit MAC-adres (niet geactiveerd?)")
                    self.token_time = time.time()
                    return
                except FetchError as e:
                    errors.append(f"{api}: {e}")
            self.token = None
            raise FetchError("MAG-portaal niet bereikbaar. " + " | ".join(errors[-3:]))

    def _q(self, params):
        self.connect()
        try:
            return self._call(self.api, params)
        except FetchError:
            self.connect(force=True)
            return self._call(self.api, params)

    # ---------- catalogus ----------

    def sync(self):
        cats, items = [], []
        genres = self._q({"type": "itv", "action": "get_genres"}) or []
        genre_names = {}
        for g in genres:
            gid = str(g.get("id"))
            if gid == "*":
                continue
            genre_names[gid] = g.get("title") or gid
            cats.append({"ext_id": gid, "kind": "live", "name": genre_names[gid], "loaded": 1})
        ch = self._q({"type": "itv", "action": "get_all_channels"}) or {}
        data = ch.get("data", []) if isinstance(ch, dict) else ch
        for c in data:
            gid = str(c.get("tv_genre_id"))
            if gid not in genre_names:
                genre_names[gid] = "Overig"
                cats.append({"ext_id": gid, "kind": "live", "name": "Overig", "loaded": 1})
            num = c.get("number")
            items.append({
                "ext_id": str(c.get("id")), "kind": "live", "cat": gid,
                "name": c.get("name") or "?", "logo": c.get("logo") or None,
                "number": int(num) if str(num).isdigit() else None,
                "epg_id": c.get("xmltv_id") or None, "ref": c.get("cmd") or "",
                "extra": {"ch_id": c.get("id"), "use_link": str(c.get("use_http_tmp_link", "1"))},
            })
        # VOD-categorieën; items worden per categorie geladen zodra je ze opent.
        for kind, typ in (("movie", "vod"), ("series", "series")):
            try:
                vc = self._q({"type": typ, "action": "get_categories"}) or []
            except FetchError:
                vc = []
            for c in vc:
                cid = str(c.get("id"))
                if cid == "*":
                    continue
                cats.append({"ext_id": f"{typ}:{cid}", "kind": kind, "name": c.get("title") or cid, "loaded": 0})
        return cats, items

    def load_category(self, kind, cat_ext_id):
        typ, _, cid = cat_ext_id.partition(":")
        out = []
        page = 1
        while page <= PAGE_LIMIT:
            js = self._q({"type": typ, "action": "get_ordered_list", "category": cid, "genre": cid,
                          "p": str(page), "sortby": "added", "fav": "0", "hd": "0"}) or {}
            data = js.get("data", []) if isinstance(js, dict) else []
            for v in data:
                is_series = str(v.get("is_series", "0")) == "1" or typ == "series"
                out.append({
                    "ext_id": f"{typ}:{v.get('id')}", "kind": "series" if is_series else "movie",
                    "cat": cat_ext_id, "name": v.get("name") or "?",
                    "logo": v.get("screenshot_uri") or v.get("cover_big") or None,
                    "number": None, "epg_id": None, "ref": v.get("cmd") or "",
                    "extra": {"typ": typ, "vid": v.get("id"), "plot": v.get("description"),
                              "year": v.get("year"), "rating": v.get("rating_imdb"),
                              "genre": v.get("genres_str"), "director": v.get("director"),
                              "cast": v.get("actors"), "country": v.get("country"),
                              "duration": f"{v['time']} min" if str(v.get("time") or "").isdigit() and v.get("time") != "0" else None},
                })
            total = int(js.get("total_items") or 0) if isinstance(js, dict) else 0
            per = int(js.get("max_page_items") or 14) if isinstance(js, dict) else 14
            if not data or page * per >= total:
                break
            page += 1
        return out

    def series_info(self, item):
        extra = item.get("extra") or {}
        typ, vid = extra.get("typ", "vod"), extra.get("vid")
        js = self._q({"type": typ, "action": "get_ordered_list", "movie_id": str(vid),
                      "season_id": "0", "episode_id": "0", "p": "1"}) or {}
        seasons = []
        for s in (js.get("data", []) if isinstance(js, dict) else []):
            eps = []
            for n in s.get("series") or []:
                eps.append({"id": f"{s.get('id')}:{n}", "name": f"Aflevering {n}", "num": n,
                            "cmd": s.get("cmd"), "series": n})
            seasons.append({"name": s.get("name") or "Seizoen", "num": s.get("id"), "episodes": eps})
        return {"seasons": seasons, "plot": extra.get("plot")}

    def details(self, item):
        ex = item.get("extra") or {}
        keys = ("plot", "year", "rating", "genre", "director", "cast", "country", "duration")
        return {k: str(ex[k]) for k in keys if ex.get(k) not in (None, "", "0", "N/A")}

    def _link(self, typ, cmd, series=""):
        js = self._q({"type": typ, "action": "create_link", "cmd": cmd, "series": str(series),
                      "forced_storage": "undefined", "disable_ad": "0", "download": "0"}) or {}
        url = js.get("cmd") if isinstance(js, dict) else None
        if not url:
            raise FetchError("Portaal gaf geen stream-link terug")
        return _strip_cmd(url)

    def resolve(self, item, episode=None):
        extra = item.get("extra") or {}
        if item["kind"] == "live":
            cmd = item["ref"]
            url = _strip_cmd(cmd)
            # Bij de meeste portalen is een tijdelijke link nodig.
            if extra.get("use_link", "1") != "0" or "localhost" in url or not url.startswith("http"):
                url = self._link("itv", cmd)
        elif episode:
            url = self._link(extra.get("typ", "vod"), episode.get("cmd") or item["ref"], episode.get("series", ""))
        else:
            url = self._link(extra.get("typ", "vod"), item["ref"])
        return {"url": url, "headers": {"Cookie": self._headers()["Cookie"]},
                "user_agent": MAG_UA, "subtitles": []}

    def short_epg(self, item):
        ch_id = (item.get("extra") or {}).get("ch_id")
        if not ch_id:
            return None
        try:
            js = self._q({"type": "itv", "action": "get_short_epg", "ch_id": str(ch_id), "size": "10"})
        except FetchError:
            return None
        out = []
        for p in js or []:
            try:
                out.append({"start": int(p.get("start_timestamp")), "stop": int(p.get("stop_timestamp")),
                            "title": p.get("name"), "descr": p.get("descr")})
            except (TypeError, ValueError):
                continue
        return out


def _strip_cmd(cmd: str) -> str:
    cmd = (cmd or "").strip()
    for prefix in ("ffmpeg ", "ffrt ", "ffrt2 ", "ffrt3 ", "auto "):
        if cmd.lower().startswith(prefix):
            return cmd[len(prefix):].strip()
    return cmd
