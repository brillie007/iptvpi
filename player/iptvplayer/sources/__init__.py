import logging
import urllib.parse

from ..net import FetchError
from .m3u import M3USource
from .stalker import StalkerSource
from .xtream import XtreamSource

log = logging.getLogger("sources")


def xtream_link(url: str) -> bool:
    """Is dit een M3U-link van een Xtream-panel (get.php?username=..&password=..)?"""
    try:
        p = urllib.parse.urlsplit(url or "")
        q = urllib.parse.parse_qs(p.query)
    except ValueError:
        return False
    return p.path.endswith("get.php") and bool(q.get("username")) and bool(q.get("password"))


class AutoXtreamSource(XtreamSource):
    """M3U-link van een Xtream-panel: gebruik de Xtream-koppeling (omschrijvingen, scores,
    series per seizoen, gids). Lukt die niet, dan valt hij terug op de gewone M3U-lijst."""

    type = "m3u"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.m3u = M3USource(cfg)
        self.mode = "xtream"

    def sync(self):
        try:
            cats, items = super().sync()
            if items:
                self.mode = "xtream"
                return cats, items
            raise FetchError("Xtream-koppeling gaf geen zenders")
        except FetchError as e:
            log.info("%s: Xtream-koppeling lukt niet (%s), gewone M3U-lijst gebruikt", self.name, e)
            self.mode = "m3u"
            cats, items = self.m3u.sync()
            for it in items:
                it.setdefault("extra", {})["src"] = "m3u"
            return cats, items

    def _is_m3u(self, item):
        # Xtream-items hebben een nummer als ref; lijst-items een volledige URL
        return (item.get("extra") or {}).get("src") == "m3u" or str(item.get("ref", "")).startswith(("http://", "https://"))

    def resolve(self, item, episode=None):
        return self.m3u.resolve(item, episode) if self._is_m3u(item) else super().resolve(item, episode)

    def details(self, item):
        return {} if self._is_m3u(item) else super().details(item)

    def archive_epg(self, item):
        return [] if self._is_m3u(item) else super().archive_epg(item)

    def series_info(self, item):
        return self.m3u.series_info(item) if self._is_m3u(item) else super().series_info(item)

    def epg_urls(self):
        if self.mode == "m3u":
            return self.m3u.epg_urls()
        return super().epg_urls()


TYPES = {"m3u": M3USource, "xtream": XtreamSource, "stalker": StalkerSource, "mag": StalkerSource}


def make_source(cfg: dict):
    typ = (cfg.get("type") or "m3u").lower()
    if typ == "m3u" and xtream_link(cfg.get("url", "")) and not cfg.get("force_m3u"):
        return AutoXtreamSource(cfg)
    cls = TYPES.get(typ)
    if not cls:
        raise ValueError(f"Onbekend brontype: {cfg.get('type')}")
    return cls(cfg)
