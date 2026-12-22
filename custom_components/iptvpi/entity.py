"""Gedeelde basis: server-apparaat en tv-apparaten."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import IPTVPiCoordinator

TYPE_MODEL = {"pi": "Raspberry Pi", "android": "Android-tv", "windows": "Windows-pc"}


def server_device(coordinator: IPTVPiCoordinator) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, coordinator.device_id)}, name=coordinator.server_name,
                      manufacturer="IPTVPi", model="IPTVPi-server")


class IPTVPiEntity(CoordinatorEntity[IPTVPiCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, entry) -> None:
        super().__init__(entry.runtime_data.coordinator)
        self.api = entry.runtime_data.api


class IPTVPiTvEntity(IPTVPiEntity):
    def __init__(self, entry, tv_id: str) -> None:
        super().__init__(entry)
        self.tv_id = tv_id
        tv = self.tv or {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{self.coordinator.device_id}_{tv_id}")},
            name=tv.get("name") or tv_id, manufacturer="IPTVPi",
            model=tv.get("model") or TYPE_MODEL.get(tv.get("type"), "Tv"),
            sw_version=tv.get("app_version"), via_device=(DOMAIN, self.coordinator.device_id))

    @property
    def tv(self) -> dict | None:
        return ((self.coordinator.data or {}).get("tvs") or {}).get(self.tv_id)

    @property
    def available(self) -> bool:
        return super().available and self.tv is not None
