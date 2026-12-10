"""Nep-IPTV-provider om de player zonder echte abonnementen te testen.

Biedt: /playlist.m3u, Xtream (/player_api.php, /xmltv.php) en een
Stalker/MAG-portaal (/c/ -> /portal.php). Start: python3 mock_provider.py 9100
"""
import json
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9100
BASE = f"http://127.0.0.1:{PORT}"
VALID_MAC = "00:1A:79:12:34:56"
CHANNELS = [(1, "NPO 1", "npo1.nl", "1"), (2, "NPO 2", "npo2.nl", "1"), (3, "RTL 4", "rtl4.nl", "1"),
            (4, "Ziggo Sport", "ziggosport.nl", "2"), (5, "ESPN", "espn.nl", "2")]


def xmltv():
    now = int(time.time()) // 3600 * 3600
    out = ['<?xml version="1.0" encoding="UTF-8"?><tv>']
    for _, name, eid, _ in CHANNELS:
        out.append(f'<channel id="{eid}"><display-name>{name}</display-name></channel>')
        for h in range(-1, 6):
            s = datetime.fromtimestamp(now + h * 3600, timezone.utc).strftime("%Y%m%d%H%M%S +0000")
            e = datetime.fromtimestamp(now + (h + 1) * 3600, timezone.utc).strftime("%Y%m%d%H%M%S +0000")
            out.append(f'<programme start="{s}" stop="{e}" channel="{eid}"><title>{name} programma {h + 2}</title>'
                       f'<desc>Beschrijving van uitzending {h + 2}</desc></programme>')
    out.append("</tv>")
    return "\n".join(out)


def m3u():
    lines = [f'#EXTM3U url-tvg="{BASE}/xmltv.php"']
    for num, name, eid, cat in CHANNELS:
        g = "Nederland" if cat == "1" else "Sport"
        lines.append(f'#EXTINF:-1 tvg-id="{eid}" tvg-chno="{num}" tvg-logo="{BASE}/logo/{num}.png" group-title="{g}",{name}')
        lines.append(f"{BASE}/live/m3u/{num}.ts")
    lines.append('#EXTINF:-1 tvg-logo="" group-title="Films NL",De Film (2024)')
    lines.append(f"{BASE}/movie/x/y/77.mkv")
    return "\n".join(lines)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json"):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        p = u.path
        if p == "/playlist.m3u":
            return self.send(m3u(), "audio/x-mpegurl")
        if p == "/xmltv.php":
            return self.send(xmltv(), "application/xml")
        if p == "/player_api.php":
            return self.xtream(q)
        if p in ("/portal.php", "/stalker_portal/server/load.php"):
            return self.stalker(q)
        if p.startswith(("/live/", "/movie/", "/series/", "/play/")):
            return self.send(b"\x47" * 188, "video/mp2t")
        self.send_response(404)
        self.end_headers()

    def xtream(self, q):
        if q.get("username") != "jan" or q.get("password") != "geheim":
            return self.send({"user_info": {"auth": 0}})
        a = q.get("action")
        if not a:
            return self.send({"user_info": {"auth": 1, "status": "Active"}, "server_info": {}})
        if a == "get_live_categories":
            return self.send([{"category_id": "1", "category_name": "NL"}, {"category_id": "2", "category_name": "Sport"}])
        if a == "get_live_streams":
            return self.send([{"num": n, "name": nm, "stream_id": 100 + n, "epg_channel_id": e, "category_id": c,
                               "stream_icon": ""} for n, nm, e, c in CHANNELS])
        if a == "get_vod_categories":
            return self.send([{"category_id": "10", "category_name": "Films NL"}])
        if a == "get_vod_streams":
            return self.send([{"name": "Testfilm", "stream_id": 500, "category_id": "10",
                               "container_extension": "mkv", "rating": "7.1"}])
        if a == "get_vod_info":
            return self.send({"info": {"subtitles": [f"{BASE}/subs/500.nl.srt"]},
                              "movie_data": {"container_extension": "mkv"}})
        if a == "get_series_categories":
            return self.send([{"category_id": "20", "category_name": "Series"}])
        if a == "get_series":
            return self.send([{"name": "Testserie", "series_id": 900, "category_id": "20", "cover": ""}])
        if a == "get_series_info":
            return self.send({"info": {"plot": "Een serie"}, "episodes": {
                "1": [{"id": "9001", "episode_num": 1, "title": "Pilot", "container_extension": "mkv", "info": {}},
                      {"id": "9002", "episode_num": 2, "title": "Twee", "container_extension": "mkv", "info": {}}]}})
        return self.send([])

    def stalker(self, q):
        cookie = self.headers.get("Cookie", "")
        if urllib.parse.quote(VALID_MAC) not in cookie and VALID_MAC not in cookie:
            return self.send({"js": {"status": 2}})
        if "MAG" not in self.headers.get("User-Agent", ""):
            return self.send({"js": []})
        a, t = q.get("action"), q.get("type")
        if a == "handshake":
            return self.send({"js": {"token": "TOKEN123"}})
        if self.headers.get("Authorization") != "Bearer TOKEN123":
            return self.send({"js": []})
        if a == "get_profile":
            return self.send({"js": {"id": 1, "status": 0}})
        if t == "itv" and a == "get_genres":
            return self.send({"js": [{"id": "*", "title": "Alles"}, {"id": "1", "title": "NL"},
                                     {"id": "2", "title": "Sport"}]})
        if t == "itv" and a == "get_all_channels":
            return self.send({"js": {"data": [{"id": str(n), "name": nm, "number": str(n), "xmltv_id": e,
                                               "tv_genre_id": c, "cmd": f"ffmpeg http://localhost/ch/{n}_",
                                               "use_http_tmp_link": "1"} for n, nm, e, c in CHANNELS]}})
        if a == "create_link":
            return self.send({"js": {"cmd": f"ffmpeg {BASE}/play/{t}/{urllib.parse.quote(q.get('cmd', ''))}?s={q.get('series', '')}"}})
        if a == "get_short_epg":
            now = int(time.time())
            return self.send({"js": [{"name": "Journaal", "start_timestamp": now - 600, "stop_timestamp": now + 1200}]})
        if a == "get_categories":
            return self.send({"js": [{"id": "*", "title": "Alles"}, {"id": "5", "title": "Actie"}]})
        if a == "get_ordered_list":
            if q.get("movie_id"):
                return self.send({"js": {"data": [{"id": "s1", "name": "Seizoen 1", "series": [1, 2, 3],
                                                   "cmd": "/media/serie1.mpg"}]}})
            page = int(q.get("p", 1))
            data = [{"id": f"{page}{i}", "name": f"Film {page}-{i}", "cmd": f"/media/{page}{i}.mpg",
                     "is_series": "1" if i == 0 else "0"} for i in range(3)]
            return self.send({"js": {"data": data, "total_items": 6, "max_page_items": 3}})
        return self.send({"js": []})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
