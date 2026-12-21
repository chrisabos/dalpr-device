#!/bin/bash -e
# The dalpr camera on top of Raspberry Pi OS Lite: the same steps as docs/BUILD.md step 7, done at
# image build time, plus the phone setup page. The workflow puts files/alpr-device.tar (this
# repository at the release tag) and files/backend_url in place first.

VER="$(cat files/version)"
BACKEND="$(cat files/backend_url)"
ROOT="${ROOTFS_DIR}/opt/alpr-device"

# GPS on the GPIO serial port, no login console on it (raspi-config do_serial_cons 1 / do_serial_hw 0).
sed -i 's/console=serial0,115200 //' "${ROOTFS_DIR}/boot/firmware/cmdline.txt"
grep -q '^enable_uart=1' "${ROOTFS_DIR}/boot/firmware/config.txt" || printf '\n[all]\nenable_uart=1\n' >> "${ROOTFS_DIR}/boot/firmware/config.txt"
# Camera Module 3: move its link off the GPS band. At the default 450 MHz the camera jams the GPS
# (no lock while it streams); 447 MHz fixed it on the first build (docs/HARDWARE.md, "GPS and camera noise").
sed -i 's/^camera_auto_detect=1/camera_auto_detect=0/' "${ROOTFS_DIR}/boot/firmware/config.txt"
grep -q '^dtoverlay=imx708' "${ROOTFS_DIR}/boot/firmware/config.txt" || printf 'dtoverlay=imx708,link-frequency=447000000\n' >> "${ROOTFS_DIR}/boot/firmware/config.txt"
sed -i 's|^DEVICES=.*|DEVICES="/dev/serial0"|; s|^GPSD_OPTIONS=.*|GPSD_OPTIONS="-n"|; s|^USBAUTO=.*|USBAUTO="false"|' "${ROOTFS_DIR}/etc/default/gpsd"
install -d "${ROOTFS_DIR}/etc/chrony/conf.d"
printf 'refclock SHM 0 refid GPS precision 1e-1 offset 0.1 delay 0.2\nmakestep 1 -1\n' > "${ROOTFS_DIR}/etc/chrony/conf.d/gps.conf"

# The software, versioned the way the updater expects: releases/<version>, current -> it.
install -d "${ROOT}/releases/${VER}"
tar -C "${ROOT}/releases/${VER}" -xf files/alpr-device.tar
ln -sfn "releases/${VER}" "${ROOT}/current"
SRC="${ROOT}/releases/${VER}"

install -d -m 755 "${ROOTFS_DIR}/etc/alpr-device"
install -m 644 "${SRC}/deploy/allowed_signers" "${ROOTFS_DIR}/etc/alpr-device/allowed_signers"
install -m 644 "${SRC}/deploy/update.json" "${ROOTFS_DIR}/etc/alpr-device/update.json"
for u in alpr-device.service alpr-setup.service alpr-update.service alpr-update.timer; do
	install -m 644 "${SRC}/deploy/${u}" "${ROOTFS_DIR}/etc/systemd/system/${u}"
done
install -d "${ROOTFS_DIR}/etc/polkit-1/rules.d"
install -m 644 "${SRC}/deploy/50-alpr-poweroff.rules" "${SRC}/deploy/51-alpr-network.rules" "${ROOTFS_DIR}/etc/polkit-1/rules.d/"
install -m 755 "${SRC}/deploy/dalpr" "${ROOTFS_DIR}/usr/local/bin/dalpr"
install -m 755 files/dalpr-gps-port "${ROOTFS_DIR}/usr/local/sbin/dalpr-gps-port"
install -m 644 files/dalpr-gps-port.service "${ROOTFS_DIR}/etc/systemd/system/dalpr-gps-port.service"
# Keep logs across reboots, so a drive can be looked into afterwards.
install -d "${ROOTFS_DIR}/var/log/journal"

on_chroot << CHROOT
set -e
id alpr >/dev/null 2>&1 || useradd -r -m -d /var/lib/alpr-device -G video,dialout,gpio,netdev alpr
chown -R root:root /opt/alpr-device/releases
python3 -m venv --system-site-packages /opt/alpr-device/.venv
/opt/alpr-device/.venv/bin/pip install --no-cache-dir -r /opt/alpr-device/current/requirements.txt
# picamera2 needs the system numpy; a venv copy breaks it (docs/HARDWARE.md).
/opt/alpr-device/.venv/bin/pip uninstall -y numpy || true
sudo -u alpr env ALPR_HOME=/var/lib/alpr-device /opt/alpr-device/.venv/bin/python - << 'PY'
import sys
sys.path.insert(0, "/opt/alpr-device/current")
from device.config import Config
cfg = Config(home="/var/lib/alpr-device", backend_url="${BACKEND}")
cfg.save()
PY
systemctl enable dalpr-gps-port gpsd chrony NetworkManager avahi-daemon alpr-device alpr-setup alpr-update.timer
CHROOT
