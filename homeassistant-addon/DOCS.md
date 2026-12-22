# IPTVPi-server

Deze add-on draait de IPTVPi-server op je Home Assistant-machine, zonder eigen scherm.
Hij doet hetzelfde als de Raspberry Pi, behalve zelf beeld geven:

- zenderlijsten (M3U, Xtream, MAG) en tv-gids ophalen via het portaal;
- de webinterface op `http://<home-assistant>:8091` (pc en telefoon);
- je **Android-tv's** (IPTVPi-app) en **pc's** (IPTVPi-app voor Windows) aansturen:
  afspelen, terugkijken, gepland overschakelen, aan/uit, volume.

## Eerste keer

1. Start de add-on en open het **Logboek**. Daar staan het **Device ID** en de **sleutel** (6 cijfers).
2. Log met die twee in op het portaal (https://iptvpi-portaal.lovable.app) en voeg je playlists toe.
   Dit is een nieuw apparaat in het portaal: je playlists staan nog op je Pi, niet op deze server.
3. Open op de Android-tv de IPTVPi-app, kies het adres van Home Assistant (poort 8091) en vul de sleutel in.
4. Voeg in Home Assistant de integratie **IPTVPi** toe met adres `127.0.0.1`, poort `8091` en dezelfde sleutel.

Een tv-app praat met één server tegelijk: met de Pi óf met deze add-on.

## Opties

- **portal_url**: adres van het portaal. Laat staan, tenzij je een eigen portaal hebt.
