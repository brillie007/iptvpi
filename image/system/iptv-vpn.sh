#!/bin/bash
# VPN (WireGuard, bijv. Proton VPN) aan/uit zetten op verzoek van de app.
# De app (gebruiker iptv) zet de configuratie en de keuzes in $DATA/vpn/ en maakt $DATA/vpn-apply aan;
# iptv-vpn.path start dan dit script als root. NetworkManager doet WireGuard zelf: geen extra pakketten.
# Het thuisnetwerk blijft direct bereikbaar (NetworkManager houdt lokale routes buiten de tunnel).
set -u
DATA=${IPTV_DATA_DIR:-/var/lib/iptv-player}
DIR="$DATA/vpn"
NAME=iptvvpn
CONF="$DIR/$NAME.conf"
RESULT="$DIR/result.json"
rm -f "$DATA/vpn-apply"
log() { echo "iptv-vpn: $*"; }
result() {
	python3 - "$RESULT" "$1" "$2" <<'PY' 2>/dev/null || true
import json, os, sys, time
p, ok, msg = sys.argv[1:4]
tmp = p + ".tmp"
json.dump({"ok": ok == "1", "message": msg, "time": int(time.time())}, open(tmp, "w"))
os.chmod(tmp, 0o644); os.replace(tmp, p)
PY
}
enabled=$(python3 -c 'import json,sys; print(1 if json.load(open(sys.argv[1])).get("enabled") else 0)' "$DIR/settings.json" 2>/dev/null || echo 0)

nmcli connection down "$NAME" >/dev/null 2>&1
nmcli connection delete "$NAME" >/dev/null 2>&1

if [ "$enabled" != "1" ] || [ ! -f "$CONF" ]; then
	log "VPN uit"; result 1 "VPN staat uit"; exit 0
fi

# Nog eens controleren (de app doet dit al): alleen WireGuard-sleutels, nooit scripts als root
if grep -qiE '^\s*(PostUp|PostDown|PreUp|PreDown|SaveConfig|Table)\s*=' "$CONF"; then
	log "configuratie bevat niet-toegestane regels"; result 0 "Configuratie geweigerd (bevat scripts)"; exit 1
fi
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
install -m 600 "$CONF" "$TMP/$NAME.conf"

if ! out=$(nmcli connection import type wireguard file "$TMP/$NAME.conf" 2>&1); then
	log "importeren mislukt: $out"; result 0 "Configuratie niet te laden: $out"; exit 1
fi
# Alleen de DNS van de VPN gebruiken (geen DNS-lek), en na een herstart vanzelf weer verbinden
nmcli connection modify "$NAME" connection.autoconnect yes connection.autoconnect-retries 0 \
	ipv4.dns-priority -50 ipv6.dns-priority -50 >/dev/null 2>&1
if out=$(nmcli --wait 20 connection up "$NAME" 2>&1); then
	log "VPN verbonden"; result 1 "Verbonden"
else
	log "verbinden mislukt: $out"; result 0 "Verbinden mislukt: $out"; exit 1
fi
