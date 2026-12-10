from .m3u import M3USource
from .stalker import StalkerSource
from .xtream import XtreamSource

TYPES = {"m3u": M3USource, "xtream": XtreamSource, "stalker": StalkerSource, "mag": StalkerSource}


def make_source(cfg: dict):
    cls = TYPES.get((cfg.get("type") or "m3u").lower())
    if not cls:
        raise ValueError(f"Onbekend brontype: {cfg.get('type')}")
    return cls(cfg)
