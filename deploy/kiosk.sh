#!/bin/sh
# Start Chromium als tv-interface binnen cage, zodra de backend klaar is.
URL="http://127.0.0.1:${IPTV_LISTEN_PORT:-8080}/"
i=0
while ! curl -fs -o /dev/null "$URL" && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done

# Scherm op 1080p zetten (50 Hz, anders 60 Hz). Zonder dit kiest cage de hoogste stand van
# de tv (4K) en wordt het menu piepklein. De player past de verversing later per video aan.
if [ "${IPTV_UI_RESOLUTION:-1080p}" != "auto" ] && command -v wlr-randr >/dev/null; then
  wlr-randr 2>/dev/null | awk '
    /^[^ \t]/ { out=$1; en=1 }
    /Enabled: no/ { en=0 }
    /1920x1080 px/ && en {
      hz=$3+0; s=(hz>49.9 && hz<50.1) ? 3 : ((hz>59.9 && hz<60.1) ? 2 : 1)
      if (s > best[out]) { best[out]=s; mode[out]=$3 }
    }
    END { for (o in mode) print o, mode[o] }' |
  while read -r out hz; do
    wlr-randr --output "$out" --mode "1920x1080@${hz}Hz" 2>/dev/null || true
  done
fi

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
