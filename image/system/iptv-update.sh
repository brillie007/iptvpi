#!/bin/bash
# Update de app op afstand. Leest latest.json ({version, url, sha256}) van IPTV_UPDATE_URL,
# installeert een nieuwere versie en zet de oude terug als de nieuwe niet goed start.
set -u
ENV=${IPTV_ENV:-/etc/iptv-player.env}
APP=${IPTV_APP:-/opt/iptv-player}
API="http://127.0.0.1:8080"
log() { echo "iptv-update: $*"; }

[ -f "$ENV" ] && { set -a; . "$ENV"; set +a; }
URL="${IPTV_UPDATE_URL:-}"
[ -n "$URL" ] || { log "geen update-adres ingesteld"; exit 0; }

CUR=$(cat "$APP/VERSION" 2>/dev/null || echo 0)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
if ! curl -fsSL --max-time 30 "$URL" -o "$TMP/latest.json"; then log "kan $URL niet ophalen"; exit 0; fi
read -r NEW PKG SHA < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["version"], d["url"], d["sha256"])' "$TMP/latest.json") \
	|| { log "ongeldige latest.json"; exit 0; }

newer=$(printf '%s\n%s\n' "$CUR" "$NEW" | sort -V | tail -1)
if [ "$NEW" = "$CUR" ] || [ "$newer" != "$NEW" ]; then log "up-to-date ($CUR)"; exit 0; fi

# Niet updaten terwijl iemand kijkt (tenzij --force)
if [ "${1:-}" != "--force" ] && curl -fs --max-time 5 "$API/api/player" | grep -q '"playing": true'; then
	log "er wordt gekeken, update later"; exit 0
fi

log "update $CUR -> $NEW"
curl -fsSL --max-time 300 "$PKG" -o "$TMP/app.tar.gz" || { log "download mislukt"; exit 1; }
echo "$SHA  $TMP/app.tar.gz" | sha256sum -c --quiet - || { log "controle (sha256) mislukt"; exit 1; }
mkdir "$TMP/new" && tar -xzf "$TMP/app.tar.gz" -C "$TMP/new" || { log "uitpakken mislukt"; exit 1; }
[ -f "$TMP/new/iptvplayer/__main__.py" ] || { log "pakket onvolledig"; exit 1; }

rm -rf "$APP.old" "$APP.new"
cp -a "$TMP/new" "$APP.new"
mv "$APP" "$APP.old" && mv "$APP.new" "$APP"

# Systeemscripts en services meeverversen als ze in het pakket zitten
if [ -d "$APP/system" ]; then
	install -m 755 "$APP"/system/iptv-*.sh /usr/local/sbin/ 2>/dev/null
	for u in "$APP"/system/*.service "$APP"/system/*.timer; do
		[ -f "$u" ] || continue
		dest="/etc/systemd/system/$(basename "$u")"
		cp "$u" "$dest"
		sed -i "s/@UID@/$(id -u iptv)/; s/@BUID@/$(id -u beheer 2>/dev/null || echo 1000)/" "$dest"
	done
	systemctl daemon-reload
fi
/usr/local/sbin/iptv-firstboot.sh >/dev/null 2>&1   # instellingen (zoals HDMI-poort) opnieuw toepassen

healthy() {
	for _ in $(seq 1 "${IPTV_HEALTH_TRIES:-30}"); do
		curl -fs --max-time 3 "$API/api/status" >/dev/null && return 0
		sleep 2
	done
	return 1
}

systemctl restart iptv-player.service
if healthy; then
	systemctl restart iptv-kiosk.service iptv-cec.service
	log "bijgewerkt naar $NEW"
	exit 0
fi

log "nieuwe versie start niet, terug naar $CUR"
rm -rf "$APP.failed"; mv "$APP" "$APP.failed"; mv "$APP.old" "$APP"
systemctl restart iptv-player.service iptv-kiosk.service iptv-cec.service
exit 1
