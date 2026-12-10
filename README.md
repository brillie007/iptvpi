# IPTVPi: IPTV-player voor de Raspberry Pi 5

Een IPTV-player in DONtv-stijl voor de Raspberry Pi 5 aan een (LG-)tv, met een webportaal
waarop je per apparaat je playlists beheert.

- **Bronnen:** M3U/M3U8, Xtream Codes, MAG/Stalker-portaal (URL + MAC)
- **Live TV** met categorieën, gids (EPG), zappen met CH+/– of ↑/↓, zendernummer intoetsen
- **Films en series** met seizoenen en afleveringen, verder kijken waar je was gebleven
- **Ondertitels:** ingebouwde sporen (MKV), externe .srt als de provider die meestuurt,
  voorkeurstaal, aan/uit, grootte. Wisselen met de **rode knop**, audiospoor met de **groene**
- **Favorieten** (gele knop), **zoeken** met een schermtoetsenbord
- **LG-afstandsbediening** via HDMI-CEC (SimpLink), geen extra afstandsbediening nodig
- **Portaal:** inloggen met Device ID + sleutel van de tv, max. 4 playlists per apparaat
- **Bediening vanaf de pc:** open `http://<ip-van-de-pi>:8091` in Edge of Chrome (het adres staat
  op de tv onder Instellingen), koppel met de sleutel en kies films, series of zenders met de muis.
  In Edge: menu **⋯ → Apps → Deze site installeren als app** voor een eigen Windows-app.
  Alleen in je thuisnetwerk; uitzetten met `PC_BEDIENING=uit` in `iptv-config.txt`

> De app levert zelf geen zenders of content; gebruikers voegen hun eigen playlists toe.

## Hoe het werkt

```
[Webportaal]  <--- elke minuut config ophalen ---  [Pi 5]
 Device ID + sleutel                                 Python-backend (catalogus, EPG, bronnen)
 playlists, ondertitels                              Chromium kiosk = tv-interface
                                                     mpv = afspelen (boven de interface)
                                                     cec_bridge = LG-afstandsbediening
```

Alles draait op **standaard-Python 3** zonder extra pakketten via pip. Zowel de player als het portaal.

## Kant-en-klaar image (aanbevolen)

1. Download `iptvpi-<versie>…img.xz` uit de **Releases** van de GitHub-repository.
2. Open **Raspberry Pi Imager** → *Kies OS* → helemaal onderaan **Use custom** → kies het bestand.
   Kies je SD-kaart en klik op *Schrijven*. Sla de vraag over OS-aanpassingen over ("Nee").
3. **Wifi nodig?** Haal de SD-kaart eruit en steek hem er weer in. In Windows verschijnt de schijf
   **bootfs**. Open daar `iptv-config.txt` met Kladblok, vul `WIFI_SSID` en `WIFI_PASSWORD` in
   en sla op. Met een netwerkkabel hoeft dit niet.
4. SD-kaart in de Pi, Pi met HDMI0 aan de tv, stroom erop. Na ongeveer een minuut staat
   het welkomstscherm met Device ID en sleutel op de tv.

Wat het image zelf regelt:
- **Updates op afstand:** elke nacht (rond 04:00, en 10 minuten na het opstarten) kijkt de Pi of er
  een nieuwere versie op GitHub staat. Als iemand op dat moment kijkt, wacht hij. Start een nieuwe versie
  niet goed, dan zet hij automatisch de vorige terug. Uitzetten kan met `UPDATES=uit`.
- **Zelfherstel:** hangt de app, dan wordt hij herstart. Blijft hij hangen, dan herstart de Pi. Na
  netwerkuitval wordt het netwerk opnieuw opgestart. Een hardware-watchdog vangt een vastgelopen Pi op.
- **Beveiligingsupdates** van het besturingssysteem via unattended-upgrades.
- **SSH** staat uit; zet `SSH=aan` in `iptv-config.txt` en log in als `beheer`.

### Een nieuwe versie uitbrengen (voor jou als beheerder)

```bash
git tag v0.2.1 && git push --tags
```
GitHub bouwt dan in 30 tot 60 minuten een nieuw image en zet het als release online. Alle Pi's die al draaien,
werken zichzelf de nacht erna bij. Eenmalig instellen in de repository (*Settings → Secrets and variables → Actions*):
- variabele **PORTAL_URL**: het adres van je portaal, dat dan al in het image staat
- secret **PI_PASSWORD**: het wachtwoord van gebruiker `beheer` (SSH)

