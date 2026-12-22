"""Alle tv's in huis: de Pi zelf en tv's met de IPTVPi Android-app.

De Android-app meldt zich aan, vraagt met een lang-wachtend verzoek om opdrachten
(afspelen, pauze, volume, ondertitels, ...) en meldt elke paar seconden wat hij speelt.
De pc/telefoon-bediening ziet zo per tv wat er speelt en kan elke tv apart bedienen.
"""
import os
import socket
import subprocess
import threading
import time

from . import atvremote, catalog, config
from .portal import VERSION as PI_VERSION

PI = "pi"
ONLINE_SECONDS = 45          # zo lang na het laatste contact geldt een Android-tv als 'aan'
SETTING_KEYS = ("subtitles_enabled", "subtitle_languages", "subtitle_size", "subtitle_color", "audio_languages")

_lock = threading.Condition()
_runtime: dict[str, dict] = {}   # id -> {"seen": t, "status": {...}, "queue": [...]}
player = None                     # wordt door server.py gezet


def _tvs(state):
    tvs = state.setdefault("tvs", {})
    if config.HEADLESS:
        tvs.pop(PI, None)
    else:
        tvs.setdefault(PI, {"name": "Woonkamer", "type": "pi"})
    return tvs


def _rt(tv_id):
    return _runtime.setdefault(tv_id, {"seen": 0, "status": {"playing": False}, "queue": []})


def settings_for(tv_id):
    state = config.load_state()
    if tv_id == PI:
        return {k: state["settings"].get(k) for k in SETTING_KEYS}
    tv = _tvs(state).get(tv_id) or {}
    base = {k: state["settings"].get(k) for k in SETTING_KEYS}
    base.update({k: v for k, v in (tv.get("settings") or {}).items() if k in SETTING_KEYS})
    return base


# ---------------- Android-app ----------------

def _arp_mac(ip):
    """MAC-adres van een apparaat in het netwerk (uit de ARP-tabel van de Pi), voor Wake-on-LAN."""
    try:
        with open("/proc/net/arp") as f:
            for line in f.read().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[0] == ip and parts[3] != "00:00:00:00:00:00":
                    return parts[3].lower()
    except OSError:
        pass
    return None


def _arp_ip(mac):
    try:
        with open("/proc/net/arp") as f:
            for line in f.read().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[3].lower() == (mac or "").lower():
                    return parts[0]
    except OSError:
        pass
    return None


def _atv_host(tv_id):
    """Huidig IP-adres van een Android-tv; zoekt opnieuw (ARP, mDNS) als het oude niet meer werkt."""
    state = config.load_state()
    tv = _tvs(state).get(tv_id) or {}
    ip = tv.get("ip")
    if ip and atvremote.reachable(ip):
        return ip
    new = None
    arp = _arp_ip(tv.get("mac"))
    if arp and arp != ip and atvremote.reachable(arp):
        new = arp
    if not new:
        found = [(fip, n) for fip, n in atvremote.discover() if fip != ip]
        named = [fip for fip, n in found if n and n == tv.get("atv_name")]
        if named:
            new = named[0]
        elif len(found) == 1:
            new = found[0][0]
    if new:
        state = config.load_state()
        _tvs(state)[tv_id]["ip"] = new
        config.save_state(state)
        return new
    return ip


def hello(tv_id, name="", model="", version="", kind="android", ip=None):
    """Aanmelden van een Android-tv; geeft zijn naam en instellingen terug."""
    tv_id = str(tv_id)[:64]
    if not tv_id or tv_id == PI:
        raise ValueError("Ongeldig apparaat")
    state = config.load_state()
    tvs = _tvs(state)
    if tv_id not in tvs:
        used = {t.get("name") for t in tvs.values()}
        default = "Pc" if kind == "windows" else "Android-tv"
        base = (name or model or default).strip()[:40] or default
        nm, n = base, 2
        while nm in used:
            nm, n = f"{base} {n}", n + 1
        tvs[tv_id] = {"name": nm, "type": kind if kind in ("android", "windows") else "android", "model": model[:60]}
        config.save_state(state)
    version = str(version or "")[:20]
    changed = False
    if version and tvs[tv_id].get("app_version") != version:
        tvs[tv_id]["app_version"] = version
        changed = True
    if ip and not ip.startswith("127."):
        mac = _arp_mac(ip)
        if tvs[tv_id].get("ip") != ip or (mac and tvs[tv_id].get("mac") != mac):
            tvs[tv_id]["ip"] = ip
            if mac:
                tvs[tv_id]["mac"] = mac
            changed = True
    if changed:
        config.save_state(state)
    with _lock:
        _rt(tv_id)["seen"] = time.time()
    return {"id": tv_id, "name": tvs[tv_id]["name"], "settings": settings_for(tv_id), "latest_app": PI_VERSION}


