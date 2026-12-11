"""Start de IPTV-player: python3 -m iptvplayer"""
import logging
import threading
import time

from . import catalog, config, portal, server


def _refresher():
    # Bij het opstarten en daarna periodiek bronnen/EPG verversen
    while True:
        try:
            catalog.sync_all()
        except Exception:  # noqa: BLE001
            logging.exception("Sync mislukt")
        time.sleep(1800)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    state = config.load_state()
    logging.info("Device ID %s, sleutel %s, portaal %s", state["device_id"], state["device_key"],
                 config.PORTAL_URL or "(geen, lokale sources.json)")
    if config.PORTAL_URL:
        portal.start()
    threading.Thread(target=_refresher, daemon=True).start()
    server.serve()


if __name__ == "__main__":
    main()
