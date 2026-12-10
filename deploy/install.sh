#!/bin/bash
# IPTVPi installeren op een Raspberry Pi 5 met Raspberry Pi OS Lite (Bookworm, 64-bit).
#
# Gebruik (vanuit de uitgepakte map):
#   sudo ./deploy/install.sh https://jouw-portaal.nl
#   sudo ./deploy/install.sh            # zonder portaal: playlists in /var/lib/iptv-player/sources.json
set -euo pipefail

PORTAL_URL="${1:-}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/iptv-player
DATA=/var/lib/iptv-player

if [ "$(id -u)" -ne 0 ]; then echo "Start met sudo"; exit 1; fi
if ! grep -q "Raspberry Pi 5" /proc/device-tree/model 2>/dev/null; then
  echo "Let op: dit is geen Raspberry Pi 5 ($(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo onbekend)). Doorgaan over 5 s..."
  sleep 5
fi

echo "== Pakketten installeren"
apt-get update
BROWSER_PKG=chromium-browser
apt-cache show chromium-browser >/dev/null 2>&1 || BROWSER_PKG=chromium
apt-get install -y --no-install-recommends \
  cage "$BROWSER_PKG" mpv python3 python3-evdev v4l-utils curl \
  fonts-dejavu-core fonts-noto-color-emoji ca-certificates

echo "== Gebruiker 'iptv' aanmaken"
id iptv >/dev/null 2>&1 || useradd -m -s /bin/bash iptv
usermod -aG video,render,input,audio,tty iptv
IPTV_UID=$(id -u iptv)
loginctl enable-linger iptv

echo "== Bestanden kopiëren naar $APP"
mkdir -p "$APP" "$DATA"
cp -r "$SRC/player/iptvplayer" "$SRC/player/mpv" "$SRC/player/cec_bridge.py" "$APP/"
install -m 755 "$SRC/deploy/kiosk.sh" "$APP/kiosk.sh"
chown -R iptv:iptv "$DATA"

if [ ! -f /etc/iptv-player.env ] || [ -n "$PORTAL_URL" ]; then
  cat > /etc/iptv-player.env <<EOF
IPTV_PORTAL_URL=$PORTAL_URL
IPTV_DATA_DIR=$DATA
IPTV_MPV_CONFIG_DIR=$APP/mpv
IPTV_LISTEN_HOST=127.0.0.1
IPTV_LISTEN_PORT=8080
IPTV_TIMEZONE=Europe/Amsterdam
# Bij een 4K-tv die op 2160p draait: interface 2x zo groot
IPTV_UI_SCALE=1
EOF
fi

if [ -z "$PORTAL_URL" ] && [ ! -f "$DATA/sources.json" ]; then
  cat > "$DATA/sources.json" <<'EOF'
[
  {"id": "voorbeeld", "type": "m3u", "name": "Mijn playlist", "url": "http://example.com/playlist.m3u", "enabled": false}
]
EOF
  chown iptv:iptv "$DATA/sources.json"
fi

echo "== Services installeren"
sed "s/@UID@/$IPTV_UID/" "$SRC/deploy/iptv-player.service" > /etc/systemd/system/iptv-player.service
cp "$SRC/deploy/iptv-kiosk.service" "$SRC/deploy/iptv-cec.service" /etc/systemd/system/
systemctl daemon-reload
systemctl disable getty@tty1.service 2>/dev/null || true
systemctl set-default graphical.target
systemctl enable iptv-player.service iptv-kiosk.service iptv-cec.service

echo "== Scherm op 1080p en rustig opstarten"
CMDLINE=/boot/firmware/cmdline.txt
CONFIG=/boot/firmware/config.txt
if [ -f "$CMDLINE" ] && ! grep -q "video=HDMI-A-1" "$CMDLINE"; then
  sed -i '1 s/$/ video=HDMI-A-1:1920x1080@60 quiet loglevel=3 logo.nologo vt.global_cursor_default=0/' "$CMDLINE"
fi
if [ -f "$CONFIG" ] && ! grep -q "^disable_splash=1" "$CONFIG"; then
  printf '\n# IPTVPi\ndisable_splash=1\n' >> "$CONFIG"
fi

echo
echo "Klaar. Herstart met: sudo reboot"
echo "Logboek bekijken:   journalctl -u iptv-player -f"
[ -z "$PORTAL_URL" ] && echo "Zonder portaal: zet je playlists in $DATA/sources.json (zie README)."
exit 0
