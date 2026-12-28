# Developing dalpr-device

Run the software on a laptop with no hardware, run the tests, and find your way around the code.

## Try it on a laptop (no hardware)

Clone [dalpr-backend](https://github.com/chrisabos/dalpr-backend) next to this repository first. The commands below call it `../alpr-backend`; use `../dalpr-backend` if you kept its repository name, and point the integration tests at it with `ALPR_BACKEND_DIR=../dalpr-backend`.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python tools/make_demo_video.py demo/demo.mp4      # synthetic clip, 3 passing plates

# terminal 1: the backend
cd ../alpr-backend && ADMIN_API_KEY=dev ../alpr-device/.venv/bin/uvicorn app.main:app

# terminal 2: the device
export ALPR_HOME=/tmp/alpr-home
.venv/bin/python -m device register --backend http://localhost:8000 --email driver@example.com
.venv/bin/python -m device run --source demo/demo.mp4 --sim-gps demo/route.csv
#   queued 7ABC123 conf=1.00 TX (30.26727,-97.74307)
#   queued KXT4821 ...   queued BHN2047 ...
#   sync: {'via': 'http', 'sent': 3, 'results': {'accepted': 3}}
.venv/bin/python -m device run --source demo/demo.mp4 --sim-gps demo/route_georgia.csv
#   "skipped": {"frames_in_blocked_state": 60}   <- geofenced, nothing recorded
.venv/bin/python -m device run --source 0 --sim-gps demo/route.csv   # your webcam
```

Phone relay, simulated over TCP (the real app uses BLE, see [PHONE_PROTOCOL.md](PHONE_PROTOCOL.md)):

```bash
echo '{"backend_url":"http://unreachable:9","ble_relay_port":8765}' > $ALPR_HOME/config.json
.venv/bin/python -m phone_companion.relay_sim --device 127.0.0.1:8765 \
    --backend http://localhost:8000 --api-key "$(cat /tmp/alpr-home/api_key)" &
.venv/bin/python -m device sync      # {"via": "phone", "sent": N, ...}
```

Other commands: `python -m device status | sync | purge`.

## Tests

```bash
.venv/bin/python -m pytest -q        # 90 tests, about 3 s
```

They cover the geofence (each blocked state, the border buffer, outside-US), consensus,
the queue (dedupe, retention purge, expiry, idempotent retry, no image columns), NMEA
parsing (including a NEO-6M cold start, and the serial reader reopening after an error), the
`gps-check` command and its diagnoses, picking the GPIO serial port for a Pi 5 or Pi 4, the pipeline's refusal cases (no fix, stale fix, poor precision, no GPS time, blocked
state), sync failover and auth handling, the BLE chunk codec, the phone relay end to end,
and an integration run against the real backend app in-process (upload lands in the
contributor's account and a verified buyer can then find it). The integration tests
expect `alpr-backend` next to this folder, or set `ALPR_BACKEND_DIR`.

## Layout

```
device/
  agent.py          pipeline + background sync/purge loop
  capture.py        Picamera2 (fast shutter, slower only in the dark; gain loop, ROI crop), webcam, or video file
  focus.py          `focus-check`: measures how far the lens is from where it is told to focus
  recognizer.py     fast-alpr wrapper, plate normalisation (same rule as backend)
  consensus.py      multi-frame voting
  gps.py            gpsd + NMEA serial readers (GPIO UART or USB), simulated route, static, gps-check verdicts
  geofence.py       offline US state lookup + blocked states
  store.py          SQLite queue, dedupe, retention, latest photo per plate
  photo.py          vehicle crop around the plate, face blur, small lossless PNG without EXIF
  scene.py          full photo for police: every other plate and all faces blurred, on a background thread
  training.py       whole-picture training photos about once a minute (off by default)
  faces.py          on-device face detection (YuNet, data/) and irreversible blurring
  led.py            status LED on GPIO17 (pin 11): minute heartbeat, plate flashes, upload flashing
  fieldlog.py       per-frame read-rate log and report for test drives (no plate text)
  looks.py          is a plate clear, small, dark, washed out or blurred in the picture
  sun.py            day or night from date, time and position, for the settings test
  sync.py           HTTP transport, phone relay transport, failover
  relay_protocol.py BLE message chunking
  ble_peripheral.py BLE GATT server (untested scaffold, needs a Pi)
  updater.py        signed updates from GitHub releases: idle check, install, health check, rollback
  release.py        reproducible release tar, manifest, SSH signature checks
  activity.py       heartbeat file for the updater (version, times, speed; no plates or position)
  __main__.py       CLI
phone_companion/relay_sim.py   phone side of the relay (stand-in for the app)
deploy/alpr-device.service     systemd unit
deploy/alpr-update.*           update service + timer; install-updater.sh sets a Pi up for updates
deploy/allowed_signers         the release public key devices trust
tools/make_release.py          build + sign a release (or rebuild one to audit it)
tools/make_parts.py            rebuild docs/PARTS.md and the README parts table from docs/parts.csv
enclosure/                     3D-printable case: STLs, CadQuery source, renders
docs/BUILD.md                  step-by-step build guide for a home builder
docs/PARTS.md                  parts list (generated from docs/parts.csv)
docs/HARDWARE.md               why this hardware, camera upgrades, wiring, Pi setup
docs/PHONE_PROTOCOL.md         tethering and BLE relay protocol for the app developer
docs/FIELD_TEST.md             first test drive: how to run it and read the results
docs/UPDATES.md                automatic updates, release signing, auditing
```

