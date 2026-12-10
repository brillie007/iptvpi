#!/bin/bash
# Houdt Raspberry Pi Connect aan en gekoppeld. Draait als gebruiker 'beheer'.
# Zolang de Pi nog niet aan een Raspberry Pi ID gekoppeld is, staat de koppellink
# in /run/iptv-connect/status.json; de tv toont die onder Instellingen.
OUT=${IPTV_CONNECT_STATUS:-/run/iptv-connect/status.json}

write() { printf '%s\n' "$1" > "$OUT.tmp" && mv -f "$OUT.tmp" "$OUT"; }

if ! command -v rpi-connect >/dev/null 2>&1; then
	write '{"state": "missing"}'
	exec sleep infinity
fi

rpi-connect on >/dev/null 2>&1 || true

while true; do
	if rpi-connect status 2>&1 | grep -qiE 'signed in: *yes'; then
		write '{"state": "linked"}'
		sleep 300
		continue
	fi
	write '{"state": "starting"}'
	# 'signin' wacht tot de koppeling in de browser is bevestigd en print intussen de link.
	rpi-connect signin 2>&1 | while IFS= read -r line; do
		url=$(printf '%s' "$line" | grep -oE 'https://connect\.raspberrypi\.com/[^[:space:]]+' | head -1)
		[ -n "$url" ] && write "{\"state\": \"pending\", \"url\": \"$url\"}"
	done
	sleep 10
done
