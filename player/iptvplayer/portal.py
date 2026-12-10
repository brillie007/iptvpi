"""Koppeling met het webportaal (zoals bij DONtv).

De Pi meldt zich aan met zijn Device ID (MAC) en een 6-cijferige sleutel.
De gebruiker logt op het portaal in met die twee gegevens en voegt daar
playlists toe. De Pi vraagt elke minuut de configuratie op.
"""
import logging
import threading
import time

from . import catalog, config
from .net import FetchError, fetch_json

log = logging.getLogger("portal")
from pathlib import Path as _P

_vf = next((f for f in (_P(__file__).resolve().parent.parent / "VERSION",
                        _P(__file__).resolve().parents[2] / "VERSION") if f.exists()), None)
VERSION = _vf.read_text().strip() if _vf else "dev"
status = {"connected": False, "last": 0, "error": None, "registered": False}


def _payload(state):
    return {"device_id": state["device_id"], "device_key": state["device_key"], "mac": state["mac"],
            "model": "Raspberry Pi 5", "app_version": VERSION}


def sync_once():
    if not config.PORTAL_URL:
        return
    state = config.load_state()
    body = _payload(state)
    body["status"] = {"sources": catalog.status.get("errors", {}), "message": catalog.status.get("message")}
    try:
        cfg = fetch_json(f"{config.PORTAL_URL}/api/device/sync", data=body, method="POST", timeout=20)
        status.update(connected=True, last=int(time.time()), error=None, registered=True)
    except FetchError as e:
        status.update(connected=False, error=str(e))
        log.warning("Portaal niet bereikbaar: %s", e)
        return
    if not isinstance(cfg, dict):
        return
    if cfg.get("version") != state.get("config_version"):
        state = config.load_state()
        state["sources"] = cfg.get("sources") or []
        merged = dict(config.DEFAULT_SETTINGS)
        merged.update(cfg.get("settings") or {})
        state["settings"] = merged
        state["config_version"] = cfg.get("version")
        config.save_state(state)
        log.info("Nieuwe configuratie van portaal (versie %s, %d bronnen)", cfg.get("version"),
                 len(state["sources"]))
        catalog.sync_async()
    if cfg.get("refresh_requested"):
        catalog.sync_async(force=True)


def loop():
    while True:
        try:
            sync_once()
        except Exception as e:  # noqa: BLE001
            log.exception("Portaal-sync fout: %s", e)
        time.sleep(config.PORTAL_POLL_SECONDS)


def start():
    threading.Thread(target=loop, daemon=True).start()
