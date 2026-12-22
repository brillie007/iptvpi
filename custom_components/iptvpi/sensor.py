"""Sensoren: wat er nu op elke tv is, geplande overschakelingen en wanneer de lijst/gids is opgehaald."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import IPTVPiConfigEntry
from .entity import IPTVPiEntity, IPTVPiTvEntity, server_device


async def async_setup_entry(hass: HomeAssistant, entry: IPTVPiConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities([ScheduleSensor(entry), RefreshSensor(entry, "last_sources", "channels_updated"),
                        RefreshSensor(entry, "last_epg", "guide_updated")])
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [t for t in (coordinator.data or {}).get("tvs", {}) if t not in known]
        if new:
            known.update(new)
            async_add_entities(NowSensor(entry, t) for t in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class NowSensor(IPTVPiTvEntity, SensorEntity):
    """Wat er nu speelt: programma bij live tv, anders de titel."""
    _attr_translation_key = "now_playing"
    _attr_icon = "mdi:television-guide"

    def __init__(self, entry, tv_id: str) -> None:
        super().__init__(entry, tv_id)
        self._attr_unique_id = f"{self.coordinator.device_id}_{tv_id}_now"

    @property
    def _st(self) -> dict:
        return (self.tv or {}).get("status") or {}

    @property
    def native_value(self) -> str | None:
        st = self._st
        if not st.get("playing"):
            return "Niets"
        epg = st.get("epg") or []
        if st.get("kind") == "live" and epg:
            return (epg[0].get("title") or st.get("title") or "")[:250]
        return (st.get("title") or "")[:250]

    @property
    def extra_state_attributes(self) -> dict:
        st = self._st
        if not st.get("playing"):
            return {}
        epg = st.get("epg") or []
        out = {"channel": st.get("title") if st.get("kind") == "live" else None, "kind": st.get("kind"), "item_id": st.get("item_id")}
        if epg:
            out.update({"start": dt_util.utc_from_timestamp(epg[0]["start"]).isoformat(),
                        "end": dt_util.utc_from_timestamp(epg[0]["stop"]).isoformat(), "description": epg[0].get("descr")})
        if len(epg) > 1:
            out.update({"next": epg[1].get("title"), "next_start": dt_util.utc_from_timestamp(epg[1]["start"]).isoformat()})
        return out


class ScheduleSensor(IPTVPiEntity, SensorEntity):
    """Aantal geplande overschakelingen; de lijst staat in de attributen."""
    _attr_translation_key = "schedules"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, entry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{self.coordinator.device_id}_schedules"
        self._attr_device_info = server_device(self.coordinator)

    @property
    def native_value(self) -> int:
        return len((self.coordinator.data or {}).get("schedules") or [])

    @property
    def extra_state_attributes(self) -> dict:
        tvs = (self.coordinator.data or {}).get("tvs") or {}
        return {"schedules": [{
            "id": s["id"], "title": s.get("title"), "channel": s.get("channel"),
            "start": dt_util.utc_from_timestamp(s["start"]).isoformat(),
            "tvs": [tvs.get(t, {}).get("name", t) for t in s.get("targets", [])]} for s in (self.coordinator.data or {}).get("schedules") or []]}


class RefreshSensor(IPTVPiEntity, SensorEntity):
    """Wanneer de zenderlijst / tv-gids voor het laatst is opgehaald."""
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry, key: str, tkey: str) -> None:
        super().__init__(entry)
        self._key = key
        self._attr_translation_key = tkey
        self._attr_unique_id = f"{self.coordinator.device_id}_{tkey}"
        self._attr_device_info = server_device(self.coordinator)

    @property
    def native_value(self):
        v = ((self.coordinator.data or {}).get("refresh") or {}).get(self._key)
        return dt_util.utc_from_timestamp(v) if v else None
