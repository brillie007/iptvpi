"""Instellingen, paden en apparaat-identiteit.

Alles is te overschrijven met omgevingsvariabelen (zie deploy/player.env).
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import uuid
from pathlib import Path

DATA_DIR = Path(os.environ.get("IPTV_DATA_DIR", "/var/lib/iptv-player"))
PORTAL_URL = os.environ.get("IPTV_PORTAL_URL", "").rstrip("/")
PORTAL_SYNC_URL = os.environ.get("IPTV_PORTAL_SYNC_URL", "").strip()  # optioneel; anders via portal.json
LISTEN_HOST = os.environ.get("IPTV_LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("IPTV_LISTEN_PORT", "8080"))
# Bediening vanaf pc/telefoon in het thuisnetwerk (koppelen met de sleutel van de tv)
REMOTE_ENABLED = os.environ.get("IPTV_REMOTE", "1").lower() not in ("0", "uit", "off", "no", "false")
REMOTE_HOST = os.environ.get("IPTV_REMOTE_HOST", "0.0.0.0")
REMOTE_PORT = int(os.environ.get("IPTV_REMOTE_PORT", "8091"))
# Zonder eigen scherm (bijv. als Home Assistant-add-on): geen "Woonkamer"-tv, alleen Android-tv's en pc's
HEADLESS = os.environ.get("IPTV_HEADLESS", "0").lower() in ("1", "aan", "on", "yes", "true")
MPV_BIN = os.environ.get("IPTV_MPV_BIN", "mpv")
MPV_CONFIG_DIR = os.environ.get("IPTV_MPV_CONFIG_DIR", str(Path(__file__).resolve().parent.parent / "mpv"))
PORTAL_POLL_SECONDS = int(os.environ.get("IPTV_PORTAL_POLL", "60"))
SOURCE_REFRESH_HOURS = float(os.environ.get("IPTV_REFRESH_HOURS", "72"))   # zenderlijst opnieuw ophalen
EPG_REFRESH_HOURS = float(os.environ.get("IPTV_EPG_HOURS", "8"))           # tv-gids opnieuw ophalen
TIMEZONE = os.environ.get("IPTV_TIMEZONE", "Europe/Amsterdam")
CONNECT_STATUS_PATH = os.environ.get("IPTV_CONNECT_STATUS", "/run/iptv-connect/status.json")

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "catalog.sqlite"
STATE_PATH = DATA_DIR / "device.json"
LOCAL_SOURCES_PATH = DATA_DIR / "sources.json"  # gebruikt als er geen portaal is

DEFAULT_SETTINGS = {
    "subtitles_enabled": True,          # ondertitels standaard aan als ze er zijn
    "subtitle_languages": ["nl", "en"],  # voorkeursvolgorde
    "subtitle_size": 46,                 # mpv sub-font-size (op 720p-schaal)
    "subtitle_color": "wit",             # wit of geel
    "audio_languages": ["nl", "en"],
    "show_clock": True,
}

_lock = threading.Lock()


def _read_mac() -> str:
    """MAC-adres van eth0 (of wlan0) als stabiele basis voor het Device ID."""
    for iface in ("eth0", "end0", "wlan0"):
        p = Path(f"/sys/class/net/{iface}/address")
        if p.exists():
            mac = p.read_text().strip().upper()
            if mac and mac != "00:00:00:00:00:00":
                return mac
    node = uuid.getnode()
    return ":".join(f"{(node >> s) & 0xFF:02X}" for s in range(40, -1, -8))


def _read_serial() -> str | None:
    """Serienummer van de Pi (blijft gelijk na opnieuw flashen)."""
    for p in ("/sys/firmware/devicetree/base/serial-number", "/proc/device-tree/serial-number"):
        try:
            v = Path(p).read_bytes().strip(b"\x00 \n").decode(errors="ignore").strip()
            if v and v.strip("0"):
                return v.lower()
        except OSError:
            pass
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith("serial"):
                v = line.split(":", 1)[1].strip().lower()
                if v.strip("0"):
                    return v
    except OSError:
        pass
    return None


def _new_device_key() -> str:
    """6 cijfers. Afgeleid van het serienummer, zodat de sleutel na opnieuw flashen gelijk blijft
    en het portaal de Pi blijft herkennen. Zonder serienummer: willekeurig."""
    serial = os.environ.get("IPTV_SERIAL") or _read_serial()
    if not serial:
        return f"{secrets.randbelow(10**6):06d}"
    digest = hmac.new(b"iptvpi-device-key-v1", serial.encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 10**6:06d}"


def load_state() -> dict:
    with _lock:
        if STATE_PATH.exists():
            state = json.loads(STATE_PATH.read_text())
        else:
            state = {}
        changed = False
        if "mac" not in state:
            state["mac"] = _read_mac()
            changed = True
        if "device_id" not in state:
            # Net als DONtv: het Device ID is het MAC-adres.
            state["device_id"] = state["mac"]
            changed = True
        if "device_key" not in state:
            # Korte code die op de tv staat; nodig om in het portaal in te loggen.
            state["device_key"] = _new_device_key()
            changed = True
        if "remote_secret" not in state:
            state["remote_secret"] = secrets.token_hex(32)
            changed = True
        if "settings" not in state:
            state["settings"] = dict(DEFAULT_SETTINGS)
            changed = True
        else:
            for k, v in DEFAULT_SETTINGS.items():
                if k not in state["settings"]:
                    state["settings"][k] = v
                    changed = True
        state.setdefault("sources", [])
        state.setdefault("config_version", 0)
        if changed:
            _write(state)
        return state


def save_state(state: dict) -> None:
    with _lock:
        _write(state)


def _write(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(tmp, STATE_PATH)


def local_sources() -> list:
    """Bronnen uit sources.json, voor gebruik zonder portaal (handig bij testen)."""
    if LOCAL_SOURCES_PATH.exists():
        try:
            data = json.loads(LOCAL_SOURCES_PATH.read_text())
            return data if isinstance(data, list) else data.get("sources", [])
        except (ValueError, OSError):
            return []
    return []