def report(tv_id, status):
    with _lock:
        rt = _rt(str(tv_id))
        rt["seen"] = time.time()
        rt["status"] = status if isinstance(status, dict) else {"playing": False}
    return {"ok": True}


def wait(tv_id, timeout=25.0, screen=None):
    """Lang wachten op opdrachten voor deze tv (houdt de tv ook als 'aan' gemarkeerd)."""
    tv_id = str(tv_id)
    end = time.time() + max(1.0, min(float(timeout), 30.0))
    with _lock:
        rt = _rt(tv_id)
        if screen in ("on", "off"):
            rt["screen_off"] = screen == "off"
        while True:
            rt["seen"] = time.time()
            if rt["queue"]:
                cmds, rt["queue"] = rt["queue"], []
                return cmds
            left = end - time.time()
            if left <= 0:
                return []
            _lock.wait(left)


def _send(tv_id, cmd):
    with _lock:
        _rt(tv_id)["queue"].append(cmd)
        _lock.notify_all()


# ---------------- overzicht ----------------

def _pi_status():
    st = player.status()
    st["tracks"] = player.tracks() if st["playing"] else []
    if st["playing"]:
        st.update(player.live_props())
        if st.get("kind") == "live" and st.get("item_id"):
            st["epg"] = catalog.item_epg(st["item_id"])[:2]
    return st


def _online(tv_id, rt):
    return tv_id == PI or time.time() - rt.get("seen", 0) < ONLINE_SECONDS


def list_tvs():
    state = config.load_state()
    out = []
    for tv_id, tv in _tvs(state).items():
        with _lock:
            rt = dict(_rt(tv_id))
        online = _online(tv_id, rt)
        if tv_id == PI:
            status = _pi_status()
        else:
            status = dict(rt.get("status") or {}) if online else {"playing": False}
            if status.get("playing") and status.get("kind") == "live" and status.get("item_id"):
                status["epg"] = catalog.item_epg(status["item_id"])[:2]
        if status.get("playing") and status.get("kind") == "live" and status.get("item_id"):
            it = catalog.get_item(status["item_id"])
            status["archive_days"] = int(((it or {}).get("extra") or {}).get("archive") or 0)
        out.append({"id": tv_id, "name": tv.get("name") or tv_id, "type": tv.get("type", "android"),
                    "standby": bool(online and rt.get("screen_off")),
                    "can_power": tv.get("type", "android") in ("pi", "android") if tv_id != PI else True,
                    "wol": bool(tv.get("mac")),
                    "atv_paired": bool(tv.get("atv_paired")),
                    "ip": tv.get("ip") if tv_id != PI else None,
                    "model": tv.get("model"), "online": online, "status": status,
                    "app_version": PI_VERSION if tv_id == PI else tv.get("app_version"),
                    "update": tv_id != PI and _older(tv.get("app_version"), PI_VERSION),
                    "settings": settings_for(tv_id)})
    return out


def _ver(v):
    out = []
    for part in str(v or "").split("-")[0].split("."):
        out.append(int(part) if part.isdigit() else 0)
    return out


def _older(have, latest):
    """True als de app op de tv ouder is dan de versie van de Pi (oude apps melden geen versie)."""
    if not latest or latest == "dev":
        return False
    return not have or _ver(have) < _ver(latest)


def tv_for_ip(ip):
    """Welke tv hoort bij dit adres? (tv-menu in de Android-app; de Pi zelf = 127.0.0.1)"""
    if ip and not ip.startswith("127."):
        for tv_id, tv in _tvs(config.load_state()).items():
            if tv_id != PI and tv.get("ip") == ip:
                return tv_id
    if config.HEADLESS:
        raise ValueError("Deze tv is (nog) niet bekend bij de server")
    return PI


