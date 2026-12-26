#!/bin/bash -e
# Wordt door pi-gen uitgevoerd op de bouwmachine; ${ROOTFS_DIR} is het bestandssysteem van het image.
# De map files/ wordt vóór het bouwen gevuld door de GitHub-workflow (of image/build-local.sh).
F=files
set -a; . "$F/build.env"; set +a

echo "== App installeren"
install -d "${ROOTFS_DIR}/opt/iptv-player"
cp -r "$F/player/iptvplayer" "$F/player/mpv" "$F/player/cec_bridge.py" "${ROOTFS_DIR}/opt/iptv-player/"
install -m 755 "$F/deploy/kiosk.sh" "${ROOTFS_DIR}/opt/iptv-player/kiosk.sh"
install -m 644 "$F/VERSION" "${ROOTFS_DIR}/opt/iptv-player/VERSION"
find "${ROOTFS_DIR}/opt/iptv-player" -name __pycache__ -prune -exec rm -rf {} +

echo "== Beheerscripts en services"
install -m 755 "$F"/image/system/iptv-*.sh "${ROOTFS_DIR}/usr/local/sbin/"
install -m 644 "$F"/image/system/*.service "$F"/image/system/*.timer "$F"/image/system/*.path "${ROOTFS_DIR}/etc/systemd/system/"
install -m 644 "$F/deploy/iptv-kiosk.service" "$F/deploy/iptv-cec.service" "${ROOTFS_DIR}/etc/systemd/system/"
install -m 644 "$F/deploy/iptv-player.service" "${ROOTFS_DIR}/etc/systemd/system/iptv-player.service"

echo "== Instellingenbestand op de bootpartitie (bewerkbaar in Windows Verkenner)"
install -m 644 "$F/image/boot/iptv-config.txt" "${ROOTFS_DIR}/boot/firmware/iptv-config.txt"
if [ -n "${IPTV_PORTAL_URL:-}" ]; then
	sed -i "s|^PORTAL_URL=.*|PORTAL_URL=${IPTV_PORTAL_URL}|" "${ROOTFS_DIR}/boot/firmware/iptv-config.txt"
fi

cat > "${ROOTFS_DIR}/etc/iptv-player.env" <<EOF
IPTV_PORTAL_URL=${IPTV_PORTAL_URL:-}
IPTV_UPDATE_URL=${IPTV_UPDATE_URL:-}
IPTV_DATA_DIR=/var/lib/iptv-player
IPTV_MPV_CONFIG_DIR=/opt/iptv-player/mpv
IPTV_LISTEN_HOST=127.0.0.1
IPTV_LISTEN_PORT=8080
IPTV_TIMEZONE=Europe/Amsterdam
IPTV_UI_SCALE=1
EOF

echo "== Hardware-watchdog: Pi herstart vanzelf als hij vastloopt"
install -d "${ROOTFS_DIR}/etc/systemd/system.conf.d"
cat > "${ROOTFS_DIR}/etc/systemd/system.conf.d/watchdog.conf" <<EOF
[Manager]
RuntimeWatchdogSec=15
RebootWatchdogSec=2min
EOF

echo "== Logboek beperken (spaart de SD-kaart)"
install -d "${ROOTFS_DIR}/etc/systemd/journald.conf.d"
cat > "${ROOTFS_DIR}/etc/systemd/journald.conf.d/iptv.conf" <<EOF
[Journal]
SystemMaxUse=64M
EOF

echo "== Rustig opstarten op 1080p, 50 Hz (Europese tv; de player past dit per video aan)"
CMDLINE="${ROOTFS_DIR}/boot/firmware/cmdline.txt"
if ! grep -q "video=HDMI-A-1" "$CMDLINE"; then
	sed -i '1 s/$/ video=HDMI-A-1:1920x1080@50 video=HDMI-A-2:1920x1080@50 quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0/' "$CMDLINE"
fi
printf '\n# IPTVPi\ndisable_splash=1\n' >> "${ROOTFS_DIR}/boot/firmware/config.txt"

on_chroot <<'EOF'
id iptv >/dev/null 2>&1 || useradd -m -s /bin/bash iptv
usermod -aG video,render,input,audio,tty iptv
install -d -o iptv -g iptv /var/lib/iptv-player
IUID=$(id -u iptv)
sed -i "s/@UID@/${IUID}/" /etc/systemd/system/iptv-player.service
# 'linger' zodat /run/user/<uid> altijd bestaat (nodig voor mpv onder Wayland)
install -d /var/lib/systemd/linger && touch /var/lib/systemd/linger/iptv
# Raspberry Pi Connect draait als gebruikersdienst van 'beheer'
BUID=$(id -u beheer 2>/dev/null || echo 1000)
sed -i "s/@BUID@/${BUID}/" /etc/systemd/system/iptv-connect.service
touch /var/lib/systemd/linger/beheer
systemctl --global enable rpi-connect.service 2>/dev/null || true
systemctl enable iptv-firstboot.service iptv-player.service iptv-kiosk.service iptv-cec.service \
	iptv-update.timer iptv-update.path iptv-vpn.path iptv-health.timer iptv-connect.service
systemctl disable getty@tty1.service || true
systemctl set-default graphical.target
# SSH staat uit; aanzetten kan via iptv-config.txt
systemctl disable ssh.service 2>/dev/null || true
EOF
