"""Geplande uitzendingen: op het begintijdstip automatisch naar die zender schakelen.

Wat er dan speelt (film, serie, andere zender) stopt; staat een tv uit, dan probeert de Pi
hem eerst aan te zetten (HDMI-CEC of het Android TV-protocol).
"""
import logging
import threading
import time
import uuid

from . import catalog, config, devices

log = logging.getLogger("schedule")
LEAD = 5            # seconden voor de begintijd al schakelen
EXPIRE = 15 * 60    # gemiste herinneringen na 15 minuten vergeten
_lock = threading.Lock()


def _all(state=None):
    state = state or config.load_state()
    return state.setdefault("schedules", [])


def list_all():
    now = time.time()
    return sorted([s for s in _all() if s["start"] > now - EXPIRE], key=lambda s: s["start"])


def add(item_id, start, stop, title, targets):
    it = catalog.get_item(str(item_id or ""))
    if not it or it["kind"] != "live":
        raise ValueError("Onbekende zender")
    start, stop = int(start), int(stop or 0)
    if start < time.time() - 60:
        raise ValueError("Deze uitzending is al begonnen")
    targets = [t for t in (targets or []) if isinstance(t, str)] or [devices.PI]
    with _lock:
        state = config.load_state()
        items = _all(state)
        for s in items:   # dezelfde uitzending: alleen de tv's bijwerken
            if s["item_id"] == it["id"] and s["start"] == start:
                s["targets"] = targets
                config.save_state(state)
                return s
        s = {"id": uuid.uuid4().hex[:10], "item_id": it["id"], "channel": it["name"], "logo": it.get("logo"),
             "title": str(title or "")[:200], "start": start, "stop": stop, "targets": targets}
        items.append(s)
        config.save_state(state)
    return s


def remove(sid):
    with _lock:
        state = config.load_state()
        before = len(_all(state))
        state["schedules"] = [s for s in _all(state) if s["id"] != sid]
        config.save_state(state)
    return {"ok": True, "removed": before - len(state["schedules"])}


def _start_on(s):
    """Op elke gekozen tv naar de zender schakelen; tv's die uit staan eerst aanzetten."""
    tvs = {t["id"]: t for t in devices.list_tvs()}
    ready = [t for t in s["targets"] if t in tvs and tvs[t]["online"] and not tvs[t].get("standby")]
    sleepy = [t for t in s["targets"] if t in tvs and t not in ready]
    if ready:
        try:
            devices.play(ready, s["item_id"], None, True)
        except ValueError as e:
            log.warning("Planning %s: %s", s["title"], e)
    for t in sleepy:
        if not tvs[t].get("can_power"):
            continue
        try:
            devices.power(t, True)
        except ValueError as e:
            log.warning("Planning: %s aanzetten mislukt: %s", t, e)
            continue
        for _ in range(20):          # wachten tot de app op de tv er weer is
            time.sleep(3)
            tv = next((x for x in devices.list_tvs() if x["id"] == t), None)
            if tv and tv["online"]:
                try:
                    devices.play([t], s["item_id"], None, True)
                except ValueError as e:
                    log.warning("Planning %s op %s: %s", s["title"], t, e)
                break


def _loop():
    while True:
        time.sleep(5)
        try:
            now = time.time()
            due = []
            with _lock:
                state = config.load_state()
                keep = []
                for s in _all(state):
                    if s["start"] - LEAD <= now:
                        if now - s["start"] < EXPIRE:
                            due.append(s)
                    else:
                        keep.append(s)
                if due or len(keep) != len(_all(state)):
                    state["schedules"] = keep
                    config.save_state(state)
            for s in due:
                log.info("Geplande uitzending: %s op %s", s["title"], s["channel"])
                threading.Thread(target=_start_on, args=(s,), daemon=True).start()
        except Exception as e:  # noqa: BLE001 - de planner mag nooit stoppen
            log.warning("Planner: %s", e)


def start():
    threading.Thread(target=_loop, daemon=True, name="schedule").start()