De repository moet **openbaar** zijn, anders kunnen de Pi's de updates niet ophalen. Er staan geen wachtwoorden
of geheimen in de code; die zitten alleen in de GitHub-secrets.

## Handmatig installeren op een bestaande Pi

1. Flash **Raspberry Pi OS Lite (64-bit, Bookworm)** met Raspberry Pi Imager
   (stel daar wifi/SSH in). Sluit de Pi aan op **HDMI0** (naast de USB-C-voeding).
2. Kopieer deze map naar de Pi, bijvoorbeeld `scp -r iptv-pi pi@<ip>:~`
3. Installeer:
   ```bash
   cd ~/iptv-pi
   sudo ./deploy/install.sh https://jouw-portaal.nl     # met portaal
   sudo reboot
   ```
4. Op de tv staat nu het welkomstscherm met **Device ID** en **Sleutel**.
5. Zet op de LG-tv **SimpLink (HDMI-CEC)** aan: *Instellingen → Algemeen → Apparaten → HDMI-instellingen*.

**Zonder portaal testen:** `sudo ./deploy/install.sh` en zet je playlists in
`/var/lib/iptv-player/sources.json`:
```json
[
  {"id": "1", "type": "m3u", "name": "Mijn lijst", "url": "http://…/playlist.m3u"},
  {"id": "2", "type": "xtream", "name": "Provider", "url": "http://server:8080", "username": "…", "password": "…"},
  {"id": "3", "type": "stalker", "name": "MAG", "url": "http://server/c/", "mac": "00:1A:79:XX:XX:XX"}
]
```
Daarna `sudo systemctl restart iptv-player`.

## Het portaal draaien

Op een VPS, je eigen server of desnoods op dezelfde Pi:
```bash
sudo mkdir -p /opt/iptv-portal && sudo cp -r portal/* /opt/iptv-portal/
sudo cp deploy/iptv-portal.service /etc/systemd/system/
sudo systemctl enable --now iptv-portal      # luistert op poort 8090
```
Zet er voor gebruik via internet **HTTPS** voor (bijv. Caddy: `jouw-portaal.nl { reverse_proxy 127.0.0.1:8090 }`)
en zet dan `PORTAL_SECURE_COOKIE=1`. Is een Pi opnieuw geïnstalleerd (nieuwe sleutel)?
`python3 /opt/iptv-portal/portal_server.py --reset-device <DEVICE ID>`.

## Bediening (LG-afstandsbediening)

| Knop | In het menu | Tijdens kijken |
|---|---|---|
| Pijltjes | navigeren | ↑/↓ zappen, ←/→ spoelen |
| OK | kiezen / afspelen | info + voortgang |
| Terug | terug | stoppen, terug naar menu |
| CH +/– | 10 omhoog/omlaag | zappen (bij films: ±1 minuut) |
| Cijfers | | zendernummer kiezen |
| 🔴 Rood | | ondertitel wisselen (ook "uit") |
| 🟢 Groen | | audiospoor wisselen |
| 🟡 Geel | favoriet | favoriet |
| 🔵 Blauw | | info (nu/straks) |

Toetsenbord werkt ook: `s` ondertitels, `z`/`x` ondertitel eerder/later, `+`/`-` grootte.

## Problemen oplossen

- **Logboek:** `journalctl -u iptv-player -f` (bronnen, portaal, mpv-fouten)
- **Afstandsbediening doet niets:** SimpLink aan? `journalctl -u iptv-cec -f` moet "Luistert naar vc4-hdmi" tonen
- **Geen geluid:** zit de tv op HDMI1? Zet `HDMI_POORT=1` in `iptv-config.txt` op de SD-kaart
- **MAG-portaal weigert:** het MAC-adres moet bij de provider geactiveerd zijn (meestal `00:1A:79:…`)
- **4K-tv:** de Pi staat op 1080p voor een vlotte interface; mpv schaalt op. HEVC wordt in hardware gedecodeerd

## Testen zonder Pi

```bash
python3 tests/test_backend.py    # alle brontypes tegen een nep-provider
```

## Nog te doen / ideeën

- Ondertitels zoeken via OpenSubtitles als een film er geen heeft (vereist een gratis API-sleutel)
- Ouderlijk slot (pincode per categorie), catch-up/terugkijken, uitgebreide gids als raster
- Daarna de LG webOS-app; de interface (`player/iptvplayer/web`) is daar grotendeels herbruikbaar
