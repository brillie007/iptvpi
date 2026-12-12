"""Alle tv's in huis: de Pi zelf en tv's met de IPTVPi Android-app.

De Android-app meldt zich aan, vraagt met een lang-wachtend verzoek om opdrachten
(afspelen, pauze, volume, ondertitels, ...) en meldt elke paar seconden wat hij speelt.
De pc/telefoon-bediening ziet zo per tv wat er speelt en kan elke tv apart bedienen.
"""
import threading
import time

from . import catalog, config
from .portal import VERSION as PI_VERSION

PI = "pi"
ONLINE_SECONDS = 45          # zo lang na het laatste contact geldt een Android-tv als 'aan'
SETTING_KEYS = ("subtitles_enabled", "subtitle_languages", "subtitle_size", "subtitle_color", "audio_languages")

_lock = threading.Condition()
_runtime: dict[str, dict] = {}   # id -> {"seen": t, "status": {...}, "queue": [...]}
player = None                     # wordt door server.py gezet


def _tvs(state):
    tvs = state.setdefault("tvs", {})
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

def hello(tv_id, name="", model="", version="", kind="android"):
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
    if version and tvs[tv_id].get("app_version") != version:
        tvs[tv_id]["app_version"] = version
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


def wait(tv_id, timeout=25.0):
    """Lang wachten op opdrachten voor deze tv (houdt de tv ook als 'aan' gemarkeerd)."""
    tv_id = str(tv_id)
    end = time.time() + max(1.0, min(float(timeout), 30.0))
    with _lock:
        rt = _rt(tv_id)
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
        out.append({"id": tv_id, "name": tv.get("name") or tv_id, "type": tv.get("type", "android"),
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
            "item_id": it["id"], "kind": it["kind"], "episode": episode,
            "resume": catalog.get_progress(key) if it["kind"] != "live" else 0,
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
    if tv_id not in _tvs(config.load_state()):
        raise ValueError("Onbekende tv")
    _send(tv_id, {"cmd": action, "value": value})
    return {"ok": True}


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
