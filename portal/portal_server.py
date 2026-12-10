#!/usr/bin/env python3
"""Webportaal voor de IPTV-player (DONtv-stijl), alleen standaard-Python.

- Apparaten melden zich zelf aan via POST /api/device/sync (Device ID + sleutel)
- De gebruiker logt in met Device ID + sleutel die op de tv staan
- Per apparaat max. N playlists (M3U, Xtream of MAG/Stalker) en ondertitelinstellingen

Start:  python3 portal_server.py   (poort 8090, zie omgevingsvariabelen hieronder)
Zet in productie een HTTPS-proxy (bijv. Caddy) ervoor.
"""
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(os.environ.get("PORTAL_DATA_DIR", Path(__file__).resolve().parent / "data"))
PORT = int(os.environ.get("PORTAL_PORT", "8090"))
HOST = os.environ.get("PORTAL_HOST", "0.0.0.0")
MAX_PLAYLISTS = int(os.environ.get("PORTAL_MAX_PLAYLISTS", "4"))
SECURE_COOKIE = os.environ.get("PORTAL_SECURE_COOKIE", "0") == "1"
STATIC = Path(__file__).resolve().parent / "static"
DATA.mkdir(parents=True, exist_ok=True)

_secret_file = DATA / "secret.key"
if not _secret_file.exists():
    _secret_file.write_bytes(secrets.token_bytes(32))
    os.chmod(_secret_file, 0o600)
SECRET = os.environ.get("PORTAL_SECRET", "").encode() or _secret_file.read_bytes()

DEFAULT_SETTINGS = {"subtitles_enabled": True, "subtitle_languages": ["nl", "en"], "subtitle_size": 46,
                    "audio_languages": ["nl", "en"]}
TYPES = {"m3u", "xtream", "stalker"}

