"""Elke tv van IPTVPi (Pi, Android-tv, pc) als mediaspeler in Home Assistant."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import IPTVPiConfigEntry
from .api import IPTVPiError
from .entity import IPTVPiTvEntity

BROWSE_LIMIT = 500
KIND_TYPE = {"live": MediaType.CHANNEL, "movie": MediaType.MOVIE, "series": MediaType.EPISODE, "archive": MediaType.EPISODE}


async def async_setup_entry(hass: HomeAssistant, entry: IPTVPiConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = [tv_id for tv_id in (coordinator.data or {}).get("tvs", {}) if tv_id not in known]
        if new:
            known.update(new)
            async_add_entities(IPTVPiMediaPlayer(entry, tv_id) for tv_id in new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "play_channel", {vol.Required("channel"): cv.string, vol.Optional("from_start", default=False): cv.boolean},
        "async_play_channel")
    platform.async_register_entity_service(
        "schedule", {vol.Required("channel"): cv.string, vol.Optional("title"): cv.string, vol.Optional("at"): cv.string},
        "async_schedule")


class IPTVPiMediaPlayer(IPTVPiTvEntity, MediaPlayerEntity):
    _attr_name = None
    _attr_media_image_remotely_accessible = False

    def __init__(self, entry: IPTVPiConfigEntry, tv_id: str) -> None:
        super().__init__(entry, tv_id)
        self._attr_unique_id = f"{self.coordinator.device_id}_{tv_id}"

    # ---------- toestand ----------
    @property
    def _status(self) -> dict:
        return (self.tv or {}).get("status") or {}

    @property
    def state(self) -> MediaPlayerState | None:
        tv = self.tv
        if not tv or not tv.get("online") or tv.get("standby"):
            return MediaPlayerState.OFF
        st = self._status
        if st.get("playing"):
            if st.get("buffering"):
                return MediaPlayerState.BUFFERING
            return MediaPlayerState.PAUSED if st.get("paused") else MediaPlayerState.PLAYING
        return MediaPlayerState.IDLE

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        f = (MediaPlayerEntityFeature.PLAY_MEDIA | MediaPlayerEntityFeature.BROWSE_MEDIA | MediaPlayerEntityFeature.STOP
             | MediaPlayerEntityFeature.PLAY | MediaPlayerEntityFeature.PAUSE | MediaPlayerEntityFeature.VOLUME_SET
             | MediaPlayerEntityFeature.VOLUME_STEP | MediaPlayerEntityFeature.VOLUME_MUTE
             | MediaPlayerEntityFeature.NEXT_TRACK | MediaPlayerEntityFeature.PREVIOUS_TRACK)
        if (self.tv or {}).get("can_power"):
            f |= MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF
        if self._status.get("playing") and self._status.get("kind") != "live":
            f |= MediaPlayerEntityFeature.SEEK
        return f

    @property
    def _now(self) -> dict | None:
        epg = self._status.get("epg") or []
        t = dt_util.utcnow().timestamp()
        return next((p for p in epg if p.get("start", 0) <= t < p.get("stop", 0)), epg[0] if epg else None)

    @property
    def media_content_type(self) -> str | None:
        return KIND_TYPE.get(self._status.get("kind")) if self._status.get("playing") else None

    @property
    def media_content_id(self) -> str | None:
        return self._status.get("item_id") if self._status.get("playing") else None

    @property
    def media_title(self) -> str | None:
        st = self._status
        if not st.get("playing"):
            return None
        if st.get("kind") == "live" and self._now:
            return self._now.get("title") or st.get("title")
        return st.get("title")

    @property
    def media_channel(self) -> str | None:
        st = self._status
        return st.get("title") if st.get("playing") and st.get("kind") == "live" else None

    @property
    def media_series_title(self) -> str | None:
        st = self._status
        return st.get("title") if st.get("playing") and st.get("kind") in ("series", "archive") else None

    @property
    def media_image_url(self) -> str | None:
        return self._status.get("logo") if self._status.get("playing") else None

    @property
    def media_duration(self) -> float | None:
        st = self._status
        if st.get("kind") == "live" and self._now:
            return self._now["stop"] - self._now["start"]
        return st.get("duration") or None

    @property
    def media_position(self) -> float | None:
        st = self._status
        if not st.get("playing"):
            return None
        if st.get("kind") == "live" and self._now:
            return max(0, dt_util.utcnow().timestamp() - self._now["start"])
        return st.get("position")

    @property
    def media_position_updated_at(self) -> datetime | None:
        return self.coordinator.fetched_at if self._status.get("playing") else None

    @property
    def volume_level(self) -> float | None:
        v = self._status.get("volume")
        return None if v is None else max(0.0, min(float(v), 100.0)) / 100

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tv = self.tv or {}
        st = self._status
        epg = st.get("epg") or []
        nxt = epg[1] if len(epg) > 1 else None
        attrs = {"tv_id": self.tv_id, "tv_type": tv.get("type"), "ip": tv.get("ip"), "app_version": tv.get("app_version")}
        if st.get("playing"):
            attrs["item_id"] = st.get("item_id")
            if self._now:
                attrs["program_start"] = dt_util.utc_from_timestamp(self._now["start"]).isoformat()
                attrs["program_end"] = dt_util.utc_from_timestamp(self._now["stop"]).isoformat()
                attrs["program_description"] = self._now.get("descr")
            if nxt:
                attrs["next_program"] = nxt.get("title")
                attrs["next_program_start"] = dt_util.utc_from_timestamp(nxt["start"]).isoformat()
            if st.get("archive_days"):
                attrs["catchup_days"] = st["archive_days"]
        if st.get("error"):
            attrs["error"] = st["error"]
        return attrs

    # ---------- bediening ----------
    async def _control(self, action: str, value: Any = None) -> None:
        await self._call("/api/tvs/control", {"id": self.tv_id, "action": action, "value": value})

    async def _call(self, path: str, body: dict) -> Any:
        try:
            res = await self.api.post(path, body)
        except IPTVPiError as e:
            raise HomeAssistantError(str(e)) from e
        await self.coordinator.async_request_refresh()
        return res

    async def async_turn_on(self) -> None:
        await self._call("/api/tvs/power", {"id": self.tv_id, "on": True})

    async def async_turn_off(self) -> None:
        await self._call("/api/tvs/power", {"id": self.tv_id, "on": False})

    async def async_media_stop(self) -> None:
        await self._control("stop")

    async def async_media_play(self) -> None:
        await self._control("set_pause", False)

    async def async_media_pause(self) -> None:
        await self._control("set_pause", True)

    async def async_media_next_track(self) -> None:
        await self._control("zap_next")

    async def async_media_previous_track(self) -> None:
        await self._control("zap_prev")

    async def async_media_seek(self, position: float) -> None:
        await self._control("seek", float(position))

    async def async_set_volume_level(self, volume: float) -> None:
        await self._control("volume", round(volume * 100))

    async def async_volume_up(self) -> None:
        await self._control("vol_up")

    async def async_volume_down(self) -> None:
        await self._control("vol_down")

    async def async_mute_volume(self, mute: bool) -> None:
        await self._control("mute")

    async def _play(self, item_id: str, episode: dict | None = None, resume: bool = True, archive: dict | None = None) -> None:
        body: dict[str, Any] = {"targets": [self.tv_id], "item_id": item_id, "episode": episode, "resume": resume}
        if archive:
            body["archive"] = archive
        await self._call("/api/tvs/play", body)

    async def async_play_media(self, media_type: str, media_id: str, **kwargs: Any) -> None:
        try:
            if media_id.startswith("ep|"):
                _, sid, s_i, e_i = media_id.split("|", 3)
                info = await self.api.get("/api/series", id=sid)
                ep = info["seasons"][int(s_i)]["episodes"][int(e_i)]
                await self._play(sid, ep)
                return
            if media_id.startswith("item|"):
                media_id = media_id[5:]
            if media_id.count(":") < 2:      # geen item-id: zendernaam
                media_id = (await self.api.find_channel(media_id))["id"]
        except (IPTVPiError, KeyError, IndexError, ValueError) as e:
            raise HomeAssistantError(f"Kan dit niet afspelen: {e}") from e
        await self._play(media_id)

    async def async_play_channel(self, channel: str, from_start: bool = False) -> None:
        """Service iptvpi.play_channel: zender op naam starten, eventueel vanaf het begin van het programma."""
        try:
            it = await self.api.find_channel(channel)
            if from_start:
                arc = await self.api.get("/api/archive", id=it["id"])
                cur = next((p for p in arc.get("programs", []) if p.get("now")), None)
                if not cur:
                    raise IPTVPiError(f"{it['name']} heeft geen terugkijken voor het huidige programma")
                await self._play(it["id"], None, False, cur)
                return
        except IPTVPiError as e:
            raise HomeAssistantError(str(e)) from e
        await self._play(it["id"])

    async def async_schedule(self, channel: str, title: str | None = None, at: str | None = None) -> None:
        """Service iptvpi.schedule: overschakelen plannen naar een programma (titel, tijdstip, of het volgende)."""
        try:
            it = await self.api.find_channel(channel)
            progs = await self.api.get("/api/epg", id=it["id"], limit=50)
        except IPTVPiError as e:
            raise HomeAssistantError(str(e)) from e
        now = dt_util.utcnow().timestamp()
        upcoming = [p for p in progs if p["start"] > now - 60]
        prog = None
        if title:
            prog = next((p for p in upcoming if title.lower() in (p.get("title") or "").lower()), None)
        elif at:
            when = _parse_at(at)
            prog = next((p for p in upcoming if p["start"] <= when < p["stop"]), None) or \
                next((p for p in upcoming if p["start"] >= when), None)
        else:
            prog = next((p for p in upcoming if p["start"] > now), None)
        if not prog:
            raise HomeAssistantError(f"Geen passend programma gevonden op {it['name']}")
        await self._call("/api/schedules", {"item_id": it["id"], "start": prog["start"], "stop": prog["stop"],
                                            "title": prog.get("title"), "targets": [self.tv_id]})

    # ---------- mediabrowser ----------
    async def async_browse_media(self, media_content_type: str | None = None, media_content_id: str | None = None) -> BrowseMedia:
        try:
            return await self._browse(media_content_id or "root")
        except IPTVPiError as e:
            raise BrowseError(str(e)) from e

    async def _browse(self, mid: str) -> BrowseMedia:
        if mid == "root":
            kids = [_dir("live", "Live tv", MediaClass.CHANNEL), _dir("fav", "Favorieten", MediaClass.DIRECTORY),
                    _dir("movie", "Films", MediaClass.MOVIE), _dir("series", "Series", MediaClass.TV_SHOW)]
            return _dir("root", "IPTVPi", MediaClass.DIRECTORY, kids)
        if mid in ("live", "movie", "series"):
            cats = await self.api.get("/api/categories", kind=mid)
            kids = [_dir(f"cat|{mid}|{c['id']}", c["name"], MediaClass.DIRECTORY) for c in cats]
            return _dir(mid, {"live": "Live tv", "movie": "Films", "series": "Series"}[mid], MediaClass.DIRECTORY, kids)
        if mid.startswith("cat|"):
            _, kind, cat = mid.split("|", 2)
            rows = await self.api.get("/api/items", kind=kind, category=cat, limit=BROWSE_LIMIT)
            return _dir(mid, "Categorie", MediaClass.DIRECTORY, [_item(r) for r in rows])
        if mid == "fav":
            rows = await self.api.get("/api/items", kind="favorites", limit=BROWSE_LIMIT)
            return _dir(mid, "Favorieten", MediaClass.DIRECTORY, [_item(r) for r in rows])
        if mid.startswith("series|"):
            sid = mid.split("|", 1)[1]
            info = await self.api.get("/api/series", id=sid)
            kids = [_dir(f"season|{sid}|{i}", s.get("name") or f"Seizoen {i + 1}", MediaClass.SEASON, thumb=info.get("logo"))
                    for i, s in enumerate(info.get("seasons", []))]
            return _dir(mid, info.get("name") or "Serie", MediaClass.TV_SHOW, kids, thumb=info.get("logo"))
        if mid.startswith("season|"):
            _, sid, s_i = mid.split("|", 2)
            info = await self.api.get("/api/series", id=sid)
            season = info["seasons"][int(s_i)]
            kids = [BrowseMedia(media_class=MediaClass.EPISODE, media_content_id=f"ep|{sid}|{s_i}|{e_i}",
                                media_content_type=MediaType.EPISODE, title=e.get("name") or f"Aflevering {e_i + 1}",
                                can_play=True, can_expand=False, thumbnail=info.get("logo"))
                    for e_i, e in enumerate(season.get("episodes", []))]
            return _dir(mid, season.get("name") or "Seizoen", MediaClass.SEASON, kids)
        raise BrowseError(f"Onbekend: {mid}")


def _dir(mid: str, title: str, cls: MediaClass, children: list | None = None, thumb: str | None = None) -> BrowseMedia:
    return BrowseMedia(media_class=cls, media_content_id=mid, media_content_type="iptvpi", title=title,
                       can_play=False, can_expand=True, children=children, children_media_class=None, thumbnail=thumb)


def _item(r: dict) -> BrowseMedia:
    if r.get("kind") == "series":
        return _dir(f"series|{r['id']}", r["name"], MediaClass.TV_SHOW, thumb=r.get("logo"))
    now = r.get("now") or {}
    title = f"{r['name']} – {now['title']}" if r.get("kind") == "live" and now.get("title") else r["name"]
    return BrowseMedia(media_class=MediaClass.CHANNEL if r.get("kind") == "live" else MediaClass.MOVIE,
                       media_content_id=f"item|{r['id']}", media_content_type=KIND_TYPE.get(r.get("kind"), MediaType.VIDEO),
                       title=title, can_play=True, can_expand=False, thumbnail=r.get("logo"))


def _parse_at(at: str) -> float:
    """'20:30', '2026-12-24 20:30' of ISO-tijd -> unix-tijd (lokale tijd van Home Assistant)."""
    at = at.strip()
    t = dt_util.parse_time(at) if len(at) <= 8 else None
    if t:
        now = dt_util.now()
        d = now.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)
        if d.timestamp() < now.timestamp() - 3600:
            d = d + timedelta(days=1)
        return d.timestamp()
    d = dt_util.parse_datetime(at)
    if not d:
        raise HomeAssistantError(f"Onbekend tijdstip: {at} (gebruik bijv. 20:30 of 2026-12-24 20:30)")
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt_util.get_default_time_zone())
    return d.timestamp()
