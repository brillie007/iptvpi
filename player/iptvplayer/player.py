"""mpv aansturen: afspelen, zappen, ondertitels, verder kijken.

mpv draait als apart venster boven de interface (cage toont altijd het nieuwste
venster). De afstandsbediening praat dan direct met mpv; via input.conf sturen
toetsen zoals kanaal +/- een 'script-message' die we hier via IPC opvangen.
"""
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time

from . import vpn, catalog, config

log = logging.getLogger("player")

LANG_ALIASES = {
    "nl": ["nl", "nld", "dut", "dutch", "nederlands"],
    "en": ["en", "eng", "english"],
    "de": ["de", "deu", "ger", "german"],
    "fr": ["fr", "fra", "fre", "french"],
    "es": ["es", "spa", "spanish"],
    "tr": ["tr", "tur", "turkish"],
    "ar": ["ar", "ara", "arabic"],
    "pl": ["pl", "pol", "polish"],
}


def hdmi_audio_device(drm="/sys/class/drm"):
    """ALSA-apparaat van de HDMI-poort waar de tv echt aan hangt (Pi 5: vc4hdmi0/1).

    Leest /sys/class/drm/*-HDMI-A-1|2/status; HDMI-A-1 = poort 0 (naast de voeding).
    Geeft None als niets gevonden wordt: dan geldt mpv.conf.
    """
    try:
        names = sorted(os.listdir(drm))
    except OSError:
        return None
    for n in names:
        for port in (1, 2):
            if n.endswith(f"-HDMI-A-{port}"):
                try:
                    with open(os.path.join(drm, n, "status")) as f:
                        if f.read().strip() == "connected":
                            return f"alsa/hdmi:CARD=vc4hdmi{port - 1},DEV=0"
                except OSError:
                    pass
    return None


def _pick_mode(modes, fps):
    """Kies de 1080p-stand (of de huidige resolutie) waarvan de verversing het best bij de video past.

    modes: [(breedte, hoogte, hz)]. 25/50 fps -> 50 Hz, 23.976/24 -> 24 (of 50/60 als 24 ontbreekt),
    29.97/30/59.94/60 -> 60. Geeft (b, h, hz) of None.
    """
    if not fps or fps <= 0 or not modes:
        return None
    pref = [m for m in modes if (m[0], m[1]) == (1920, 1080)] or modes
    ok = []
    for m in pref:
        ratio = m[2] / fps
        mult = round(ratio)
        if 1 <= mult <= 3 and abs(ratio - mult) / mult < 0.002:  # elk beeld even lang in beeld
            ok.append(m)
    if not ok:
        return None
    high = [m for m in ok if m[2] >= 47]  # 50/60 Hz liever dan 25/30 Hz (menu's blijven soepel)
    if high:
        return min(high, key=lambda m: (abs(m[2] / fps - round(m[2] / fps)), m[2]))
    return min(ok, key=lambda m: (abs(m[2] / fps - round(m[2] / fps)), -m[2]))


