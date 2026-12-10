"""M3U / M3U8-playlists (#EXTM3U met #EXTINF-regels)."""
import hashlib
import re
from pathlib import Path

from ..net import fetch_text
from .base import Source

ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
VOD_EXT = (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".wmv", ".flv", ".webm")


def _classify(url: str, group: str) -> str:
    u = url.lower().split("?")[0]
    if "/series/" in u:
        return "series"
    if "/movie/" in u or u.endswith(VOD_EXT):
        return "movie"
    g = group.lower()
    if any(w in g for w in ("vod", "movie", "film")):
        return "movie"
    if any(w in g for w in ("series", "serie", "tv show")):
        return "series"
    return "live"


def parse_m3u(text: str):
    """Leest een M3U en geeft (header_attrs, entries) terug."""
    header = {}
    entries = []
    cur = None
    opts = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTM3U"):
            header = dict(ATTR_RE.findall(line))
        elif line.startswith("#EXTINF"):
            attrs = dict(ATTR_RE.findall(line))
            # Naam staat na de laatste komma buiten aanhalingstekens
            name = line.rsplit('",', 1)[-1] if '",' in line else line.split(",", 1)[-1]
            if "," in name and name.startswith("#EXTINF"):
                name = name.split(",", 1)[-1]
            cur = {"attrs": attrs, "name": name.strip() or attrs.get("tvg-name", "Zonder naam")}
        elif line.startswith("#EXTGRP:") and cur is not None:
            cur["attrs"].setdefault("group-title", line[8:].strip())
        elif line.startswith("#EXTVLCOPT:"):
            k, _, v = line[11:].partition("=")
            opts[k.strip().lower()] = v.strip()
        elif line.startswith("#"):
            continue
        else:
            if cur is None:
                cur = {"attrs": {}, "name": line.rsplit("/", 1)[-1]}
            cur["url"] = line
            cur["opts"] = opts
            entries.append(cur)
            cur, opts = None, {}
    return header, entries


class M3USource(Source):
    type = "m3u"

    def _load_text(self) -> str:
        url = self.cfg["url"]
        if url.startswith(("http://", "https://")):
            return fetch_text(url, timeout=120)
        return Path(url.replace("file://", "")).read_text(errors="replace")

    def sync(self):
        header, entries = parse_m3u(self._load_text())
        self._header_epg = header.get("url-tvg") or header.get("x-tvg-url")
        cats = {}
        items = []
        for i, e in enumerate(entries):
            a = e["attrs"]
            group = a.get("group-title") or "Overig"
            kind = _classify(e["url"], group)
            cat_key = (kind, group)
            if cat_key not in cats:
                cats[cat_key] = {"ext_id": hashlib.md5(group.encode()).hexdigest()[:10],
                                 "kind": kind, "name": group, "loaded": 1}
            ext = hashlib.md5(f"{e['url']}|{e['name']}".encode()).hexdigest()[:16]
            num = a.get("tvg-chno")
            items.append({
                "ext_id": ext, "kind": kind, "cat": cats[cat_key]["ext_id"],
                "name": e["name"], "logo": a.get("tvg-logo"),
                "number": int(num) if num and num.isdigit() else None,
                "epg_id": a.get("tvg-id") or None, "ref": e["url"],
                "extra": {"playable": True,  # ook 'series'-regels zijn losse afleveringen
                          "ua": e["opts"].get("http-user-agent"),
                          "referer": e["opts"].get("http-referrer"),
                          "sub": a.get("subtitles") or a.get("tvg-subtitles")},
            })
        return list(cats.values()), items

    def resolve(self, item, episode=None):
        extra = item.get("extra") or {}
        headers = {}
        if extra.get("referer"):
            headers["Referer"] = extra["referer"]
        subs = [extra["sub"]] if extra.get("sub") else []
        return {"url": item["ref"], "headers": headers, "user_agent": extra.get("ua"), "subtitles": subs}

    def epg_urls(self):
        urls = super().epg_urls()
        hdr = getattr(self, "_header_epg", None)
        if not urls and hdr:
            urls = [u.strip() for u in hdr.split(",") if u.strip()]
        return urls
