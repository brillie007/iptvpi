"""VPN (bijv. Proton VPN) via WireGuard op de Pi.

De app draait niet als root. Hij bewaart de WireGuard-configuratie en de keuzes in de datamap
en zet het bestand 'vpn-apply' neer; iptv-vpn.sh (root, via iptv-vpn.path) geeft het daarna door
aan NetworkManager, dat WireGuard zelf regelt. Het thuisnetwerk blijft direct bereikbaar
(bediening, tv's, Chromecast); al het internetverkeer van de Pi gaat door de VPN.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config
from .net import fetch_json

IFACE = "iptvvpn"
HELPER = Path("/usr/local/sbin/iptv-vpn.sh")
ALLOWED = {
    "interface": {"privatekey", "address", "dns", "mtu", "listenport"},
    "peer": {"publickey", "presharedkey", "allowedips", "endpoint", "persistentkeepalive"},
}
_KEY = re.compile(r"^[A-Za-z0-9+/]{42,43}=$")
_pub = {"t": 0.0, "v": None}


def _dir() -> Path:
    d = Path(config.DATA_DIR) / "vpn"
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean_config(text: str) -> tuple[str, dict]:
    """Controleert een WireGuard-bestand en houdt alleen veilige regels over.

    Scripts (PostUp, PreDown, …) worden altijd weggelaten: die zou root anders uitvoeren."""
    if not isinstance(text, str) or len(text) > 20000:
        raise ValueError("Geen geldig WireGuard-bestand")
    out, section, seen = [], None, {"interface": 0, "peer": 0}
    info = {"endpoint": None, "address": None, "dns": None, "full": False}
    keys = set()
    for raw in text.replace("\r", "").split("\n"):
        if section == "peer" and not info.get("label"):
            m = re.fullmatch(r"\s*#\s*([A-Z]{2}[-#\w ]{0,20})\s*", raw)   # Proton: '# NL#123'
            if m:
                info["label"] = m.group(1).strip()
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            section = m.group(1).lower()
            if section not in ALLOWED:
                raise ValueError(f"Onbekend onderdeel [{m.group(1)}] in het bestand")
            seen[section] += 1
            out.append(f"\n[{m.group(1).capitalize()}]")
            continue
        if "=" not in line or section is None:
            raise ValueError("Geen geldig WireGuard-bestand (verwacht [Interface] en [Peer])")
        k, v = (x.strip() for x in line.split("=", 1))
        kl = k.lower()
        if kl not in ALLOWED[section]:
            continue   # PostUp/PreDown/Table/… niet overnemen
        if re.search(r"[;&|`$<>\\\n]", v):
            raise ValueError(f"Ongeldige waarde bij {k}")
        if kl in ("privatekey", "publickey", "presharedkey") and not _KEY.match(v):
            raise ValueError(f"{k} is geen geldige sleutel")
        keys.add((section, kl))
        if kl == "endpoint":
            info["endpoint"] = v
        elif kl == "address":
            info["address"] = v
        elif kl == "dns":
            info["dns"] = v
        elif kl == "allowedips" and "0.0.0.0/0" in v.replace(" ", ""):
            info["full"] = True
        out.append(f"{k} = {v}")
    if seen["interface"] != 1 or seen["peer"] < 1:
        raise ValueError("Het bestand moet één [Interface] en minstens één [Peer] hebben")
    for need in (("interface", "privatekey"), ("interface", "address"), ("peer", "publickey"), ("peer", "endpoint")):
        if need not in keys:
            raise ValueError(f"{need[1]} ontbreekt in het bestand")
    if not info["full"]:
        raise ValueError("AllowedIPs moet 0.0.0.0/0 bevatten (al het verkeer via de VPN)")
    return "\n".join(out).strip() + "\n", info


def settings() -> dict:
    try:
        return json.loads((_dir() / "settings.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_settings(s: dict) -> None:
    p = _dir() / "settings.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s))
    os.replace(tmp, p)


def _apply() -> None:
    """Root-helper laten toepassen (zelfde aanpak als 'Nu bijwerken')."""
    _pub["t"] = 0
    (Path(config.DATA_DIR) / "vpn-apply").write_text(str(time.time()))


def available() -> tuple[bool, str | None]:
    if config.HEADLESS:
        return False, "Niet beschikbaar op een server zonder eigen scherm (gebruik de VPN van Home Assistant of je router)"
    if not HELPER.exists() or not shutil.which("nmcli"):
        return False, "Deze Pi heeft het VPN-onderdeel nog niet (bijwerken en 2 minuten wachten)"
    return True, None


def update(body: dict) -> dict:
    ok, why = available()
    if not ok:
        raise ValueError(why)
    s = settings()
    if body.get("remove"):
        (_dir() / f"{IFACE}.conf").unlink(missing_ok=True)
        s = {"enabled": False, "required": False}
        _save_settings(s)
        _apply()
        return status()
    if body.get("config") is not None:
        text, info = clean_config(body["config"])
        p = _dir() / f"{IFACE}.conf"
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, p)
        s.update(endpoint=info["endpoint"], address=info["address"], dns=info["dns"],
                 name=(body.get("name") or "").strip()[:60] or info.get("label"), enabled=True)
    if "enabled" in body:
        if body["enabled"] and not (_dir() / f"{IFACE}.conf").exists():
            raise ValueError("Voeg eerst een WireGuard-bestand van Proton toe")
        s["enabled"] = bool(body["enabled"])
    if "required" in body:
        s["required"] = bool(body["required"])
    _save_settings(s)
    if body.get("config") is not None or "enabled" in body:
        _apply()
    return status()


def connected() -> bool:
    """Is de VPN-verbinding actief? (lezen mag zonder root)"""
    if not Path(f"/sys/class/net/{IFACE}").exists():
        return False
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "NAME,STATE", "connection", "show", "--active"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True   # interface is er; nmcli niet te lezen
    return any(l.startswith(f"{IFACE}:") and "activated" in l for l in out.splitlines())


def public_ip(force: bool = False) -> dict | None:
    """Het adres waarmee de Pi op internet staat (laat zien of het via Proton gaat)."""
    if not force and time.time() - _pub["t"] < 60:
        return _pub["v"]
    try:
        d = fetch_json("https://ipinfo.io/json", timeout=6)
        v = {"ip": d.get("ip"), "city": d.get("city"), "country": d.get("country"), "org": d.get("org")}
    except Exception:  # noqa: BLE001 - alleen ter informatie
        v = None
    _pub.update(t=time.time(), v=v)
    return v


def status(with_ip: bool = False) -> dict:
    ok, why = available()
    s = settings()
    try:
        res = json.loads((_dir() / "result.json").read_text())
    except (OSError, ValueError):
        res = {}
    pending = (Path(config.DATA_DIR) / "vpn-apply").exists()
    up = connected() if ok else False
    out = {"available": ok, "reason": why, "configured": (_dir() / f"{IFACE}.conf").exists(),
           "enabled": bool(s.get("enabled")), "required": bool(s.get("required")), "connected": up,
           "pending": pending, "endpoint": s.get("endpoint"), "name": s.get("name"), "dns": s.get("dns"),
           "result": res}
    if with_ip:
        out["public"] = public_ip()
    return out


def guard() -> None:
    """'Alleen kijken via VPN': geen stream starten als de VPN niet verbonden is."""
    s = settings()
    if s.get("required") and available()[0] and not connected():
        raise ValueError("VPN is niet verbonden; kijken kan nu niet (instelling 'Alleen kijken via VPN')")


def watch(stop_playback) -> None:
    """Valt de VPN weg terwijl 'Alleen kijken via VPN' aan staat: afspelen op de Pi stoppen."""
    def loop():
        down = 0
        while True:
            time.sleep(15)
            try:
                s = settings()
                if s.get("required") and available()[0] and not connected():
                    down += 1
                    if down >= 2:
                        stop_playback()
                else:
                    down = 0
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=loop, daemon=True).start()