def _wlr_outputs():
    """Leest 'wlr-randr' uit: {uitgang: {"modes": [(b, h, hz)], "current": (b, h, hz)}}."""
    try:
        out = subprocess.run(["wlr-randr"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    res, cur = {}, None
    for line in out.splitlines():
        if line and not line[0].isspace():
            cur = line.split()[0]
            res[cur] = {"modes": [], "current": None, "enabled": True}
            continue
        t = line.strip()
        if cur and t.startswith("Enabled:"):
            res[cur]["enabled"] = t.endswith("yes")
        if cur and " px, " in t and "Hz" in t:
            try:
                wh, rest = t.split(" px, ", 1)
                w, h = (int(x) for x in wh.split("x"))
                hz = float(rest.split(" Hz")[0])
            except ValueError:
                continue
            res[cur]["modes"].append((w, h, hz))
            if "current" in rest:
                res[cur]["current"] = (w, h, hz)
    return {k: v for k, v in res.items() if v["enabled"] and v["modes"]}


def match_refresh(fps):
    """Zet het scherm op een verversing die bij de video past (tegen schokkerig beeld)."""
    if os.environ.get("IPTV_REFRESH_SWITCH", "1").lower() in ("0", "uit", "off", "no"):
        return
    for name, o in _wlr_outputs().items():
        m = _pick_mode(o["modes"], fps)
        cur = o["current"]
        if not m or (cur and cur[:2] == m[:2] and abs(cur[2] - m[2]) < 0.01):
            continue
        log.info("Scherm %s naar %dx%d@%.3f Hz voor %.3f fps", name, m[0], m[1], m[2], fps)
        try:
            subprocess.run(["wlr-randr", "--output", name, "--mode", f"{m[0]}x{m[1]}@{m[2]:.6f}Hz"],
                           capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _cache_args():
    """Grote buffer in het werkgeheugen, zodat je live-tv kunt pauzeren en terugspoelen.
    Ongeveer een derde van het geheugen (bij 4 GB: ~1,3 GB = zo'n 15-20 min HD)."""
    try:
        with open("/proc/meminfo") as f:
            total_kb = int(next(l for l in f if l.startswith("MemTotal")).split()[1])
    except (OSError, StopIteration, ValueError):
        return []
    mib = max(150, min(3000, total_kb // 1024 // 3))
    return [f"--demuxer-max-bytes={mib}MiB", f"--demuxer-max-back-bytes={mib // 2}MiB",
            "--cache-secs=3600"]


def _langs(codes):
    out = []
    for c in codes or []:
        out += LANG_ALIASES.get(c.lower(), [c.lower()])
    return ",".join(dict.fromkeys(out))


class Player:
    def __init__(self):
        self.sock_path = str(config.DATA_DIR / "mpv.sock")
        self.proc = None
        self.item = None
        self.episode = None
        self.title = ""
        self.position = 0.0
        self.duration = 0.0
        self.error = None
        self.dry_run = shutil.which(config.MPV_BIN) is None
        self._lock = threading.RLock()
        self._sock = None
        self._req = 0
        self._digits = ""
        self._digit_timer = None
        if self.dry_run:
            log.warning("mpv niet gevonden: testmodus zonder beeld")

    # ---------- publiek ----------

    def status(self):
        running = self.dry_run and self.item is not None or (self.proc is not None and self.proc.poll() is None)
        return {"playing": bool(running), "item_id": self.item["id"] if self.item else None,
                "kind": self.item["kind"] if self.item else None,
                "episode": self.episode if self.item else None,
                "title": self.title, "position": self.position, "duration": self.duration,
                "error": self.error, "dry_run": self.dry_run,
                "logo": self.item.get("logo") if self.item else None,
                "last": None if running else self.last_played()}

    def live_props(self):
        """Pauze, volume en ondertitel-instellingen van wat er nu speelt (voor 'Nu bezig')."""
        if self.dry_run:
            return {"paused": getattr(self, "_dry_pause", False), "volume": 100, "sub_delay": 0, "sub_scale": 1,
                    "cache_seconds": 0}
        props = {"paused": "pause", "volume": "volume", "sub_delay": "sub-delay", "sub_scale": "sub-scale",
                 "cache_seconds": "demuxer-cache-duration"}
        return {k: self._get(v) for k, v in props.items()}

    SETTABLE = {"volume": (0, 150), "sub-delay": (-30, 30), "sub-scale": (0.3, 3.0), "time-pos": (0, 10**7)}

    def set_prop(self, prop: str, value):
        if prop == "pause":
            if self.dry_run:
                self._dry_pause = bool(value)
            self._cmd(["set_property", "pause", bool(value)])
            self._cmd(["show-text", "⏸ Gepauzeerd" if value else "▶ Verder", "1500"])
            return
        if prop not in self.SETTABLE:
            raise ValueError("Onbekende instelling")
        lo, hi = self.SETTABLE[prop]
        v = max(lo, min(hi, float(value)))
        self._cmd(["set_property", prop, v])
        labels = {"volume": f"Volume {v:.0f}%", "sub-delay": f"Ondertitel-vertraging {v:+.1f} s",
                  "sub-scale": f"Ondertitelgrootte {v:.1f}x"}
        if prop in labels:
            self._cmd(["show-text", labels[prop], "1500"])

    def last_played(self):
        return config.load_state().get("last_played")

    def _remember(self, item, episode, title):
        try:
            st = config.load_state()
            st["last_played"] = {"item_id": item["id"], "episode": episode, "title": title,
                                 "kind": item["kind"], "logo": item.get("logo")}
            config.save_state(st)
        except Exception:  # noqa: BLE001
            pass

    def play(self, item_id: str, episode: dict | None = None, resume=True):
        item = catalog.get_item(item_id)
        if not item:
            raise ValueError("Onbekend item")
        vpn.guard()
        src = catalog.get_source(item["source_id"])
        stream = src.resolve(item, episode)
        if episode and episode.get("archive"):
            # terugkijken: zender-opname gedraagt zich als een film (spoelen, verder kijken)
            item = dict(item, kind="archive")
        title = item["name"] + (f" - {episode.get('name')}" if episode else "")
        progress_key = self._progress_key(item, episode)
        start = catalog.get_progress(progress_key) if resume and item["kind"] != "live" else 0
        with self._lock:
            self.error = None
            if self._alive() and item["kind"] == "live" and self.item and self.item["kind"] == "live":
                self._load_in_running(item, episode, stream, title)
            else:
                self.stop()
                self._spawn(item, episode, stream, title, start)
        return self.status()

    def stop(self):
        with self._lock:
            self._save_progress()
            if self.proc and self.proc.poll() is None:
                try:
                    self._cmd(["quit"])
                    self.proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    self.proc.kill()
            self.proc = None
            self.item = None
            self._close_sock()
            if not self.dry_run:
                self._kill_strays()
                # na een film (bijv. 24 Hz) het menu weer op 50 Hz
                threading.Thread(target=match_refresh, args=(50,), daemon=True).start()
                self._fps = 0

    def command(self, name: str):
        """Bediening vanuit de UI of het portaal (bijv. ondertitel wisselen)."""
        mapping = {
            "sub_next": ["cycle", "sub"],
            "audio_next": ["cycle", "audio"],
            "pause": ["cycle", "pause"],
            "seek_fwd": ["seek", "30"],
            "seek_back": ["seek", "-10"],
            "vol_up": ["add", "volume", "5"],
            "vol_down": ["add", "volume", "-5"],
            "mute": ["cycle", "mute"],
        }
        if name in ("zap_next", "zap_prev"):
            self._zap(1 if name == "zap_next" else -1)
        elif name == "stop":
            self.stop()
        elif name in mapping:
            self._cmd(mapping[name])

    def tracks(self):
        """Beschikbare ondertitel- en audiosporen van wat er nu speelt."""
        tl = self._get("track-list") or []
        return [{"id": t.get("id"), "type": t.get("type"), "lang": t.get("lang"), "title": t.get("title"),
                 "selected": t.get("selected"), "external": t.get("external")}
                for t in tl if t.get("type") in ("sub", "audio")]

    def set_track(self, typ: str, track_id):
        prop = "sid" if typ == "sub" else "aid"
        self._cmd(["set_property", prop, track_id if track_id is not None else "no"])

    # ---------- intern ----------

    def _progress_key(self, item, episode):
        return f"{item['id']}#{episode['id']}" if episode else item["id"]

    def _args(self, stream, title, start):
        s = config.load_state()["settings"]
        a = [config.MPV_BIN, f"--config-dir={config.MPV_CONFIG_DIR}", f"--input-ipc-server={self.sock_path}",
             "--fullscreen", "--force-window=immediate", "--idle=no", "--keep-open=no",
             f"--force-media-title={title}",
             f"--slang={_langs(s.get('subtitle_languages'))}",
             f"--alang={_langs(s.get('audio_languages'))}",
             f"--sid={'auto' if s.get('subtitles_enabled', True) else 'no'}",
             f"--sub-font-size={int(s.get('subtitle_size', 46))}",
             f"--sub-color={'#FFFFEE00' if s.get('subtitle_color') == 'geel' else '#FFFFFFFF'}"]
        a += _cache_args()
        dev = hdmi_audio_device()
        if dev:
            a.append(f"--audio-device={dev}")
        if stream.get("user_agent"):
            a.append(f"--user-agent={stream['user_agent']}")
        hdrs = [f"{k}: {v}" for k, v in (stream.get("headers") or {}).items()]
        if hdrs:
            a.append("--http-header-fields=" + ",".join(h.replace(",", r"\,") for h in hdrs))
        for sub in stream.get("subtitles") or []:
            a.append(f"--sub-file={sub}")
        if start and start > 30:
            a.append(f"--start={int(start) - 5}")
        a.append(stream["url"])
        return a

    def _kill_strays(self):
        """Ruim elk mpv-proces van deze player op (ook 'wezen' waar we het spoor van kwijt zijn),
        zodat er nooit twee films tegelijk spelen."""
        mark = f"--input-ipc-server={self.sock_path}".encode()
        me = self.proc.pid if self.proc and self.proc.poll() is None else None
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or int(pid) == me:
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if mark not in f.read().split(b"\0"):
                        continue
                os.kill(int(pid), 15)
                log.info("Achtergebleven mpv (pid %s) gestopt", pid)
            except (OSError, ValueError):
                continue

    def _spawn(self, item, episode, stream, title, start):
        self._kill_strays()
        self.item, self.episode, self.title = item, episode, title
        self._remember(item, episode, title)
        self.position = self.duration = 0.0
        if self.dry_run:
            log.info("[testmodus] zou afspelen: %s", title)
            self.last_args = self._args(stream, title, start)
            return
        try:
            os.unlink(self.sock_path)
        except FileNotFoundError:
            pass
        args = self._args(stream, title, start)
        log.info("Afspelen: %s", title)
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE)
        threading.Thread(target=self._ipc_loop, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._stderr_loop, args=(self.proc,), daemon=True).start()

    def _load_in_running(self, item, episode, stream, title):
        """Snel zappen: nieuwe stream in hetzelfde mpv-venster laden."""
        self.item, self.episode, self.title = item, episode, title
        self._remember(item, episode, title)
        if self.dry_run:
            self.last_args = self._args(stream, title, 0)
            return
        self._cmd(["set_property", "user-agent", stream.get("user_agent") or ""])
        self._cmd(["set_property", "http-header-fields",
                   [f"{k}: {v}" for k, v in (stream.get("headers") or {}).items()]])
        self._cmd(["set_property", "force-media-title", title])
        self._cmd(["loadfile", stream["url"], "replace"])
        for sub in stream.get("subtitles") or []:
            self._cmd(["sub-add", sub, "auto"])
        num = item.get("number")
        self._cmd(["show-text", f"{num}  {title}" if num else title, "2500"])

    def _zap(self, step):
        with self._lock:
            if not self.item or self.item["kind"] != "live":
                # Bij films: kanaal +/- = 1 minuut vooruit/achteruit
                self._cmd(["seek", str(60 * step)])
                return
            nxt = catalog.neighbour(self.item["id"], step)
        if nxt:
            try:
                self.play(nxt["id"])
            except Exception as e:  # noqa: BLE001
                self._cmd(["show-text", f"Zender niet beschikbaar: {e}", "3000"])

    def _digit(self, d):
        """Zendernummer intoetsen met de cijfertoetsen."""
        self._digits = (self._digits + d)[-4:]
        self._cmd(["show-text", f"Zender {self._digits}_", "1500"])
        if self._digit_timer:
            self._digit_timer.cancel()
        self._digit_timer = threading.Timer(1.6, self._digit_go)
        self._digit_timer.start()

    def _digit_go(self):
        num, self._digits = self._digits, ""
        if not num or not self.item:
            return
        from . import db
        r = db.one("SELECT id FROM items WHERE source_id=? AND kind='live' AND number=?",
                   (self.item["source_id"], int(num)))
        if r:
            self.play(r["id"])
        else:
            self._cmd(["show-text", f"Zender {num} bestaat niet", "2000"])

    def _alive(self):
        return self.dry_run and self.item is not None or (self.proc is not None and self.proc.poll() is None)

    def _connect(self):
        if self._sock:
            return self._sock
        for _ in range(50):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.sock_path)
                self._sock = s
                return s
            except OSError:
                time.sleep(0.1)
        return None

    def _close_sock(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def _cmd(self, cmd):
        if self.dry_run or not self._alive():
            return None
        s = self._connect()
        if not s:
            return None
        self._req += 1
        try:
            s.sendall((json.dumps({"command": cmd, "request_id": self._req}) + "\n").encode())
        except OSError:
            self._close_sock()
        return None

    def _get(self, prop):
        """Synchroon een eigenschap opvragen via een eigen verbinding."""
        if self.dry_run or not self._alive():
            return None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(self.sock_path)
                s.sendall((json.dumps({"command": ["get_property", prop]}) + "\n").encode())
                buf = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    for line in buf.split(b"\n"):
                        if not line.strip():
                            continue
                        msg = json.loads(line)
                        if "error" in msg and "event" not in msg:
                            return msg.get("data")
        except (OSError, ValueError):
            return None
        return None

    def _ipc_loop(self, proc):
        """Luistert naar gebeurtenissen van mpv (toetsen, voortgang, einde)."""
        s = None
        for _ in range(100):
            if proc.poll() is not None:
                break
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(self.sock_path)
                break
            except OSError:
                s = None
                time.sleep(0.1)
        if not s:
            return
        try:
            for i, prop in enumerate(("time-pos", "duration", "container-fps")):
                s.sendall((json.dumps({"command": ["observe_property", i + 1, prop]}) + "\n").encode())
            buf = b""
            while proc.poll() is None:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        self._event(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
        finally:
            s.close()
            # Alleen opruimen als mpv echt gestopt is; anders houden we het proces vast zodat
            # stop() het later nog kan beëindigen (geen film die 'onzichtbaar' doorspeelt).
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            if proc is self.proc and proc.poll() is not None:
                with self._lock:
                    self._save_progress()
                    self.item = None
                    self.proc = None
                    self._close_sock()

    def _event(self, msg):
        ev = msg.get("event")
        if ev == "property-change":
            if msg.get("name") == "time-pos" and msg.get("data") is not None:
                self.position = float(msg["data"])
            elif msg.get("name") == "duration" and msg.get("data") is not None:
                self.duration = float(msg["data"])
            elif msg.get("name") == "container-fps" and msg.get("data"):
                fps = float(msg["data"])
                if abs(fps - getattr(self, "_fps", 0)) > 0.01:
                    self._fps = fps
                    threading.Thread(target=match_refresh, args=(fps,), daemon=True).start()
        elif ev == "client-message":
            args = msg.get("args") or []
            if args[:2] == ["zap", "next"]:
                threading.Thread(target=self._zap, args=(1,), daemon=True).start()
            elif args[:2] == ["zap", "prev"]:
                threading.Thread(target=self._zap, args=(-1,), daemon=True).start()
            elif args[:1] == ["digit"] and len(args) > 1:
                self._digit(args[1])
            elif args[:1] == ["fav"] and self.item:
                fav = catalog.toggle_favorite(self.item["id"])
                self._cmd(["show-text", "Toegevoegd aan favorieten" if fav else "Uit favorieten", "2000"])
            elif args[:1] == ["info"] and self.item:
                self._show_info()
        elif ev == "end-file" and msg.get("reason") == "error":
            self.error = "Stream kon niet worden afgespeeld"
            self._cmd(["show-text", "Stream kon niet worden afgespeeld", "4000"])

    def _show_info(self):
        lines = [self.title]
        if self.item["kind"] == "live":
            for p in catalog.item_epg(self.item["id"])[:2]:
                lines.append(time.strftime("%H:%M", time.localtime(p["start"])) + "  " + (p["title"] or ""))
        self._cmd(["show-text", "\n".join(lines), "5000"])

    def _save_progress(self):
        if self.item and self.item["kind"] != "live":
            catalog.save_progress(self._progress_key(self.item, self.episode), self.position, self.duration)

    def _stderr_loop(self, proc):
        for line in proc.stderr:
            txt = line.decode(errors="replace").strip()
            if txt and ("error" in txt.lower() or "failed" in txt.lower()):
                log.warning("mpv: %s", txt)
