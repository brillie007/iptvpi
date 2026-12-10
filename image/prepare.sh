#!/bin/bash
# Zet de app-bestanden klaar voor het image en maakt het update-pakket.
# Gebruik: image/prepare.sh <versie> <portaal-url> <update-url> <pakket-download-url>
set -euo pipefail
cd "$(dirname "$0")/.."
V="$1"; PORTAL="${2:-}"; UPDATE_URL="${3:-}"; PKG_URL="${4:-}"
echo "$V" > VERSION

# 1. Bestanden voor de pi-gen-stage
F=image/stage-iptv/00-install/files
rm -rf "$F"; mkdir -p "$F/image"
cp -r player deploy VERSION "$F/"
cp -r image/system image/boot "$F/image/"
find "$F" -name __pycache__ -prune -exec rm -rf {} +
printf 'IPTV_PORTAL_URL=%s\nIPTV_UPDATE_URL=%s\n' "$PORTAL" "$UPDATE_URL" > "$F/build.env"

# 2. Update-pakket (wordt door iptv-update.sh op de Pi's opgehaald)
rm -rf dist pkg; mkdir -p dist pkg/system
cp -r player/iptvplayer player/mpv player/cec_bridge.py VERSION pkg/
cp deploy/kiosk.sh pkg/
cp image/system/* deploy/iptv-kiosk.service deploy/iptv-cec.service deploy/iptv-player.service pkg/system/
find pkg -name __pycache__ -prune -exec rm -rf {} +
tar -czf "dist/iptv-app-$V.tar.gz" -C pkg .
SHA=$(sha256sum "dist/iptv-app-$V.tar.gz" | cut -d' ' -f1)
printf '{"version": "%s", "url": "%s", "sha256": "%s"}\n' "$V" "${PKG_URL:-iptv-app-$V.tar.gz}" "$SHA" > dist/latest.json
rm -rf pkg
echo "Klaar: versie $V, pakket dist/iptv-app-$V.tar.gz"
