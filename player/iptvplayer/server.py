"""Lokale webserver: serveert de tv-interface en een JSON-API."""
import json
import logging
import mimetypes
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import catalog, config, portal
from .net import FetchError
from .player import Player

log = logging.getLogger("server")
WEB = Path(__file__).resolve().parent / "web"
player = Player()


def connect_status():
    """Status van Raspberry Pi Connect (geschreven door iptv-connect.sh)."""
    try:
        return json.loads(Path(config.CONNECT_STATUS_PATH).read_text())
    except (OSError, ValueError):
        return {"state": "off"}


def api_status():
    state = config.load_state()
    return {
        "device_id": state["device_id"], "device_key": state["device_key"],
        "portal_url": config.PORTAL_URL, "portal": portal.status,
        "sources": [{"id": s["id"], "name": s.get("name") or s["id"], "type": s.get("type")}
                    for s in catalog.current_source_cfgs()],
        "sync": catalog.status, "settings": state["settings"], "player": player.status(),
        "time": int(time.time()), "version": portal.VERSION, "connect": connect_status(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "IPTVPi"

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    # ---------- helpers ----------
    def _json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n))
        except ValueError:
            return {}

    def _static(self, path):
        f = (WEB / path.lstrip("/")).resolve()
        if not str(f).startswith(str(WEB)) or not f.is_file():
            self.send_error(404)
            return
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self, method):
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        path = u.path
        try:
            if method == "GET":
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                if path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                if path == "/api/status":
                    return self._json(api_status())
                if path == "/api/categories":
                    return self._json(catalog.categories(q.get("kind", "live")))
                if path == "/api/items":
                    return self._json(catalog.items(
                        kind=q.get("kind"), category=q.get("category"), q=q.get("q"),
                        offset=int(q.get("offset", 0)), limit=min(int(q.get("limit", 200)), 1000)))
                if path == "/api/epg":
                    return self._json(catalog.item_epg(q["id"]))
                if path == "/api/series":
                    return self._json(catalog.series_info(q["id"]))
                if path == "/api/item":
                    it = catalog.get_item(q["id"])
                    if it:
                        it["resume"] = catalog.get_progress(it["id"])
                    return self._json(it or {}, 200 if it else 404)
                if path == "/api/player":
                    st = player.status()
                    st["tracks"] = player.tracks() if st["playing"] else []
                    return self._json(st)
            elif method == "POST":
                b = self._body()
                if path == "/api/play":
                    return self._json(player.play(b["item_id"], b.get("episode"), b.get("resume", True)))
                if path == "/api/player/command":
                    player.command(b.get("command", ""))
                    return self._json(player.status())
                if path == "/api/player/track":
                    player.set_track(b.get("type", "sub"), b.get("id"))
                    return self._json({"ok": True})
                if path == "/api/favorite":
                    return self._json({"fav": catalog.toggle_favorite(b["item_id"])})
                if path == "/api/sync":
                    catalog.sync_async(force=bool(b.get("force", True)))
                    if config.PORTAL_URL:
                        threading.Thread(target=portal.sync_once, daemon=True).start()
                    return self._json({"ok": True})
                if path == "/api/settings":
                    state = config.load_state()
                    for k in config.DEFAULT_SETTINGS:
                        if k in b:
                            state["settings"][k] = b[k]
                    config.save_state(state)
                    return self._json(state["settings"])
            self.send_error(404)
        except (FetchError, ValueError, KeyError) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            log.exception("Fout bij %s %s", method, path)
            self._json({"error": f"Interne fout: {e}"}, 500)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")


def serve():
    srv = ThreadingHTTPServer((config.LISTEN_HOST, config.LISTEN_PORT), Handler)
    srv.daemon_threads = True
    log.info("Interface op http://%s:%d", config.LISTEN_HOST, config.LISTEN_PORT)
    srv.serve_forever()