_db_lock = threading.Lock()
_db = sqlite3.connect(DATA / "portal.sqlite", check_same_thread=False)
_db.row_factory = sqlite3.Row
_db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS devices (
  device_id TEXT PRIMARY KEY, device_key TEXT NOT NULL, mac TEXT, model TEXT, app_version TEXT,
  created INTEGER, last_seen INTEGER, last_ip TEXT, status TEXT, version INTEGER DEFAULT 1,
  settings TEXT, refresh INTEGER DEFAULT 0, label TEXT
);
CREATE TABLE IF NOT EXISTS playlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT NOT NULL, position INTEGER DEFAULT 0,
  type TEXT NOT NULL, name TEXT, url TEXT NOT NULL, username TEXT, password TEXT, mac TEXT,
  epg_url TEXT, enabled INTEGER DEFAULT 1, created INTEGER
);
""")


def q(sql, params=()):
    with _db_lock:
        cur = _db.execute(sql, params)
        _db.commit()
        return [dict(r) for r in cur.fetchall()]


def norm_id(s: str) -> str:
    h = re.sub(r"[^0-9A-Fa-f]", "", s or "").upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2)) if len(h) == 12 else (s or "").strip().upper()


# ---------- sessies ----------

def make_session(device_id):
    exp = int(time.time()) + 30 * 86400
    payload = f"{device_id}|{exp}"
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode()


def read_session(token):
    try:
        device_id, exp, sig = base64.urlsafe_b64decode(token.encode()).decode().rsplit("|", 2)
    except (ValueError, UnicodeDecodeError):
        return None
    good = hmac.new(SECRET, f"{device_id}|{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, sig) or int(exp) < time.time():
        return None
    return device_id


_fails = {}  # ip -> [timestamps]


def too_many_fails(ip):
    now = time.time()
    lst = [t for t in _fails.get(ip, []) if now - t < 900]
    _fails[ip] = lst
    return len(lst) >= 10


# ---------- logica ----------

def device_config(dev):
    pls = q("SELECT * FROM playlists WHERE device_id=? AND enabled=1 ORDER BY position, id", (dev["device_id"],))
    sources = []
    for p in pls:
        s = {"id": f"p{p['id']}", "type": p["type"], "name": p["name"] or p["type"].upper(), "url": p["url"]}
        for k in ("username", "password", "mac", "epg_url"):
            if p.get(k):
                s[k] = p[k]
        sources.append(s)
    settings = dict(DEFAULT_SETTINGS)
    settings.update(json.loads(dev["settings"] or "{}"))
    return {"version": dev["version"], "sources": sources, "settings": settings,
            "refresh_requested": bool(dev["refresh"])}


def bump(device_id):
    q("UPDATE devices SET version=version+1 WHERE device_id=?", (device_id,))


def clean_playlist(b, dev):
    t = (b.get("type") or "").lower()
    if t not in TYPES:
        raise ValueError("Kies M3U, Xtream of MAG-portaal")
    url = (b.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise ValueError("De URL moet beginnen met http:// of https://")
    out = {"type": t, "name": (b.get("name") or "").strip()[:60] or None, "url": url[:2000],
           "username": None, "password": None, "mac": None, "epg_url": (b.get("epg_url") or "").strip() or None}
    if t == "xtream":
        out["username"] = (b.get("username") or "").strip()
        out["password"] = (b.get("password") or "").strip()
        if not out["username"] or not out["password"]:
            raise ValueError("Xtream heeft een gebruikersnaam en wachtwoord nodig")
    if t == "stalker":
        mac = norm_id(b.get("mac") or dev["mac"] or "")
        if not re.match(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$", mac):
            raise ValueError("Ongeldig MAC-adres (formaat 00:1A:79:XX:XX:XX)")
        out["mac"] = mac
    return out


class H(BaseHTTPRequestHandler):
    server_version = "IPTVPortal"

    def log_message(self, fmt, *a):
        pass

    def ip(self):
        return self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()

    def send_json(self, data, code=200, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if cookie is not None:
            attrs = "Path=/; HttpOnly; SameSite=Lax; Max-Age=" + ("2592000" if cookie else "0")
            if SECURE_COOKIE:
                attrs += "; Secure"
            self.send_header("Set-Cookie", f"sess={cookie}; {attrs}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100_000:
            raise ValueError("Te groot")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def session_device(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sess":
                did = read_session(v)
                if did:
                    rows = q("SELECT * FROM devices WHERE device_id=?", (did,))
                    return rows[0] if rows else None
        return None

    def static(self, name):
        f = (STATIC / name).resolve()
        if not str(f).startswith(str(STATIC)) or not f.is_file():
            self.send_error(404)
            return
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(f.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/index.html"):
            return self.static("index.html")
        if path.startswith("/static/"):
            return self.static(path[8:])
        if path == "/api/me":
            dev = self.session_device()
            if not dev:
                return self.send_json({"error": "Niet ingelogd"}, 401)
            pls = q("SELECT id,type,name,url,username,mac,epg_url,enabled,position FROM playlists "
                    "WHERE device_id=? ORDER BY position, id", (dev["device_id"],))
            settings = dict(DEFAULT_SETTINGS)
            settings.update(json.loads(dev["settings"] or "{}"))
            return self.send_json({
                "device_id": dev["device_id"], "mac": dev["mac"], "model": dev["model"],
                "app_version": dev["app_version"], "last_seen": dev["last_seen"],
                "online": (time.time() - (dev["last_seen"] or 0)) < 180,
                "status": json.loads(dev["status"] or "{}"), "playlists": pls, "settings": settings,
                "max_playlists": MAX_PLAYLISTS, "label": dev["label"]})
        self.send_error(404)

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        try:
            b = self.body()
            if path == "/api/device/sync":
                return self.device_sync(b)
            if path == "/api/login":
                return self.login(b)
            if path == "/api/logout":
                return self.send_json({"ok": True}, cookie="")
            dev = self.session_device()
            if not dev:
                return self.send_json({"error": "Niet ingelogd"}, 401)
            did = dev["device_id"]
            if path == "/api/playlists":
                n = q("SELECT COUNT(*) AS n FROM playlists WHERE device_id=?", (did,))[0]["n"]
                if n >= MAX_PLAYLISTS:
                    raise ValueError(f"Maximaal {MAX_PLAYLISTS} playlists per apparaat")
                p = clean_playlist(b, dev)
                q("INSERT INTO playlists(device_id,position,type,name,url,username,password,mac,epg_url,created) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)", (did, n, p["type"], p["name"], p["url"], p["username"],
                                                  p["password"], p["mac"], p["epg_url"], int(time.time())))
                bump(did)
                return self.send_json({"ok": True})
            if path == "/api/playlists/update":
                old = q("SELECT * FROM playlists WHERE id=? AND device_id=?", (int(b.get("id", 0)), did))
                if not old:
                    raise ValueError("Playlist niet gevonden")
                if b.get("type") == "xtream" and not b.get("password"):
                    b["password"] = old[0]["password"]  # leeg wachtwoord = ongewijzigd
                p = clean_playlist(b, dev)
                q("UPDATE playlists SET type=?,name=?,url=?,username=?,password=?,mac=?,epg_url=?,enabled=? "
                  "WHERE id=? AND device_id=?", (p["type"], p["name"], p["url"], p["username"], p["password"],
                                                 p["mac"], p["epg_url"], 1 if b.get("enabled", True) else 0,
                                                 old[0]["id"], did))
                bump(did)
                return self.send_json({"ok": True})
            if path == "/api/playlists/delete":
                q("DELETE FROM playlists WHERE id=? AND device_id=?", (int(b.get("id", 0)), did))
                bump(did)
                return self.send_json({"ok": True})
            if path == "/api/settings":
                cur = json.loads(dev["settings"] or "{}")
                if "subtitles_enabled" in b:
                    cur["subtitles_enabled"] = bool(b["subtitles_enabled"])
                for k in ("subtitle_languages", "audio_languages"):
                    if k in b and isinstance(b[k], list):
                        cur[k] = [str(x).lower()[:3] for x in b[k] if str(x).strip()][:4]
                if "subtitle_size" in b:
                    cur["subtitle_size"] = max(24, min(90, int(b["subtitle_size"])))
                if "label" in b:
                    q("UPDATE devices SET label=? WHERE device_id=?", (str(b["label"])[:40], did))
                q("UPDATE devices SET settings=? WHERE device_id=?", (json.dumps(cur), did))
                bump(did)
                return self.send_json({"ok": True})
            if path == "/api/refresh":
                q("UPDATE devices SET refresh=1 WHERE device_id=?", (did,))
                return self.send_json({"ok": True})
            self.send_error(404)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)

    def device_sync(self, b):
        did, key = norm_id(b.get("device_id")), str(b.get("device_key") or "")
        if not did or not re.match(r"^\d{6}$", key):
            return self.send_json({"error": "Ongeldig apparaat"}, 400)
        rows = q("SELECT * FROM devices WHERE device_id=?", (did,))
        now = int(time.time())
        if not rows:
            q("INSERT INTO devices(device_id,device_key,mac,model,app_version,created,last_seen,last_ip,status,settings) "
              "VALUES(?,?,?,?,?,?,?,?,?,?)", (did, key, norm_id(b.get("mac")), str(b.get("model"))[:40],
                                              str(b.get("app_version"))[:20], now, now, self.ip(),
                                              json.dumps(b.get("status") or {}), "{}"))
            rows = q("SELECT * FROM devices WHERE device_id=?", (did,))
        dev = rows[0]
        if dev["device_key"] == "":  # na --reset-device: nieuwe sleutel van de Pi overnemen
            q("UPDATE devices SET device_key=? WHERE device_id=?", (key, did))
            dev = dict(dev, device_key=key)
        if not hmac.compare_digest(dev["device_key"], key):
            return self.send_json({"error": "Sleutel klopt niet voor dit apparaat"}, 403)
        q("UPDATE devices SET last_seen=?, last_ip=?, status=?, app_version=?, refresh=0 WHERE device_id=?",
          (now, self.ip(), json.dumps(b.get("status") or {})[:5000], str(b.get("app_version"))[:20], did))
        return self.send_json(device_config(dev))

    def login(self, b):
        ip = self.ip()
        if too_many_fails(ip):
            return self.send_json({"error": "Te veel pogingen. Probeer het over 15 minuten opnieuw."}, 429)
        did, key = norm_id(b.get("device_id")), str(b.get("device_key") or "").strip()
        rows = q("SELECT * FROM devices WHERE device_id=?", (did,))
        if not rows or not hmac.compare_digest(rows[0]["device_key"], key):
            _fails.setdefault(ip, []).append(time.time())
            msg = ("Onbekend Device ID. Zet de Pi aan met internet, dan meldt hij zich vanzelf aan."
                   if not rows else "Sleutel klopt niet")
            return self.send_json({"error": msg}, 403)
        return self.send_json({"ok": True}, cookie=make_session(did))


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--reset-device":
        # Gebruik als een Pi opnieuw is geïnstalleerd en een nieuwe sleutel heeft
        q("UPDATE devices SET device_key='' WHERE device_id=?", (norm_id(sys.argv[2]),))
        print("Apparaat gereset; de volgende aanmelding van de Pi zet de nieuwe sleutel.")
        sys.exit(0)
    print(f"Portaal op http://{HOST}:{PORT}  (data: {DATA})")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