def online_ids():
    return [t["id"] for t in list_tvs() if t["online"]]


# ---------------- bediening ----------------

def stream_info(item_id, episode=None):
    """Stream-adres + gegevens om een item op een andere speler af te spelen."""
    it = catalog.get_item(str(item_id or ""))
    if not it:
        raise ValueError("Onbekend item")
    st = catalog.get_source(it["source_id"]).resolve(it, episode)
    title = it["name"] + (f" - {episode.get('name')}" if episode else "")
    key = f"{it['id']}#{episode['id']}" if isinstance(episode, dict) and episode.get("id") else it["id"]
    return {"url": st["url"], "title": title, "user_agent": st.get("user_agent"),
            "headers": st.get("headers") or {}, "subtitles": st.get("subtitles") or [],
            "item_id": it["id"], "kind": "archive" if isinstance(episode, dict) and episode.get("archive") else it["kind"],
            "episode": episode,
            "resume": catalog.get_progress(key) if it["kind"] != "live" or (isinstance(episode, dict) and episode.get("archive")) else 0,
            "number": it.get("number"), "logo": it.get("logo")}


def play(targets, item_id, episode=None, resume=True):
    """Afspelen op een of meer tv's ('all' = alle tv's die aan staan)."""
    if targets in (None, "", "all") or targets == ["all"]:
        ids = online_ids()
    else:
        ids = [targets] if isinstance(targets, str) else list(targets)
    known = {t["id"]: t for t in list_tvs()}
    started, problems = [], []
    info = None
    for tv_id in ids:
        tv = known.get(tv_id)
        if not tv:
            problems.append(f"Onbekende tv {tv_id}")
            continue
        if not tv["online"]:
            problems.append(f"{tv['name']} staat uit of de IPTVPi-app is niet open")
            continue
        if tv_id == PI:
            threading.Thread(target=_cec_wake, daemon=True).start()   # tv aan en naar de Pi schakelen
            player.play(item_id, episode, resume)
        else:
            if info is None:
                info = stream_info(item_id, episode)
            s = dict(info)
            if not resume:
                s["resume"] = 0
            _send(tv_id, {"cmd": "play", "stream": s, "settings": settings_for(tv_id)})
        started.append(tv["name"])
    if not started:
        raise ValueError("; ".join(problems) or "Geen tv gevonden die aan staat")
    return {"started": started, "problems": problems}


PI_COMMANDS = {"pause": "pause", "stop": "stop", "mute": "mute", "zap_next": "zap_next", "zap_prev": "zap_prev",
               "seek_fwd": "seek_fwd", "seek_back": "seek_back", "vol_up": "vol_up", "vol_down": "vol_down"}
PI_PROPS = {"volume": "volume", "seek": "time-pos", "sub_scale": "sub-scale", "sub_delay": "sub-delay",
            "set_pause": "pause"}
ACTIONS = set(PI_COMMANDS) | set(PI_PROPS) | {"sub", "audio", "update_app"}


def control(tv_id, action, value=None):
    if action not in ACTIONS:
        raise ValueError("Onbekende opdracht")
    if tv_id == PI:
        if action == "update_app":
            raise ValueError("De Pi werkt zichzelf bij via Nu bijwerken")
        if action in PI_COMMANDS:
            player.command(PI_COMMANDS[action])
        elif action in PI_PROPS:
            player.set_prop(PI_PROPS[action], value)
        else:
            player.set_track("sub" if action == "sub" else "audio", value)
        return {"ok": True}
    tv = _tvs(config.load_state()).get(tv_id)
    if not tv:
        raise ValueError("Onbekende tv")
    with _lock:
        online = _online(tv_id, dict(_rt(tv_id)))
    if not online and action in atvremote.KEYS and tv.get("atv_paired"):
        # app niet open: volume via de netwerk-afstandsbediening
        try:
            atvremote.key(_atv_host(tv_id), atvremote.KEYS[action])
            return {"ok": True}
        except (OSError, ValueError) as e:
            raise ValueError(f"{tv['name']} reageert niet ({e})") from e
    _send(tv_id, {"cmd": action, "value": value})
    return {"ok": True}


