"""Lokale webserver: serveert de tv-interface en een JSON-API."""
import hashlib
import hmac
import json
import urllib.error
import urllib.request
import re
import html
import logging
import mimetypes
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import vpn, catalog, config, devices, epg, net, portal, schedule
from .net import FetchError
from .player import Player

log = logging.getLogger("server")
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")
WEB = Path(__file__).resolve().parent / "web"
player = Player()
devices.player = player


def connect_status():
    """Status van Raspberry Pi Connect (geschreven door iptv-connect.sh)."""
    try:
        return json.loads(Path(config.CONNECT_STATUS_PATH).read_text())
    except (OSError, ValueError):
        return {"state": "off"}


def local_ip():
    """IP-adres van de Pi in het thuisnetwerk (zonder echt verkeer te sturen)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def remote_info():
    if not config.REMOTE_ENABLED:
        return None
    ip = local_ip()
    return {"port": config.REMOTE_PORT, "ip": ip,
            "url": f"http://{ip}:{config.REMOTE_PORT}" if ip else None,
            "host_url": f"http://{socket.gethostname()}.local:{config.REMOTE_PORT}"}


def update_status():
    """Wat het update-script (draait als root) het laatst heeft gedaan."""
    p = config.DATA_DIR / "update-status.json"
    try:
        st = json.loads(p.read_text())
    except (OSError, ValueError):
        st = {"state": "unknown", "message": "Nog niet gecontroleerd"}
    st["requested"] = (config.DATA_DIR / "update-now").exists()
    return st


def request_update():
    """Knop "Nu bijwerken": iptv-update.path ziet dit bestand en start de update (ook als er iets speelt)."""
    (config.DATA_DIR / "update-now").write_text(str(int(time.time())))
    return update_status()


def api_status():
    state = config.load_state()
    return {
        "device_id": state["device_id"], "device_key": state["device_key"],
        "portal_url": config.PORTAL_URL, "portal": portal.status,
        "sources": [{"id": s["id"], "name": s.get("name") or s["id"], "type": s.get("type")}
                    for s in catalog.current_source_cfgs()],
        "sync": catalog.status, "settings": state["settings"], "player": player.status(),
        "time": int(time.time()), "version": portal.VERSION, "connect": connect_status(),
        "remote": remote_info(), "update": update_status(), "vpn": vpn.status(),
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
                    names = {c["id"]: c.get("name") or c["id"] for c in catalog.current_source_cfgs()}
                    cats = catalog.categories(q.get("kind", "live"))
                    for c in cats:
                        c["source_name"] = names.get(c["source_id"], c["source_id"])
                        c["country"], c["country_name"], c["genre"] = catalog.parse_category(c["name"])
                    return self._json(cats)
                if path == "/api/items":
                    return self._json(catalog.items(
                        kind=q.get("kind"), category=q.get("category"), q=q.get("q"),
                        categories=[c for c in (q.get("categories") or "").split(",") if c] or None,
                        genre=q.get("genre") or None,
                        offset=int(q.get("offset", 0)), limit=min(int(q.get("limit", 200)), 1000)))
                if path == "/api/genres":
                    from . import meta
                    cats = [c for c in (q.get("categories") or "").split(",") if c] or None
                    meta.set_focus(cats or [])
                    return self._json(meta.genre_counts(q.get("kind", "movie"), cats))
                if path == "/api/neighbour":
                    nb = catalog.neighbour(q.get("id", ""), int(q.get("step", "1") or 1))
                    return self._json(nb or {}, 200 if nb else 404)
                if path == "/api/update":
                    return self._json(update_status())
                if path == "/api/remote/settings":
                    st = config.load_state()["settings"]
                    keys = ("subtitles_enabled", "subtitle_languages", "subtitle_size", "subtitle_color", "audio_languages")
                    return self._json({k: st.get(k) for k in keys})
                if path == "/api/epg":
                    return self._json(catalog.item_epg(q["id"], int(q.get("limit", 8))))
                if path == "/api/schedules":
                    return self._json(schedule.list_all())
                if path == "/api/schedules/log":
                    return self._json(schedule.history())
                if path == "/api/guidegrid":
                    cats = [c for c in (q.get("categories") or "").split(",") if c] or None
                    return self._json(catalog.guide_grid(
                        int(q.get("from") or time.time()), int(q.get("to") or time.time() + 6 * 3600),
                        category=q.get("category") or None, categories=cats, favorites=q.get("fav") == "1",
                        q=q.get("q") or None, cursor=int(q.get("cursor") or 0), limit=int(q.get("limit") or 30),
                        only_epg=q.get("all") != "1"))
                if path == "/api/refresh":
                    return self._json(catalog.refresh_info())
                if path == "/api/vpn":
                    return self._json(vpn.status(with_ip=q.get("ip") == "1"))
                if path == "/api/series":
                    return self._json(catalog.series_info(q["id"]))
                if path == "/api/item":
                    it = catalog.item_details(q["id"])
                    return self._json(it or {}, 200 if it else 404)
                if path == "/api/tvs":
                    return self._json(devices.list_tvs())
                if path == "/api/guide":
                    sett = config.load_state().get("settings") or {}
                    g = sett.get("extra_epg") or epg.DEFAULT_GUIDES
                    return self._json({"presets": [{"key": k, "label": v[0], "on": k in g.get("presets", [])} for k, v in epg.PRESETS.items()],
                                       "urls": g.get("urls", []), "status": epg.guide_status,
                                       "busy": catalog.status.get("running"), "message": catalog.status.get("message")})
                if path == "/api/archive":
                    return self._json(catalog.archive(q.get("id", "")))
                if path == "/api/tv/wait":
                    return self._json({"commands": devices.wait(q.get("id", ""), float(q.get("timeout", 25)), q.get("screen"))})
                if path == "/api/player":
                    st = player.status()
                    st["tracks"] = player.tracks() if st["playing"] else []
                    if st["playing"]:
                        st.update(player.live_props())
                        if st.get("kind") == "live" and st.get("item_id"):
                            st["epg"] = catalog.item_epg(st["item_id"])[:2]
                    return self._json(st)
            elif method == "POST":
                b = self._body()
                if b.get("archive") and not b.get("episode"):
                    b["episode"] = catalog.archive_episode(b["archive"])
                if path == "/api/play":
                    return self._json(player.play(b["item_id"], b.get("episode"), b.get("resume", True)))
                if path == "/api/player/command":
                    player.command(b.get("command", ""))
                    return self._json(player.status())
                if path == "/api/update":
                    return self._json(request_update())
                if path == "/api/progress":
                    # Voortgang van een andere speler (Android-tv-app): zelfde sleutel als op de Pi
                    it_id, ep = str(b.get("item_id", "")), b.get("episode")
                    key = f"{it_id}#{ep['id']}" if isinstance(ep, dict) and ep.get("id") else it_id
                    catalog.save_progress(key, float(b.get("position") or 0), float(b.get("duration") or 0))
                    return self._json({"ok": True})
                if path == "/api/pcstream":
                    # Stream-adres om op een andere speler af te spelen (VLC op de pc, Android-tv)
                    return self._json(devices.stream_info(b.get("item_id"), b.get("episode")))
                if path == "/api/tv/hello":
                    return self._json(devices.hello(b.get("id", ""), str(b.get("name") or ""), str(b.get("model") or ""), str(b.get("version") or ""), str(b.get("type") or "android"), self.client_address[0]))
                if path == "/api/tv/status":
                    return self._json(devices.report(b.get("id", ""), b.get("status")))
                if path == "/api/tvs/play":
                    return self._json(devices.play(b.get("targets"), b["item_id"], b.get("episode"), b.get("resume", True)))
                if path == "/api/tvs/control":
                    return self._json(devices.control(str(b.get("id", "")), str(b.get("action", "")), b.get("value")))
                if path == "/api/tvs/settings":
                    return self._json(devices.set_settings(str(b.get("id", "")), b.get("settings") or {}))
                if path == "/api/tvs/rename":
                    return self._json(devices.rename(str(b.get("id", "")), b.get("name")))
                if path == "/api/tvs/move":
                    return self._json(devices.move(str(b.get("from", "")), b.get("to") or []))
                if path == "/api/tvs/power":
                    return self._json(devices.power(str(b.get("id", "")), bool(b.get("on"))))
                if path == "/api/guide":
                    g = {"presets": [k for k in (b.get("presets") or []) if k in epg.PRESETS],
                         "urls": [str(u).strip() for u in (b.get("urls") or []) if str(u).strip().startswith(("http://", "https://"))][:5]}
                    state = config.load_state()
                    state.setdefault("settings", {})["extra_epg"] = g
                    state.setdefault("local_settings", {})["extra_epg"] = g
                    config.save_state(state)
                    threading.Thread(target=catalog.refresh_guides, daemon=True).start()
                    return self._json({"ok": True, "message": "Gids wordt opgehaald (kan een paar minuten duren)"})
                if path == "/api/schedules":
                    targets = b.get("targets")
                    if targets == ["self"]:   # tv-menu: de tv waarop het menu draait
                        targets = [devices.tv_for_ip(self.client_address[0])]
                    return self._json(schedule.add(b.get("item_id"), b.get("start"), b.get("stop"), b.get("title"), targets))
                if path == "/api/schedules/delete":
                    return self._json(schedule.remove(str(b.get("id", ""))))
                if path == "/api/tvs/atv_pair":
                    return self._json(devices.atv_pair(str(b.get("id", "")), str(b.get("step", "")), b.get("code")))
                if path == "/api/tvs/forget":
                    return self._json(devices.forget(str(b.get("id", ""))))
                if path == "/api/player/set":
                    player.set_prop(str(b.get("prop", "")), b.get("value"))
                    return self._json({"ok": True})
                if path == "/api/remote/settings":
                    return self._json(devices.set_settings(devices.PI, b))
                if path == "/api/player/track":
                    player.set_track(b.get("type", "sub"), b.get("id"))
                    return self._json({"ok": True})
                if path == "/api/favorite":
                    return self._json({"fav": catalog.toggle_favorite(b["item_id"])})
                if path == "/api/vpn":
                    return self._json(vpn.update(b))
                if path == "/api/refresh":
                    if b.get("sources_hours") is not None or b.get("epg_hours") is not None:
                        catalog.set_refresh_hours(b.get("sources_hours"), b.get("epg_hours"))
                    if b.get("now"):
                        catalog.sync_async(force=True)
                        if config.PORTAL_URL:
                            threading.Thread(target=portal.sync_once, daemon=True).start()
                    return self._json(catalog.refresh_info())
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


# ---------------- bediening vanaf pc/telefoon ----------------
REMOTE_GET = {"/api/categories", "/api/items", "/api/series", "/api/item", "/api/player", "/api/epg",
              "/api/remote/settings", "/api/update", "/api/genres"}
REMOTE_POST = {"/api/update", "/api/pcstream", "/api/play", "/api/player/command", "/api/player/track", "/api/favorite", "/api/player/set",
               "/api/remote/settings"}
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()
FAIL_MAX, FAIL_WINDOW = 10, 15 * 60


def remote_token():
    """Afgeleid van de sleutel: verandert de sleutel, dan moet de pc opnieuw koppelen."""
    st = config.load_state()
    return hmac.new(bytes.fromhex(st["remote_secret"]), st["device_key"].encode(), hashlib.sha256).hexdigest()


class RemoteHandler(Handler):
    """Serveert alleen de pc-bediening en een beperkte set API-routes, na koppelen."""

    def _download(self):
        """Film of aflevering downloaden: de Pi haalt het bestand bij de provider en geeft het door
        met een nette bestandsnaam. Hervatten (Range) wordt doorgegeven."""
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            ep = json.loads(qs["episode"][0]) if qs.get("episode") else None
            info = devices.stream_info((qs.get("id") or [""])[0], ep)
        except (ValueError, KeyError) as e:
            return self._text(f"Downloaden lukt niet: {e}", 400)
        if info["kind"] in ("live",):
            return self._text("Live-zenders kun je niet downloaden.", 400)
        hdrs = {"User-Agent": info.get("user_agent") or net.DEFAULT_UA}
        hdrs.update({k: v for k, v in (info.get("headers") or {}).items() if k.lower() != "user-agent"})
        if self.headers.get("Range"):
            hdrs["Range"] = self.headers["Range"]
        try:
            resp = urllib.request.urlopen(urllib.request.Request(info["url"], headers=hdrs), timeout=30)
        except urllib.error.HTTPError as e:
            return self._text(f"De provider weigert het bestand (fout {e.code}). Misschien zijn alle verbindingen van je abonnement in gebruik.", 502)
        except OSError as e:
            return self._text(f"De provider is niet bereikbaar: {e}", 502)
        ext = urllib.parse.urlsplit(info["url"]).path.rsplit(".", 1)[-1].lower()
        ext = ext if ext.isalnum() and len(ext) <= 4 else "mp4"
        name = re.sub(r'[\\/:*?"<>|]+', " ", info.get("title") or "film").strip()[:150] or "film"
        fname = f"{name}.{ext}"
        ascii_name = fname.encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
        with resp:
            self.send_response(resp.status)
            for h in ("Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified"):
                if resp.headers.get(h):
                    self.send_header(h, resp.headers[h])
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition",
                             f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{urllib.parse.quote(fname)}')
            self.end_headers()
            try:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                pass    # download afgebroken

    def _text(self, msg, code=200):
        body = f"<!doctype html><meta charset=utf-8><body style='font:16px sans-serif;background:#0f1115;color:#e8eaf0;padding:40px'>{html.escape(msg)}<p><a style='color:#e8a33d' href='/'>Terug</a></p>".encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        c = self.headers.get("Cookie") or ""
        for part in c.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "iptv_remote" and hmac.compare_digest(v.encode(), remote_token().encode()):
                return True
        return False

    def _security_headers(self):
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def end_headers(self):
        self._security_headers()
        super().end_headers()

    def _login(self):
        ip = self.client_address[0]
        now = time.time()
        with _fails_lock:
            recent = [t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]
            _fails[ip] = recent
            if len(recent) >= FAIL_MAX:
                return self._json({"error": "Te veel pogingen. Probeer het over 15 minuten opnieuw."}, 429)
        key = str(self._body().get("key", "")).strip()
        st = config.load_state()
        if not hmac.compare_digest(key.encode(), st["device_key"].encode()):
            with _fails_lock:
                _fails.setdefault(ip, []).append(now)
            return self._json({"error": "Onjuiste sleutel. Kijk op de tv onder Instellingen."}, 403)
        body = json.dumps({"ok": True, "device_id": st["device_id"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", f"iptv_remote={remote_token()}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method):
        path = urllib.parse.urlsplit(self.path).path
        if method == "GET":
            if path in ("/", "/index.html", "/remote"):
                return self._static("remote.html")
            if path in ("/manifest.webmanifest", "/static/remote.js", "/static/remote-gids.js", "/static/remote.css", "/static/icon.svg",
                        "/static/app.js", "/static/style.css"):
                return self._static(path.rsplit("/", 1)[1])
            if path == "/tv":
                # Tv-interface voor de Android-tv-app (na koppelen met de sleutel)
                if not self._authed():
                    self.send_response(302)
                    self.send_header("Location", "/?next=tv")
                    self.end_headers()
                    return
                return self._static("index.html")
            if path == "/download":
                if not self._authed():
                    return self._json({"error": "Niet gekoppeld"}, 401)
                return self._download()
            if path in ("/apk", "/exe", "/windows"):
                name = "IPTVPi.apk" if path == "/apk" else "IPTVPi-Setup.exe"
                self.send_response(302)
                self.send_header("Location", f"https://github.com/brillie007/iptvpi/releases/latest/download/{name}")
                self.end_headers()
                return
            if path == "/api/remote/whoami":
                st = config.load_state()
                return self._json({"paired": self._authed(), "name": socket.gethostname(),
                                   "version": portal.VERSION,
                                   "device_id": st["device_id"] if self._authed() else None})
        # Alles wat iets wijzigt moet deze kopregel hebben: een andere website kan die niet meesturen.
        if method == "POST" and self.headers.get("X-IPTV-Remote") != "1":
            return self._json({"error": "Verboden"}, 403)
        if method == "POST" and path == "/api/remote/login":
            return self._login()
        if (method == "GET" and path in REMOTE_GET) or (method == "POST" and path in REMOTE_POST) \
                or path.startswith("/api/"):
            # gekoppelde apparaten (pc-app, Android-tv-app) mogen de hele API gebruiken
            if not self._authed():
                return self._json({"error": "Niet gekoppeld"}, 401)
            return super()._route(method)
        self.send_error(404)


def serve_remote():
    try:
        srv = ThreadingHTTPServer((config.REMOTE_HOST, config.REMOTE_PORT), RemoteHandler)
    except OSError as e:
        log.warning("Pc-bediening niet gestart: %s", e)
        return
    srv.daemon_threads = True
    log.info("Pc-bediening op poort %d", config.REMOTE_PORT)
    srv.serve_forever()


def serve():
    schedule.start()
    vpn.watch(lambda: player.status().get("playing") and player.stop())
    if config.REMOTE_ENABLED:
        threading.Thread(target=serve_remote, daemon=True, name="remote").start()
    srv = ThreadingHTTPServer((config.LISTEN_HOST, config.LISTEN_PORT), Handler)
    srv.daemon_threads = True
    log.info("Interface op http://%s:%d", config.LISTEN_HOST, config.LISTEN_PORT)
    srv.serve_forever()
