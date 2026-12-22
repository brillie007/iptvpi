"""Knop: zenderlijst en tv-gids nu opnieuw ophalen."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IPTVPiConfigEntry
from .api import IPTVPiError
from .entity import IPTVPiEntity, server_device


async def async_setup_entry(hass: HomeAssistant, entry: IPTVPiConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([RefreshButton(entry)])


class RefreshButton(IPTVPiEntity, ButtonEntity):
    _attr_translation_key = "refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, entry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{self.coordinator.device_id}_refresh"
        self._attr_device_info = server_device(self.coordinator)

    async def async_press(self) -> None:
        try:
            await self.api.post("/api/refresh", {"now": True})
        except IPTVPiError as e:
            raise HomeAssistantError(str(e)) from e
