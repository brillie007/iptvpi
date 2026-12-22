# IPTVPi voor Home Assistant

Twee onderdelen in deze repository:

| Onderdeel | Wat het doet | Installeren |
|---|---|---|
| **Integratie** `IPTVPi` | Elke tv (Pi, Android-tv, pc) als mediaspeler: aan/uit, volume, pauze, stop, zappen, zenders/films/series kiezen in de mediabrowser, "Nu op"-sensor, gepland overschakelen, tv-gids | HACS → Aangepaste repositories |
| **Add-on** `IPTVPi-server` | De IPTVPi-server op je Home Assistant-machine (zonder scherm), voor je Android-tv's en pc's | Instellingen → Add-ons → Add-on store → ⋮ → Repositories |

## Integratie installeren (HACS)

1. HACS → ⋮ → **Aangepaste repositories** → `https://github.com/brillie007/iptvpi`, type **Integratie**.
2. Zoek **IPTVPi**, installeer en herstart Home Assistant.
3. Instellingen → Apparaten en diensten → **Integratie toevoegen** → IPTVPi.
   Vul het adres van je Pi (of `127.0.0.1` voor de add-on), poort `8091` en de 6-cijferige sleutel in.

## Add-on installeren

1. Instellingen → Add-ons → **Add-on store** → ⋮ → **Repositories** → `https://github.com/brillie007/iptvpi`.
2. Installeer **IPTVPi-server** en start hem. Device ID en sleutel staan in het logboek.

## Voorbeelden

```yaml
# Elke werkdag om 18:00 het journaal op de woonkamer
automation:
  - alias: Journaal
    triggers:
      - trigger: time
        at: "18:00:00"
    conditions:
      - condition: time
        weekday: [mon, tue, wed, thu, fri]
    actions:
      - action: iptvpi.play_channel
        target:
          entity_id: media_player.woonkamer
        data:
          channel: NPO 1

# Wedstrijd vanavond 20:00 op ESPN, tv's gaan zelf aan
script:
  wedstrijd:
    sequence:
      - action: iptvpi.schedule
        target:
          entity_id: [media_player.woonkamer, media_player.slaapkamer]
        data:
          channel: ESPN
          at: "20:00"
```

Services: `iptvpi.play_channel` (zender op naam, eventueel `from_start: true`), `iptvpi.schedule`
(op titel, tijdstip of het volgende programma), `iptvpi.cancel_schedule`, `iptvpi.refresh` en
`iptvpi.guide` (geeft de komende programma's terug). Verder werken alle gewone
mediaspeler-acties (`media_player.play_media` met een item uit de mediabrowser of een zendernaam).
