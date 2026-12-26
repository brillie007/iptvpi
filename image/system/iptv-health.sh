#!/bin/bash
# Zelfherstel: herstart onderdelen die hangen. Draait elke 2 minuten via iptv-health.timer.
STATE=/run/iptv-health.fails
API="http://127.0.0.1:8080/api/status"

if curl -fs --max-time 10 "$API" >/dev/null; then
	rm -f "$STATE"
else
	n=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
	echo "$n" > "$STATE"
	echo "iptv-health: backend reageert niet ($n x)"
	if [ "$n" -ge 2 ]; then systemctl restart iptv-player.service; fi
	if [ "$n" -ge 6 ]; then echo "iptv-health: blijft hangen, Pi herstart"; systemctl reboot; fi
fi

# Scherm weg? (bijv. Chromium gecrasht en cage gestopt)
systemctl is-active --quiet iptv-kiosk.service || systemctl restart iptv-kiosk.service

# Al 6 minuten geen netwerk? NetworkManager een duwtje geven
NET=/run/iptv-health.nonet
if ip route | grep -q '^default'; then
	rm -f "$NET"
else
	m=$(( $(cat "$NET" 2>/dev/null || echo 0) + 1 )); echo "$m" > "$NET"
	if [ $((m % 3)) -eq 0 ]; then
		echo "iptv-health: geen netwerk, NetworkManager herstarten"
		systemctl restart NetworkManager.service
	fi
fi
# VPN-onderdeel (sinds 0.20.0) aanzetten op Pi's die het via een update kregen
if [ -f /etc/systemd/system/iptv-vpn.path ] && ! systemctl is-enabled --quiet iptv-vpn.path; then
	systemctl enable --now iptv-vpn.path
fi
exit 0
