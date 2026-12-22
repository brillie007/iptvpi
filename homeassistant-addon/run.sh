#!/usr/bin/with-contenv bashio
# IPTVPi-server zonder scherm: alles staat in /data, zodat het na een update of herstart bewaard blijft.
export IPTV_DATA_DIR=/data
export IPTV_HEADLESS=1
export IPTV_PORTAL_URL="$(bashio::config 'portal_url')"
export IPTV_REMOTE_HOST=0.0.0.0
export IPTV_REMOTE_PORT=8091
export IPTV_LISTEN_HOST=127.0.0.1
export IPTV_LISTEN_PORT=18091
export IPTV_MPV_BIN=/bin/false
export IPTV_TIMEZONE="${TZ:-Europe/Amsterdam}"

bashio::log.info "IPTVPi-server starten (webinterface op poort 8091)"
bashio::log.info "Het Device ID en de 6-cijferige sleutel staan hieronder; daarmee log je in op het portaal en koppel je tv's en Home Assistant."
cd /opt/iptv-player || exit 1
exec python3 -m iptvplayer
