"""Kleine client voor de IPTVPi-server (poort 8091, dezelfde API als de webinterface)."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp


class IPTVPiError(Exception):
    """Fout van of verbinding met de IPTVPi-server."""


class IPTVPiAuthError(IPTVPiError):
    """Koppelcode onjuist of koppeling vervallen."""


class IPTVPiApi:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, token: str | None = None) -> None:
        self._session = session
        self.base = f"http://{host}:{port}"
        self.token = token

    def _headers(self, post: bool = False) -> dict[str, str]:
        h = {}
        if self.token:
            h["Cookie"] = f"iptv_remote={self.token}"
        if post:
            h["X-IPTV-Remote"] = "1"
            h["Content-Type"] = "application/json"
        return h

    async def _request(self, method: str, path: str, *, params: dict | None = None, body: Any = None, timeout: float = 15):
        try:
            async with self._session.request(
                method, self.base + path, params=params, json=body if method == "POST" else None,
                headers=self._headers(method == "POST"), timeout=aiohttp.ClientTimeout(total=timeout),
            ) as r:
                try:
                    data = await r.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    data = {}
                if r.status in (401, 403):
                    raise IPTVPiAuthError((data or {}).get("error") or "Niet gekoppeld")
                if r.status >= 400:
                    raise IPTVPiError((data or {}).get("error") or f"Fout {r.status}")
                return data, r
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise IPTVPiError(f"Geen verbinding met {self.base}: {e}") from e

    async def login(self, key: str) -> str:
        """Koppelen met de 6-cijferige sleutel; geeft het blijvende koppel-token terug."""
        data, r = await self._request("POST", "/api/remote/login", body={"key": key})
        morsel = r.cookies.get("iptv_remote")
        if not morsel or not morsel.value:
            raise IPTVPiError("De server gaf geen koppeling terug")
        self.token = morsel.value
        return self.token

    async def whoami(self) -> dict:
        data, _ = await self._request("GET", "/api/remote/whoami")
        return data

    async def get(self, path: str, **params) -> Any:
        data, _ = await self._request("GET", path, params={k: str(v) for k, v in params.items() if v is not None})
        return data

    async def post(self, path: str, body: dict | None = None) -> Any:
        data, _ = await self._request("POST", path, body=body or {})
        return data

    # ---- handige functies ----
    async def find_channel(self, channel: str) -> dict:
        """Zender zoeken op id of naam (exact eerst, anders de eerste die erop lijkt)."""
        if channel.count(":") >= 2:   # al een item-id (bron:live:123)
            it = await self.get("/api/item", id=channel)
            if it:
                return it
        rows = await self.get("/api/items", kind="live", q=channel, limit=50)
        if not rows:
            raise IPTVPiError(f"Zender '{channel}' niet gevonden")
        want = channel.strip().lower()
        for r in rows:
            if r["name"].strip().lower() == want:
                return r
        return rows[0]
