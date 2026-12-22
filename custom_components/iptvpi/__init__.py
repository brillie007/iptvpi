"""IPTVPi: tv's bedienen, zenders en films starten, gids en planning vanuit Home Assistant."""
from __future__ import annotations

from dataclasses import dataclass

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import IPTVPiApi, IPTVPiError
from .const import CONF_DEVICE_ID, CONF_TOKEN, DOMAIN
from .coordinator import IPTVPiCoordinator

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.SENSOR, Platform.BUTTON]


@dataclass
class IPTVPiData:
    api: IPTVPiApi
    coordinator: IPTVPiCoordinator


type IPTVPiConfigEntry = ConfigEntry[IPTVPiData]


async def async_setup_entry(hass: HomeAssistant, entry: IPTVPiConfigEntry) -> bool:
    api = IPTVPiApi(async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT], entry.data[CONF_TOKEN])
    coordinator = IPTVPiCoordinator(hass, api, entry.data[CONF_DEVICE_ID], entry.title)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = IPTVPiData(api, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IPTVPiConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _entries(hass: HomeAssistant) -> list[IPTVPiConfigEntry]:
    entries = [e for e in hass.config_entries.async_loaded_entries(DOMAIN)]
    if not entries:
        raise HomeAssistantError("Geen IPTVPi-server gekoppeld")
    return entries


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "refresh"):
        return

    async def refresh(call: ServiceCall) -> None:
        for e in _entries(hass):
            try:
                await e.runtime_data.api.post("/api/refresh", {"now": True})
            except IPTVPiError as err:
                raise HomeAssistantError(str(err)) from err

    async def cancel_schedule(call: ServiceCall) -> None:
        sid = call.data.get("schedule_id")
        for e in _entries(hass):
            data = e.runtime_data.coordinator.data or {}
            for s in data.get("schedules", []):
                if sid in (None, "", "all") or s["id"] == sid:
                    await e.runtime_data.api.post("/api/schedules/delete", {"id": s["id"]})
            await e.runtime_data.coordinator.async_request_refresh()

    async def guide(call: ServiceCall) -> dict:
        """Programma's van een zender (voor automatiseringen en scripts)."""
        e = _entries(hass)[0]
        try:
            it = await e.runtime_data.api.find_channel(call.data["channel"])
            progs = await e.runtime_data.api.get("/api/epg", id=it["id"], limit=call.data.get("limit", 10))
        except IPTVPiError as err:
            raise HomeAssistantError(str(err)) from err
        return {"channel": it["name"], "item_id": it["id"], "programs": [
            {"title": p.get("title"), "start": p["start"], "stop": p["stop"], "description": p.get("descr")} for p in progs]}

    hass.services.async_register(DOMAIN, "refresh", refresh)
    hass.services.async_register(DOMAIN, "cancel_schedule", cancel_schedule,
                                 schema=vol.Schema({vol.Optional("schedule_id"): cv.string}))
    hass.services.async_register(DOMAIN, "guide", guide, supports_response=SupportsResponse.ONLY,
                                 schema=vol.Schema({vol.Required("channel"): cv.string,
                                                    vol.Optional("limit", default=10): vol.All(int, vol.Range(1, 50))}))
