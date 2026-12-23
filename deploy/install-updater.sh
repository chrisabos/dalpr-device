#!/usr/bin/env bash
# One-time switch of a Pi to versioned installs with automatic, signed updates.
# Run from a checkout of the repository on the Pi:
#
#   git clone https://github.com/chrisabos/dalpr-device.git && cd dalpr-device
#   sudo bash deploy/install-updater.sh
#
# Safe to run again (it then just installs this checkout as a new version).
# Keeps: the venv in /opt/alpr-device/.venv, everything in /var/lib/alpr-device (queue, config,
# API key), and any Environment= lines you added to the old alpr-device unit (moved to a drop-in).
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
ROOT=/opt/alpr-device
UNIT=/etc/systemd/system/alpr-device.service
VER="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/device/__init__.py")"
[ -n "$VER" ] || { echo "no __version__ in $SRC/device/__init__.py"; exit 1; }
command -v ssh-keygen >/dev/null || { echo "ssh-keygen missing: sudo apt install openssh-client"; exit 1; }
if ! grep -q '^alpr-release .*ssh-ed25519 ' "$SRC/deploy/allowed_signers"; then
  echo "deploy/allowed_signers has no release key yet. Add your public key first (docs/UPDATES.md)."
  exit 1
fi
[ -x "$ROOT/.venv/bin/python" ] || { echo "no venv at $ROOT/.venv; do the first install in docs/HARDWARE.md first"; exit 1; }

echo "installing alpr-device $VER"
systemctl stop alpr-device 2>/dev/null || true
mkdir -p "$ROOT/releases"

PREV_REQ=""
if [ -L "$ROOT/current" ]; then
  PREV_REQ="$ROOT/current/requirements.txt"
  PREV_NAME="$(basename "$(readlink -f "$ROOT/current")")"
else
  # First run: move the old flat install aside as a release of its own, keeping the venv.
  PREV_NAME="legacy-$(date +%Y%m%d%H%M%S)"
  mkdir "$ROOT/releases/$PREV_NAME"
  find "$ROOT" -mindepth 1 -maxdepth 1 ! -name .venv ! -name releases ! -name update-state.json \
    -exec mv -t "$ROOT/releases/$PREV_NAME" {} +
  PREV_REQ="$ROOT/releases/$PREV_NAME/requirements.txt"
fi

DEST="$ROOT/releases/$VER"
if [ "$PREV_NAME" != "$VER" ]; then
  rm -rf "$DEST.tmp"; mkdir "$DEST.tmp"
  tar -C "$SRC" --exclude=.git --exclude=__pycache__ --exclude=.venv --exclude=dist --exclude='*.mp4' -cf - . \
    | tar -C "$DEST.tmp" -xf -
  rm -rf "$DEST"; mv "$DEST.tmp" "$DEST"
fi
chown -R root:root "$DEST"; chmod -R go-w "$DEST"
ln -sfn "releases/$VER" "$ROOT/current.tmp" && mv -T "$ROOT/current.tmp" "$ROOT/current"

if [ ! -f "$PREV_REQ" ] || ! cmp -s "$PREV_REQ" "$DEST/requirements.txt"; then
  echo "requirements.txt changed; installing packages"
  "$ROOT/.venv/bin/pip" install --quiet -r "$DEST/requirements.txt"
fi

install -d -m 755 /etc/alpr-device
install -m 644 "$SRC/deploy/allowed_signers" /etc/alpr-device/allowed_signers
[ -f /etc/alpr-device/update.json ] || install -m 644 "$SRC/deploy/update.json" /etc/alpr-device/update.json

# Keep local settings: Environment= lines in the old unit that the new one doesn't have go to a
# drop-in, which updates and this script never overwrite.
if [ -f "$UNIT" ]; then
  cp "$UNIT" "$UNIT.bak-$(date +%Y%m%d%H%M%S)"
  LOCAL="$(grep '^Environment=' "$UNIT" | grep -vxF -f <(grep '^Environment=' "$SRC/deploy/alpr-device.service") || true)"
  if [ -n "$LOCAL" ]; then
    mkdir -p "$UNIT.d"
    if [ ! -f "$UNIT.d/local.conf" ]; then
      printf '[Service]\n%s\n' "$LOCAL" > "$UNIT.d/local.conf"
      echo "kept your settings in $UNIT.d/local.conf:"; echo "$LOCAL"
    fi
  fi
fi
install -m 644 "$SRC/deploy/alpr-device.service" "$UNIT"
install -m 644 "$SRC/deploy/alpr-update.service" /etc/systemd/system/alpr-update.service
install -m 644 "$SRC/deploy/alpr-update.timer" /etc/systemd/system/alpr-update.timer
# The phone setup page (pairing, hotspot) and what it may change in NetworkManager.
install -m 644 "$SRC/deploy/alpr-setup.service" /etc/systemd/system/alpr-setup.service
install -d /etc/polkit-1/rules.d
install -m 644 "$SRC/deploy/50-alpr-poweroff.rules" "$SRC/deploy/51-alpr-network.rules" /etc/polkit-1/rules.d/
systemctl restart polkit 2>/dev/null || true
# The dalpr command (dalpr status, dalpr training-photos on, ...).
install -m 755 "$SRC/deploy/dalpr" /usr/local/bin/dalpr
systemctl daemon-reload
systemctl enable --now alpr-device alpr-setup alpr-update.timer
echo "done: $ROOT/current -> releases/$VER; updates checked 5 min after boot and every 30 min"
echo "status: systemctl list-timers alpr-update.timer; journalctl -u alpr-update"
