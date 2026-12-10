"""Kleine HTTP-helper op basis van urllib (geen externe pakketten nodig)."""
import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
import zlib

DEFAULT_UA = "Mozilla/5.0 (X11; Linux aarch64) IPTVPi/1.0"


class FetchError(Exception):
    pass


def fetch(url, headers=None, timeout=30, data=None, method=None) -> bytes:
    h = {"User-Agent": DEFAULT_UA, "Accept-Encoding": "gzip, deflate"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        if isinstance(data, (dict, list)):
            body = json.dumps(data).encode()
            h.setdefault("Content-Type", "application/json")
        elif isinstance(data, str):
            body = data.encode()
        else:
            body = data
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            enc = (resp.headers.get("Content-Encoding") or "").lower()
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code} bij {_safe(url)}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FetchError(f"Kan {_safe(url)} niet bereiken: {e}") from e
    if enc == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    elif enc == "deflate":
        raw = zlib.decompress(raw)
    return raw


def fetch_json(url, headers=None, timeout=30, data=None, method=None):
    raw = fetch(url, headers=headers, timeout=timeout, data=data, method=method)
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as e:
        raise FetchError(f"Geen geldige JSON van {_safe(url)}") from e


def fetch_text(url, headers=None, timeout=60) -> str:
    return fetch(url, headers=headers, timeout=timeout).decode("utf-8", errors="replace")


def _safe(url: str) -> str:
    """URL zonder wachtwoorden/querystring, voor in logs."""
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.hostname}{(':' + str(p.port)) if p.port else ''}{p.path}"
