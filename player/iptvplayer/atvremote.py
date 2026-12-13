"""Android TV Remote-protocol (v2): het protocol van de Google TV-app op je telefoon.

Hiermee kan de Pi een Android-tv aan- en uitzetten en IPTVPi starten, ook als de
tv in stand-by staat (met 'Wake on Wireless/LAN' aan). Eenmalig koppelen met de
code die de tv laat zien; daarna gaat het vanzelf.

Poort 6467: koppelen. Poort 6466: bediening. Beide via TLS met een eigen certificaat.
Berichten zijn protobuf met een lengte ervoor; hier met de hand gecodeerd (geen extra pakketten).
"""
import hashlib
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import config

PAIR_PORT = 6467
REMOTE_PORT = 6466
KEY_POWER = 26
APP_LINK = "market://launch?id=nl.iptvpi.tv"

CERT = config.DATA_DIR / "atv-cert.pem"
KEY = config.DATA_DIR / "atv-key.pem"


# ---------------- protobuf (alleen wat nodig is) ----------------

def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _f_int(field, value):
    return _varint(field << 3) + _varint(value)


def _f_bytes(field, data):
    if isinstance(data, str):
        data = data.encode()
    return _varint(field << 3 | 2) + _varint(len(data)) + data


def _read_varint(buf, i):
    shift = val = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, i
        shift += 7


def parse(buf):
    """Protobuf-bericht -> {veldnummer: [waarden]} (bytes voor ingepakte velden)."""
    out = {}
    i = 0
    while i < len(buf):
        key, i = _read_varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            val, i = _read_varint(buf, i)
        elif wire == 2:
            n, i = _read_varint(buf, i)
            val = bytes(buf[i:i + n])
            i += n
        elif wire == 5:
            val = bytes(buf[i:i + 4]); i += 4
        elif wire == 1:
            val = bytes(buf[i:i + 8]); i += 8
        else:
            raise ValueError("Onbekend protobuf-type")
        out.setdefault(field, []).append(val)
    return out


# ---------------- verbinding ----------------

def _ensure_cert():
    if CERT.exists() and KEY.exists():
        return
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "7300",
                    "-keyout", str(KEY), "-out", str(CERT), "-subj", "/CN=IPTVPi remote"],
                   check=True, capture_output=True, timeout=60)


