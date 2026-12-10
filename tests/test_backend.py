"""Test de backend tegen de nep-provider. Start: python3 tests/test_backend.py"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp()
os.environ["IPTV_DATA_DIR"] = tmp
os.environ["IPTV_MPV_BIN"] = "mpv-bestaat-niet"  # testmodus
sys.path.insert(0, str(ROOT / "player"))

mock = subprocess.Popen([sys.executable, str(ROOT / "tests/mock_provider.py"), "9100"])
time.sleep(0.8)
B = "http://127.0.0.1:9100"
Path(tmp, "sources.json").write_text(json.dumps([
    {"id": "m", "type": "m3u", "name": "M3U", "url": f"{B}/playlist.m3u"},
    {"id": "x", "type": "xtream", "name": "Xtream", "url": B, "username": "jan", "password": "geheim"},
    {"id": "s", "type": "stalker", "name": "MAG", "url": f"{B}/c/", "mac": "00:1A:79:12:34:56"},
]))

from iptvplayer import catalog, player  # noqa: E402

ok = True


def check(cond, msg):
    global ok
    print(("OK   " if cond else "FOUT ") + msg)
    ok = ok and cond


try:
    catalog.sync_all(force=True)
    check(not catalog.status["errors"], f"sync zonder fouten {catalog.status['errors']}")
    live = catalog.categories("live")
    check(len(live) == 6, f"6 live-categorieën (3 bronnen x 2): {len(live)}")
    m_items = catalog.items(kind="live", category="m:live:" + [c for c in live if c["source_id"] == "m"][0]["id"].split(":")[2])
    check(len(m_items) == 3 and m_items[0]["name"] == "NPO 1", "M3U NL-zenders op volgorde")
    check(m_items[0]["now"] is not None, "EPG 'nu' bij NPO 1")
    movies = catalog.categories("movie")
    check(any(c["source_id"] == "m" for c in movies), "M3U-film herkend als film")
    stalker_vod = [c for c in movies if c["source_id"] == "s"][0]
    check(stalker_vod["loaded"] == 0, "Stalker VOD laadt pas bij openen")
    sv = catalog.items(category=stalker_vod["id"])
    check(len(sv) == 6, f"Stalker VOD 2 pagina's = 6 items: {len(sv)}")
    check(any(i["kind"] == "series" for i in sv), "Stalker serie herkend")

    p = player.Player()
    xlive = catalog.items(kind="live", q="RTL")
    xl = [i for i in xlive if i["id"].startswith("x:")][0]
    p.play(xl["id"])
    check(p.last_args[-1].endswith("/live/jan/geheim/103.ts"), "Xtream live-URL")
    check("--slang=nl,nld,dut,dutch,nederlands,en,eng,english" in p.last_args, "ondertitel-taalvoorkeur")
    sl = [i for i in catalog.items(kind="live", q="NPO 2") if i["id"].startswith("s:")][0]
    p.stop()
    p.play(sl["id"])
    check("/play/itv/" in p.last_args[-1] and any(a.startswith("--user-agent=Mozilla/5.0 (QtEmbedded") for a in p.last_args),
          "Stalker create_link + MAG user-agent")
    xm = [i for i in catalog.items(kind="movie") if i["id"].startswith("x:")][0]
    p.stop()
    p.play(xm["id"])
    check(any(a == f"--sub-file={B}/subs/500.nl.srt" for a in p.last_args), "externe ondertitel bij Xtream-film")
    xs = [i for i in catalog.items(kind="series") if i["id"].startswith("x:")][0]
    info = catalog.series_info(xs["id"])
    check(len(info["seasons"]) == 1 and len(info["seasons"][0]["episodes"]) == 2, "Xtream serie-info")
    p.stop()
    p.play(xs["id"], info["seasons"][0]["episodes"][1])
    check(p.last_args[-1].endswith("/series/jan/geheim/9002.mkv"), "Xtream aflevering-URL")
    ss = [i for i in sv if i["kind"] == "series"][0]
    sinfo = catalog.series_info(ss["id"])
    check(len(sinfo["seasons"][0]["episodes"]) == 3, "Stalker seizoen met 3 afleveringen")
    nb = catalog.neighbour(m_items[0]["id"], 1)
    check(nb and nb["name"] == "NPO 2", "zappen naar volgende zender")
    check(catalog.toggle_favorite(m_items[0]["id"]) is True, "favoriet toevoegen")
    check(len(catalog.items(kind="favorites")) == 1, "favorietenlijst")
    check(len(catalog.item_epg(sl["id"])) >= 1, "EPG voor Stalker-zender")
finally:
    mock.terminate()

print("\nALLES OK" if ok else "\nER ZIJN FOUTEN")
sys.exit(0 if ok else 1)