# ---------------- verder kijken op een andere tv ----------------

def move(src, targets):
    """Wat er op 'src' speelt, verder laten spelen op 'targets' (vanaf hetzelfde punt) en src stoppen."""
    tvs = {t["id"]: t for t in list_tvs()}
    tv = tvs.get(src)
    st = (tv or {}).get("status") or {}
    if not st.get("playing") or not st.get("item_id"):
        raise ValueError("Er speelt niets op die tv")
    targets = [t for t in (targets or []) if t != src]
    if not targets:
        raise ValueError("Kies een andere tv")
    item, ep = st["item_id"], st.get("episode")
    if st.get("kind") != "live" and st.get("position") and st.get("duration"):
        key = f"{item}#{ep['id']}" if isinstance(ep, dict) and ep.get("id") else item
        catalog.save_progress(key, float(st["position"]), float(st["duration"]))
    try:
        control(src, "stop")      # eerst stoppen: scheelt een verbinding bij de provider
    except ValueError:
        pass
    time.sleep(0.6)
    res = play(targets, item, ep, True)
    res["from"] = tv["name"]
    return res


# ---------------- aan- en uitzetten ----------------

def _cec(*args):
    """cec-ctl naar de tv (logisch adres 0) op elke HDMI-poort; True als het ergens lukte."""
    ok = False
    for dev in ("/dev/cec0", "/dev/cec1"):
        if not os.path.exists(dev):
            continue
        try:
            r = subprocess.run(["cec-ctl", "-d", dev, "--to", "0", *args], capture_output=True, text=True, timeout=8)
            if r.returncode != 0 or "No logical address" in (r.stdout + r.stderr):
                # nog niet aangemeld op de CEC-bus: eerst als afspeelapparaat aanmelden en opnieuw
                subprocess.run(["cec-ctl", "-d", dev, "--playback", "--osd-name", "IPTV Pi"],
                               capture_output=True, timeout=8)
                r = subprocess.run(["cec-ctl", "-d", dev, "--to", "0", *args], capture_output=True, text=True, timeout=8)
            ok = ok or r.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return ok


def _cec_phys():
    for dev in ("/dev/cec0", "/dev/cec1"):
        if not os.path.exists(dev):
            continue
        try:
            info = subprocess.run(["cec-ctl", "-d", dev], capture_output=True, text=True, timeout=8).stdout
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        pa = next((ln.split(":", 1)[1].strip() for ln in info.splitlines() if "Physical Address" in ln), None)
        if pa and pa != "f.f.f.f":
            return pa
    return None


def _cec_wake():
    ok = _cec("--image-view-on")
    pa = _cec_phys()
    if pa:
        _cec("--active-source", f"phys-addr={pa}")   # meteen naar de HDMI-ingang van de Pi
    return ok


def _wol(mac, ip=None):
    """Wake-on-LAN 'magic packet' naar de tv."""
    data = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16
    targets = {("255.255.255.255", 9), ("255.255.255.255", 7)}
    if ip and ip.count(".") == 3:
        targets.add((ip.rsplit(".", 1)[0] + ".255", 9))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for t in targets:
            try:
                s.sendto(data, t)
            except OSError:
                pass


