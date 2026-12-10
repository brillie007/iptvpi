#!/bin/sh
# Start Chromium als tv-interface binnen cage, zodra de backend klaar is.
URL="http://127.0.0.1:${IPTV_LISTEN_PORT:-8080}/"
i=0
while ! curl -fs -o /dev/null "$URL" && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done

BROWSER=$(command -v chromium-browser || command -v chromium)
exec "$BROWSER" \
  --kiosk "$URL" \
  --ozone-platform=wayland \
  --noerrdialogs --disable-infobars --no-first-run --disable-session-crashed-bubble \
  --disable-features=Translate,TranslateUI,MediaRouter \
  --check-for-update-interval=31536000 \
  --password-store=basic \
  --user-data-dir=/var/lib/iptv-player/chromium \
  --disk-cache-dir=/tmp/iptv-chromium-cache \
  --force-device-scale-factor=${IPTV_UI_SCALE:-1} \
  --window-size=1920,1080