class Conn:
    def __init__(self, host, port, timeout=8):
        _ensure_cert()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.load_cert_chain(str(CERT), str(KEY))
        raw = socket.create_connection((host, port), timeout=timeout)
        self.sock = ctx.wrap_socket(raw)
        self.sock.settimeout(timeout)

    def send(self, payload):
        self.sock.sendall(_varint(len(payload)) + payload)

    def _exact(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("Tv verbrak de verbinding")
            data += chunk
        return data

    def recv(self):
        n = shift = 0
        while True:
            b = self._exact(1)[0]
            n |= (b & 0x7F) << shift
            if not b & 0x80:
                break
            shift += 7
        return parse(self._exact(n))

    def server_cert(self):
        return self.sock.getpeercert(binary_form=True)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _rsa_numbers(pem_or_der, der=False):
    """(modulus-bytes, exponent-bytes) van een certificaat, via openssl."""
    with tempfile.NamedTemporaryFile(suffix=".crt") as f:
        f.write(pem_or_der)
        f.flush()
        args = ["openssl", "x509", "-noout", "-modulus", "-text", "-in", f.name] + (["-inform", "DER"] if der else [])
        txt = subprocess.run(args, capture_output=True, text=True, timeout=15, check=True).stdout
    mod = next(ln.split("=", 1)[1].strip() for ln in txt.splitlines() if ln.startswith("Modulus="))
    exp = next(int(ln.split(":")[1].split("(")[0]) for ln in txt.splitlines() if "Exponent:" in ln)
    m = bytes.fromhex(mod if len(mod) % 2 == 0 else "0" + mod).lstrip(b"\0")
    e = exp.to_bytes((exp.bit_length() + 7) // 8, "big")
    return m, e


def secret_for(code, client_cert_pem, server_cert_der):
    cm, ce = _rsa_numbers(client_cert_pem)
    sm, se = _rsa_numbers(server_cert_der, der=True)
    h = hashlib.sha256(cm + ce + sm + se + bytes.fromhex(code[2:])).digest()
    return h


# ---------------- koppelen ----------------

def _pair_msg(field, inner):
    return _f_int(1, 2) + _f_int(2, 200) + _f_bytes(field, inner)


def _check(msg):
    status = (msg.get(2) or [0])[0]
    if status != 200:
        raise ValueError({144: "De tv gaf een fout", 145: "De tv weigerde de instellingen"}.get(status, f"Tv-status {status}"))
    return msg


_pending = {}          # tv-id -> open koppelverbinding (wacht op de code)
_plock = threading.Lock()


def pair_start(tv_id, host):
    """Begin koppelen: de tv toont daarna een code van 6 tekens."""
    with _plock:
        old = _pending.pop(tv_id, None)
    if old:
        old.close()
    try:
        c = Conn(host, PAIR_PORT)
    except OSError as e:
        raise ValueError(f"Kan de tv niet bereiken op {host}:{PAIR_PORT} ({e}). Staat hij aan en is "
                         f"'Android TV Remote Service' aanwezig?") from e
    try:
        c.send(_pair_msg(10, _f_bytes(1, "atvremote") + _f_bytes(2, "IPTVPi")))
        _check(c.recv())
        enc = _f_int(1, 3) + _f_int(2, 6)   # hexadecimaal, 6 tekens
        c.send(_pair_msg(20, _f_bytes(1, enc) + _f_int(3, 1)))
        _check(c.recv())
        c.send(_pair_msg(30, _f_bytes(1, enc) + _f_int(2, 1)))
        _check(c.recv())
    except Exception:
        c.close()
        raise
    c.sock.settimeout(30)
    with _plock:
        _pending[tv_id] = c
    return {"ok": True}


def pair_finish(tv_id, code):
    code = "".join(ch for ch in str(code or "").upper() if ch in "0123456789ABCDEF")
    if len(code) != 6:
        raise ValueError("De code heeft 6 tekens (cijfers en A-F)")
    with _plock:
        c = _pending.pop(tv_id, None)
    if not c:
        raise ValueError("Koppelen is verlopen; begin opnieuw")
    h = secret_for(code, CERT.read_bytes(), c.server_cert())
    if h[0] != int(code[:2], 16):
        with _plock:
            _pending[tv_id] = c          # code staat nog op de tv: opnieuw proberen mag
        raise ValueError("Die code klopt niet; kijk nog eens op de tv en probeer opnieuw")
    try:
        c.send(_pair_msg(40, _f_bytes(1, h)))
        _check(c.recv())
    finally:
        c.close()
    return {"ok": True}


# ---------------- bedienen ----------------

def _session(host, action, timeout=8):
    """Verbinden op 6466, de begroeting afhandelen, dan 'action(conn, is_on)' uitvoeren."""
    c = Conn(host, REMOTE_PORT, timeout=timeout)
    try:
        is_on = None
        configured = False
        features = 611   # PING|KEY|POWER|VOLUME|APP_LINK
        end = time.time() + timeout
        while time.time() < end and is_on is None:
            try:
                msg = c.recv()
            except socket.timeout:
                break
            if 1 in msg and not configured:          # begroeting: zelf ook configureren
                supported = (parse(msg[1][0]).get(1) or [features])[0]
                features = features & supported or features
                info = _f_int(3, 1) + _f_bytes(4, "1") + _f_bytes(5, "atvremote") + _f_bytes(6, "1.0.0")
                c.send(_f_bytes(1, _f_int(1, features) + _f_bytes(2, info)))
                configured = True
            elif 2 in msg:                           # 'set active'
                c.send(_f_bytes(2, _f_int(1, features)))
            elif 8 in msg:                           # ping -> pong
                val = (parse(msg[8][0]).get(1) or [0])[0]
                c.send(_f_bytes(9, _f_int(1, val)))
            elif 40 in msg:                          # aan/uit-status
                is_on = bool((parse(msg[40][0]).get(1) or [0])[0])
            elif 3 in msg:
                raise ValueError("De tv weigert de bediening; koppel opnieuw")
        return action(c, is_on)
    finally:
        c.close()


def _key(c, code):
    c.send(_f_bytes(10, _f_int(1, code) + _f_int(2, 3)))   # richting 3 = kort indrukken


def _launch(c, link):
    c.send(_f_bytes(90, _f_bytes(1, link)))


def power(host, on, launch_app=True):
    """Tv aan of uit zetten. Geeft True als de tv nu de gevraagde stand heeft."""
    def act(c, is_on):
        if is_on is None or is_on != on:
            _key(c, KEY_POWER)
            time.sleep(0.5)
        if on and launch_app:
            time.sleep(3 if is_on is False else 0.5)
            _launch(c, APP_LINK)
            time.sleep(0.5)
        return True
    return _session(host, act)


KEYS = {"vol_up": 24, "vol_down": 25, "mute": 164}


def key(host, code):
    """Eén toets van de afstandsbediening sturen (bijv. volume)."""
    return _session(host, lambda c, _on: (_key(c, code), time.sleep(0.3), True)[-1], timeout=5)


def launch_app(host):
    return _session(host, lambda c, _on: (_launch(c, APP_LINK), time.sleep(0.5), True)[-1])


# ---------------- tv's zoeken (mDNS) ----------------

def _dns_name(buf, i):
    """DNS-naam lezen (met compressie). Geeft (naam, positie na de naam)."""
    labels, jumped, end = [], False, None
    for _ in range(60):
        n = buf[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            if not jumped:
                end = i + 2
            i = ((n & 0x3F) << 8) | buf[i + 1]
            jumped = True
            continue
        labels.append(buf[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n
    return ".".join(labels), (end if jumped else i)


def parse_mdns(buf):
    """Namen van Android-tv's uit een mDNS-antwoord (PTR-records van _androidtvremote2._tcp)."""
    names = []
    try:
        qd, an, ns, ar = (int.from_bytes(buf[4 + 2 * k:6 + 2 * k], "big") for k in range(4))
        i = 12
        for _ in range(qd):
            _, i = _dns_name(buf, i)
            i += 4
        for _ in range(an + ns + ar):
            name, i = _dns_name(buf, i)
            rtype = int.from_bytes(buf[i:i + 2], "big")
            rdlen = int.from_bytes(buf[i + 8:i + 10], "big")
            rdata_at = i + 10
            if rtype == 12 and name.startswith("_androidtvremote2"):
                target, _ = _dns_name(buf, rdata_at)
                names.append(target.split("._androidtvremote2")[0])
            i = rdata_at + rdlen
    except (IndexError, ValueError):
        pass
    return names


def discover(timeout=2.5):
    """Android-tv's in het netwerk zoeken: [(ip, naam)]."""
    q = bytearray(12)
    q[5] = 1                                            # 1 vraag
    for part in ("_androidtvremote2", "_tcp", "local"):
        q += bytes([len(part)]) + part.encode()
    q += b"\0" + (12).to_bytes(2, "big") + (0x8001).to_bytes(2, "big")   # PTR, antwoord rechtstreeks
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.3)
        end = time.time() + timeout
        s.sendto(bytes(q), ("224.0.0.251", 5353))
        while time.time() < end:
            try:
                data, (ip, _port) = s.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            for name in parse_mdns(data) or [""]:
                if name or ip not in found:
                    found[ip] = name
    return [(ip, name) for ip, name in found.items()]


def reachable(host, port=REMOTE_PORT, timeout=2.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def is_paired():
    return CERT.exists()