def power(tv_id, on):
    state = config.load_state()
    tv = _tvs(state).get(tv_id)
    if not tv:
        raise ValueError("Onbekende tv")
    kind = tv.get("type", "android")
    if tv_id == PI:
        if on:
            ok = _cec_wake()
        else:
            player.stop()
            ok = _cec("--standby")
        if not ok:
            raise ValueError("De tv reageert niet via HDMI. Zet op de tv HDMI-CEC aan (bij LG heet dat SimpLink).")
        return {"ok": True, "message": f"{tv['name']} gaat {'aan' if on else 'uit'}"}
    if kind == "windows":
        raise ValueError("Een pc kan ik niet op afstand aan- of uitzetten")
    if tv.get("atv_paired") and tv.get("ip"):
        # Via het Android TV Remote-protocol (zoals de Google TV-app): betrouwbaar aan/uit + IPTVPi starten
        err = None
        deadline = time.time() + (25 if on else 8)
        while time.time() < deadline:
            if on and tv.get("mac"):
                _wol(tv["mac"], tv.get("ip"))
            try:
                atvremote.power(_atv_host(tv_id), on)
                with _lock:
                    _rt(tv_id)["screen_off"] = not on
                return {"ok": True, "message": f"{tv['name']} gaat {'aan en start IPTVPi' if on else 'uit'}"}
            except (OSError, ValueError) as e:
                err = e
                time.sleep(2)
        if not on:
            _send(tv_id, {"cmd": "power_off"})   # terugvallen op de app
            return {"ok": True, "message": f"{tv['name']} gaat uit (via de app)"}
        raise ValueError(f"{tv['name']} reageert niet ({err}). Staat Wake on Wireless aan en is de tv in stand-by (niet van de stroom)?")
    if on:
        if tv.get("mac"):
            _wol(tv["mac"], tv.get("ip"))
        _send(tv_id, {"cmd": "power_on"})   # als de app nog wakker is: scherm aan
        with _lock:
            _rt(tv_id)["screen_off"] = False
        return {"ok": True, "message": f"Aanzetten van {tv['name']} gevraagd" +
                ("" if tv.get("mac") else " (MAC-adres onbekend: Wake-on-LAN niet mogelijk)")}
    _send(tv_id, {"cmd": "power_off"})
    with _lock:
        _rt(tv_id)["screen_off"] = True
    return {"ok": True, "message": f"{tv['name']} gaat uit"}


def atv_pair(tv_id, step, code=None):
    """Eenmalig koppelen met het Android TV Remote-protocol (code verschijnt op de tv)."""
    state = config.load_state()
    tv = _tvs(state).get(tv_id)
    if not tv or tv.get("type") != "android":
        raise ValueError("Alleen voor Android-tv's")
    if not tv.get("ip"):
        raise ValueError("Het adres van de tv is nog onbekend; open IPTVPi even op de tv")
    if step == "start":
        atvremote.pair_start(tv_id, _atv_host(tv_id))
        return {"ok": True, "message": "Er staat nu een code op de tv"}
    atvremote.pair_finish(tv_id, code)
    state = config.load_state()
    t = _tvs(state)[tv_id]
    t["atv_paired"] = True
    try:   # naam onthouden waarmee de tv zich in het netwerk meldt (om hem later terug te vinden)
        t["atv_name"] = next((n for fip, n in atvremote.discover(1.5) if fip == t.get("ip") and n), t.get("atv_name"))
    except OSError:
        pass
    config.save_state(state)
    return {"ok": True, "message": f"{tv['name']} is gekoppeld: aan/uit werkt nu via het netwerk"}


def set_settings(tv_id, values):
    vals = {k: values[k] for k in SETTING_KEYS if k in values}
    state = config.load_state()
    tvs = _tvs(state)
    if tv_id == PI:
        local = state.setdefault("local_settings", {})
        for k, v in vals.items():
            state["settings"][k] = v
            local[k] = v
    elif tv_id in tvs:
        tvs[tv_id].setdefault("settings", {}).update(vals)
    else:
        raise ValueError("Onbekende tv")
    config.save_state(state)
    s = settings_for(tv_id)
    if tv_id != PI:
        _send(tv_id, {"cmd": "settings", "value": s})
    return s


def rename(tv_id, name):
    name = str(name or "").strip()[:40]
    if not name:
        raise ValueError("Geef een naam op")
    state = config.load_state()
    tvs = _tvs(state)
    if tv_id not in tvs:
        raise ValueError("Onbekende tv")
    tvs[tv_id]["name"] = name
    config.save_state(state)
    if tv_id != PI:
        _send(tv_id, {"cmd": "name", "value": name})
    return {"id": tv_id, "name": name}


def forget(tv_id):
    if tv_id == PI:
        raise ValueError("De Pi zelf kan niet worden verwijderd")
    state = config.load_state()
    if _tvs(state).pop(tv_id, None) is not None:
        config.save_state(state)
    with _lock:
        _runtime.pop(tv_id, None)
    return {"ok": True}
