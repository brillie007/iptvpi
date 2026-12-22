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
    targets = [t for t in (targets or []) if isinstance(t, str)]
    if not targets:
        if config.HEADLESS:
            raise ValueError("Kies minstens één tv")
        targets = [devices.PI]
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


def history():
    """Wat er bij de laatste geplande uitzendingen gebeurd is (voor 'Nu bezig')."""
    return list(reversed(config.load_state().get("schedule_log") or []))[:8]


def _log(s, results):
    with _lock:
        state = config.load_state()
        hist = state.setdefault("schedule_log", [])
        hist.append({"title": s["title"], "channel": s["channel"], "start": s["start"], "time": int(time.time()),
                     "results": results})
        state["schedule_log"] = hist[-10:]
        config.save_state(state)


def _tv(tv_id):
    return next((x for x in devices.list_tvs() if x["id"] == tv_id), None)


def _playing_it(tv_id, item_id):
    """Speelt deze tv echt de geplande zender (en loopt het beeld)?"""
    tv = _tv(tv_id)
    st = (tv or {}).get("status") or {}
    if not tv or not tv["online"] or not st.get("playing") or st.get("item_id") != item_id or st.get("error"):
        return False
    if tv_id == devices.PI and not st.get("dry_run"):
        return (st.get("position") or 0) > 0
    return True


def _switch(tv_id, s, tries=3):
    """Naar de zender schakelen en controleren dat hij echt speelt; zo nodig opnieuw proberen.

    Eerst stoppen en even wachten: veel providers staan maar een paar verbindingen tegelijk toe,
    en zolang de oude stream nog openstaat weigeren ze de nieuwe."""
    last = "speelt niet"
    for attempt in range(tries):
        try:
            tv = _tv(tv_id)
            if tv and (tv.get("status") or {}).get("playing"):
                devices.control(tv_id, "stop")
                time.sleep(2 + 2 * attempt)
            devices.play([tv_id], s["item_id"], None, True)
        except Exception as e:  # noqa: BLE001 - nooit de planner laten stoppen
            last = str(e)
            log.warning("Planning %s op %s (poging %d): %s", s["title"], tv_id, attempt + 1, e)
            time.sleep(3)
            continue
        for _ in range(8):           # tot 16 s wachten tot het beeld loopt
            time.sleep(2)
            if _playing_it(tv_id, s["item_id"]):
                return "ok"
        st = ((_tv(tv_id) or {}).get("status") or {})
        last = st.get("error") or "de zender startte niet"
        log.warning("Planning %s op %s (poging %d): %s", s["title"], tv_id, attempt + 1, last)
    return last


def _start_on(s):
    """Op elke gekozen tv naar de zender schakelen; tv's die uit staan eerst aanzetten."""
    tvs = {t["id"]: t for t in devices.list_tvs()}
    results = {}
    threads = []

    def one(t):
        name = tvs[t]["name"] if t in tvs else t
        try:
            if t not in tvs:
                results[name] = "tv bestaat niet meer"
                return
            if not tvs[t]["online"] or tvs[t].get("standby"):
                if not tvs[t].get("can_power"):
                    results[name] = "tv stond uit"
                    return
                devices.power(t, True)
                for _ in range(20):          # wachten tot de app op de tv er weer is
                    time.sleep(3)
                    tv = _tv(t)
                    if tv and tv["online"] and not tv.get("standby"):
                        break
                else:
                    results[name] = "tv ging niet aan"
                    return
            results[name] = _switch(t, s)
        except Exception as e:  # noqa: BLE001
            results[name] = str(e)

    for t in s["targets"]:
        th = threading.Thread(target=one, args=(t,), daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join(timeout=180)
    log.info("Geplande uitzending %s: %s", s["title"], results)
    _log(s, results)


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
