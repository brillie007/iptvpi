"""Haalt elke paar seconden de tv's, de planning en de verversstatus op."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import IPTVPiApi, IPTVPiAuthError, IPTVPiError
from .const import DOMAIN, SCAN_SECONDS

_LOGGER = logging.getLogger(__name__)


class IPTVPiCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, api: IPTVPiApi, device_id: str, name: str) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=SCAN_SECONDS))
        self.api = api
        self.device_id = device_id
        self.server_name = name
        self.fetched_at = dt_util.utcnow()

    async def _async_update_data(self) -> dict:
        try:
            tvs = await self.api.get("/api/tvs")
            schedules = await self.api.get("/api/schedules")
            try:
                refresh = await self.api.get("/api/refresh")
            except IPTVPiError:
                refresh = {}
        except IPTVPiAuthError as e:
            raise ConfigEntryAuthFailed(str(e)) from e
        except IPTVPiError as e:
            raise UpdateFailed(str(e)) from e
        self.fetched_at = dt_util.utcnow()
        return {"tvs": {t["id"]: t for t in tvs}, "schedules": schedules, "refresh": refresh}
