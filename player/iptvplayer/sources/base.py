"""Gemeenschappelijke interface voor alle bronnen."""


class Source:
    """Een playlist of portaal van de gebruiker.

    cfg komt uit het portaal (of sources.json):
      {id, type: m3u|xtream|stalker, name, url, username, password, mac, epg_url}
    """

    type = "base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.id = str(cfg["id"])
        self.name = cfg.get("name") or self.type

    # Moet een lijst categorieën en items teruggeven.
    # categorie: {ext_id, kind, name, loaded}
    # item: {ext_id, kind, cat, name, logo, number, epg_id, ref, extra}
    def sync(self):
        raise NotImplementedError

    def load_category(self, kind: str, cat_ext_id: str):
        """Items van één categorie ophalen (alleen nodig voor lazy bronnen)."""
        return []

    def resolve(self, item: dict, episode: dict | None = None) -> dict:
        """Geeft {url, headers, subtitles:[url], user_agent} terug om af te spelen."""
        raise NotImplementedError

    def series_info(self, item: dict) -> dict:
        return {"seasons": []}

    def details(self, item: dict) -> dict:
        """Omschrijving en gegevens van een film/serie: plot, rating, year, genre, duration,
        director, cast, country, backdrop. Standaard alleen wat al in de lijst zat."""
        return {}

    def epg_urls(self) -> list:
        url = self.cfg.get("epg_url")
        return [url] if url else []

    def archive_epg(self, item: dict):
        """Terug te kijken programma's (alleen bronnen die dat kunnen, zoals Xtream)."""
        return []

    def short_epg(self, item: dict):
        """Voor bronnen zonder XMLTV (Stalker): actuele programma's op aanvraag."""
        return None
