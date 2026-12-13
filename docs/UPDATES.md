# Automatic updates, and how to audit them

Devices update themselves from this repository's GitHub releases. Every release is signed with
an offline key, so anyone can check that what a device runs is exactly the published source.

## What a device does

A systemd timer (`alpr-update.timer`) runs `python -m device update` 5 minutes after boot and every
30 minutes. Each run:

1. **Waits for idle.** It does nothing unless the `alpr-device` service is running, the GPS says
   the car is going under 1 m/s (about 2 mph) or has no fix, and no plate was read in the last
   5 minutes. If you stopped the service yourself (for a manual test), it leaves it alone.
2. **Needs a network.** No connection means it says `offline` and tries again next time.
3. **Checks the signature.** It downloads `manifest.json` and `manifest.json.sig` from the
   latest release and verifies them with `ssh-keygen -Y verify` against
   `/etc/alpr-device/allowed_signers`. That file is on the device, not on GitHub, so a
   compromised GitHub account can't push code to devices.
4. **Refuses downgrades.** The version comes from the signed manifest and must be newer than
   the installed one, so an old signed release can't be replayed.
5. **Checks the code.** The tar must match the SHA-256 in the signed manifest, holds only plain
   files (no links, no `..` paths), and its `device/__init__.py` version must match.
6. **Installs side by side.** It unpacks to `/opt/alpr-device/releases/<version>`, runs `pip` only
   if `requirements.txt` changed (wheels only, no build scripts), then switches the
   `/opt/alpr-device/current` link and restarts `alpr-device`.
7. **Rolls back if it doesn't come up.** The new version must write its heartbeat
   (`/var/lib/alpr-device/activity.json`: version, pid, times, speed; no plates, no position)
   within 5 minutes and stay up. Otherwise the updater switches back, restarts the old version,
   and won't try that version again. It keeps the last 3 versions.

**Never touched by an update:** `/var/lib/alpr-device` (queue, `config.json`, API key),
`/etc/alpr-device` (the trusted key and `update.json`), and the systemd units, including any
local `Environment=` settings such as the blocked states or the LED pin. Put local settings in a
drop-in with `sudo systemctl edit alpr-device`.

Commands on the Pi:

```bash
sudo /opt/alpr-device/.venv/bin/python -m device update --check     # what would happen; changes nothing
sudo systemctl start alpr-update                                      # check now (still waits for idle)
sudo /opt/alpr-device/.venv/bin/python -m device update --force     # skip the idle check
sudo /opt/alpr-device/.venv/bin/python -m device update --rollback  # back to the previous version
journalctl -u alpr-update                                             # history
```

(Run these from `/opt/alpr-device/current`, or `cd` there first.) To turn updates off, set
`"enabled": false` in `/etc/alpr-device/update.json`, or `sudo systemctl disable --now alpr-update.timer`.

## One-time setup

### 1. Make the release key (on your own computer, not the Pi, not GitHub)

```bash
ssh-keygen -t ed25519 -C alpr-release -f ~/.ssh/alpr-release     # use a passphrase
echo "alpr-release namespaces=\"alpr-device-release\" $(cat ~/.ssh/alpr-release.pub)" >> deploy/allowed_signers
git commit -am "Add release signing key" && git push
```

Keep `~/.ssh/alpr-release` backed up somewhere offline. Without it you can't ship updates; if
it leaks, someone else can. To replace it, add the new key's line to `allowed_signers`, ship one
release signed with the old key that carries the new file, then rerun `install-updater.sh` on
each device (the updater deliberately never changes the trusted key itself).

### 2. Switch the Pi to versioned installs

```bash
git clone https://github.com/chrisabos/dalpr-device.git && cd dalpr-device
sudo bash deploy/install-updater.sh
```

It moves the old flat install in `/opt/alpr-device` aside as `releases/legacy-<date>`, keeps the
venv, installs this checkout as `releases/<version>`, copies `allowed_signers` and `update.json` to
`/etc/alpr-device`, moves any `Environment=` lines you'd added to the old unit into
`/etc/systemd/system/alpr-device.service.d/local.conf`, and enables the timer.

While the repository is private, the Pi needs a read-only token to see releases: a fine-grained
token with **Contents: read** on this repository only, saved as `/etc/alpr-device/github_token`
(`sudo install -m 600 /dev/stdin /etc/alpr-device/github_token`, paste, Ctrl-D). Once it's
public, delete that file.

## Shipping a release

```bash
# bump __version__ in device/__init__.py, commit, then:
git tag v0.3.0 && git push --tags
python tools/make_release.py --key ~/.ssh/alpr-release
gh release create v0.3.0 dist/alpr-device-0.3.0.tar dist/manifest.json dist/manifest.json.sig --notes "..."
```

Devices pick it up within about 30 minutes of being parked and online.

## Auditing a release

Anyone can check that a release is signed and that it's exactly the tagged source:

```bash
git clone https://github.com/chrisabos/dalpr-device.git && cd dalpr-device && git checkout v0.3.0
gh release download v0.3.0 -D /tmp/rel
ssh-keygen -Y verify -f deploy/allowed_signers -I alpr-release -n alpr-device-release \
    -s /tmp/rel/manifest.json.sig < /tmp/rel/manifest.json            # "Good signature"
python tools/make_release.py --rebuild-only                          # prints the tar's sha256
sha256sum /tmp/rel/alpr-device-0.3.0.tar; grep sha256 /tmp/rel/manifest.json   # all three match
```

The tar is built reproducibly (sorted, fixed times, owners and modes, no compression), so the
same source always gives the same bytes.

## Limits

- `pip` installs dependencies from PyPI when `requirements.txt` changes. Those packages aren't
  covered by the release signature; pinning them with hashes is the next step.
- The update service runs as root, because it restarts `alpr-device` and writes `/opt/alpr-device`.
  It's sandboxed to those paths and reads its settings only from root-owned `/etc/alpr-device`.
- An update can't change the systemd units. A release that needs a unit change must say so in
  its notes, and you rerun `install-updater.sh`.
- A failed health check marks a version bad even if the real cause was, say, a loose camera
  cable. `--force` retries it.
