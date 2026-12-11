#!/bin/bash
# Past /boot/firmware/iptv-config.txt toe. Draait bij elke start, vóór de player.
# Idempotent: alleen wat veranderd is wordt aangepast.
CFG=${IPTV_CONFIG:-/boot/firmware/iptv-config.txt}
ENV=${IPTV_ENV:-/etc/iptv-player.env}
MPVCONF=${IPTV_MPVCONF:-/opt/iptv-player/mpv/mpv.conf}
log() { echo "iptv-config: $*"; }

[ -f "$CFG" ] || { log "geen $CFG"; exit 0; }

# Waarde uitlezen; Windows-regeleinden en BOM van Kladblok wegfilteren
get() {
	sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r$//' "$CFG" | grep -E "^$1=" | tail -1 | cut -d= -f2- | sed 's/^[[:space:]]*//;s/[[:space:]]*$//'
}
set_env() {  # set_env SLEUTEL waarde
	if grep -q "^$1=" "$ENV"; then sed -i "s|^$1=.*|$1=$2|" "$ENV"; else echo "$1=$2" >> "$ENV"; fi
}

SSID=$(get WIFI_SSID); PSK=$(get WIFI_PASSWORD); COUNTRY=$(get WIFI_COUNTRY)
PORTAL=$(get PORTAL_URL); PORT=$(get HDMI_POORT); NAME=$(get NAAM); TZ_=$(get TIJDZONE)
SCALE=$(get SCHAAL); SSH=$(get SSH); UPD=$(get UPDATES); CONNECT=$(get CONNECT); REMOTE=$(get PC_BEDIENING)

# --- Wifi ---
if [ -n "$SSID" ] && [ -n "$PSK" ] && [ "$PSK" != "***opgeslagen***" ]; then
	log "wifi instellen voor '$SSID'"
	command -v raspi-config >/dev/null && raspi-config nonint do_wifi_country "${COUNTRY:-NL}" || true
	rfkill unblock wifi 2>/dev/null || true
	nmcli connection delete iptv-wifi >/dev/null 2>&1 || true
	if nmcli connection add type wifi ifname wlan0 con-name iptv-wifi ssid "$SSID" \
		wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PSK" connection.autoconnect yes >/dev/null; then
		# Wachtwoord niet in leesbare vorm op de SD-kaart laten staan
		sed -i 's/^WIFI_PASSWORD=.*/WIFI_PASSWORD=***opgeslagen***/' "$CFG"
		nmcli connection up iptv-wifi >/dev/null 2>&1 &
	else
		log "wifi instellen mislukt"
	fi
fi

# --- Portaal ---
if [ -n "$PORTAL" ]; then
	case "$PORTAL" in http://*|https://*) ;; *) PORTAL="https://$PORTAL" ;; esac
	set_env IPTV_PORTAL_URL "${PORTAL%/}"
fi

# --- HDMI-geluid ---
if [ -f "$MPVCONF" ] && [[ "$PORT" =~ ^[01]$ ]]; then
	sed -i "s/CARD=vc4hdmi[01]/CARD=vc4hdmi$PORT/" "$MPVCONF"
fi

# --- Schaal interface ---
[[ "$SCALE" =~ ^[0-9.]+$ ]] && set_env IPTV_UI_SCALE "$SCALE"

# --- Bediening vanaf pc/telefoon ---
if [ "${REMOTE,,}" = "uit" ]; then set_env IPTV_REMOTE 0; elif [ -n "$REMOTE" ]; then set_env IPTV_REMOTE 1; fi

# --- Naam en tijdzone ---
if [[ "$NAME" =~ ^[a-zA-Z0-9-]{1,40}$ ]] && [ "$(cat /etc/hostname 2>/dev/null)" != "$NAME" ]; then
	log "naam: $NAME"
	echo "$NAME" > /etc/hostname
	sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$NAME/" /etc/hosts
	hostname "$NAME" 2>/dev/null || true
fi
if [ -n "$TZ_" ] && [ -f "/usr/share/zoneinfo/$TZ_" ]; then
	ln -sf "/usr/share/zoneinfo/$TZ_" /etc/localtime
	set_env IPTV_TIMEZONE "$TZ_"
fi

# --- SSH en updates ---
if [ "${SSH,,}" = "aan" ]; then systemctl enable --now --no-block ssh.service >/dev/null 2>&1 || true
else systemctl disable --now --no-block ssh.service >/dev/null 2>&1 || true; fi
if [ "${UPD,,}" = "uit" ]; then systemctl disable --now --no-block iptv-update.timer >/dev/null 2>&1 || true
else
	systemctl enable --now --no-block iptv-update.timer >/dev/null 2>&1 || true
	# nieuw schema (elk half uur) direct laten gelden na een update
	systemctl try-restart --no-block iptv-update.timer >/dev/null 2>&1 || true
fi
# Knop "Nu bijwerken": unit installeren als een oudere updater hem niet meekopieerde
SRC=/opt/iptv-player/system/iptv-update.path
if [ -f "$SRC" ] && ! cmp -s "$SRC" /etc/systemd/system/iptv-update.path; then
	cp "$SRC" /etc/systemd/system/iptv-update.path && systemctl daemon-reload
fi
systemctl enable --now --no-block iptv-update.path >/dev/null 2>&1 || true

# --- Raspberry Pi Connect ---
if [ "${CONNECT,,}" = "uit" ]; then
	systemctl disable --now --no-block iptv-connect.service >/dev/null 2>&1 || true
	if id beheer >/dev/null 2>&1 && command -v rpi-connect >/dev/null; then
		runuser -u beheer -- env XDG_RUNTIME_DIR="/run/user/$(id -u beheer)" rpi-connect off >/dev/null 2>&1 &
	fi
else
	systemctl enable --now --no-block iptv-connect.service >/dev/null 2>&1 || true
fi

exit 0
