# Dash-mounted ALPR device (MVP)

Software for a windshield-mounted plate reader that feeds the crowdsourced backend in
`../alpr-backend`. It reads plates on the device, tags each with time and GPS, keeps a small
local queue, and uploads to the driver's contributor account when it has a network: home
WiFi, a phone hotspot, or the phone companion app over Bluetooth.

**What leaves the device:** the sighting as text (plate, OCR confidence, UTC time, lat/lon, state)
and, unless photos are turned off with `--no-photos`, one small photo per plate: a crop of the
vehicle around the plate, at most 640 px wide, **with every detected face blurred on the device
before the photo is saved**. Full frames and video are never written to disk or uploaded. Photos
go over HTTPS only (never Bluetooth), sit in the local queue only until they're uploaded, and only
the latest photo of each plate is kept. The server checks every photo for faces again.

```
camera ─► plate detector + OCR ─► multi-frame consensus ─► GPS fix + GPS time ─► geofence ─► SQLite queue
(Picamera2 / webcam / video)   (fast-alpr, ONNX)     (3 agreeing frames,          (fresh fix,      (ME NH AR GA     (dedupe, 21-day
                                                      mean conf ≥ 0.80)            hdop ≤ 5)        + 2 km border)   purge)
                                                                                                                      │
                                    POST /v1/sightings (X-API-Key) ◄── home WiFi / phone hotspot ◄────────────────────┤
                                    POST /v1/sightings (app's login) ◄── phone app ◄── BLE relay ◄────────────────────┘
```

## Try it on a laptop (no hardware)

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

Phone relay, simulated over TCP (the real app uses BLE, see `docs/PHONE_PROTOCOL.md`):

```bash
echo '{"backend_url":"http://unreachable:9","ble_relay_port":8765}' > $ALPR_HOME/config.json
.venv/bin/python -m phone_companion.relay_sim --device 127.0.0.1:8765 \
    --backend http://localhost:8000 --api-key "$(cat /tmp/alpr-home/api_key)" &
.venv/bin/python -m device sync      # {"via": "phone", "sent": N, ...}
```

Other commands: `python -m device status | sync | purge`.

## Automatic updates

Devices install new versions from this repository's GitHub releases on their own, only when the
car is parked and online, and only releases signed with the offline release key. A version that
doesn't come up is rolled back. Local settings, the queue and the API key are never touched.
Setup, shipping a release, and how anyone can audit one: [docs/UPDATES.md](docs/UPDATES.md).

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

## Camera tuning for driving

Defaults in `config.py`, all overridable in `$ALPR_HOME/config.json`:

- **Fixed fast shutter, automatic gain.** `shutter_us` = 1000 (1/1000 s) stops motion blur on
  parked cars at about 30 mph. Auto-exposure is off; a gain loop raises sensor gain (up to `max_gain`) in dim
  light instead of slowing the shutter. Expect noisier images rather than blurred ones.
- **Full resolution, detection on a crop.** The camera runs its full 12 MP sensor mode, and the
  image processor crops it to `roi` (default: the lower-middle 60% x 45% band where the car ahead,
  the next lanes and parked cars appear) at native resolution. Plates there keep every pixel
  instead of being shrunk with the whole frame. On synthetic test plates, plates about 130 px wide were
  read from the crop but missed when the full frame was scaled to 1080p.
- **Fixed focus** at about 6.7 m (`lens_position` 0.15), since autofocus can't chase passing plates.
- **No frame-rate cap** (`process_fps` 0): it processes the newest frame as soon as the last one is
  done. Video files are still sampled at 5 frames/s of video time.
- `--full-frame` turns the crop off; `--field-log` records read rates for a test drive
  (see [docs/FIELD_TEST.md](docs/FIELD_TEST.md)); lens and night upgrades are in
  [docs/HARDWARE.md](docs/HARDWARE.md).

## Product rules, and where they're enforced

| Rule | Where |
|---|---|
| No full frames or video leave the device | Frames stay in memory (`capture.py`, `agent.py`). The only image kept is one vehicle crop per confirmed plate (`photo.py`, ≤640 px, no EXIF), stored in the queue's `photos` table until uploaded, then deleted; a newer photo of the same plate replaces an unsent older one. The sighting upload payload is a fixed set of text fields (tested). |
| Faces are blurred before a photo exists | `faces.py` runs the YuNet face detector on the full-resolution crop, pixelates and blurs every face it finds (tuned to over-blur), keeps the plate sharp, and only then is the JPEG made. Unblurred pixels never reach the queue, the disk or the network. If the detector can't run, no photo is kept; the text sighting still is (fail closed, tested). The backend re-checks every photo it receives. |
| 21-day local retention | `Store.purge` deletes anything older than 21 days whether or not it was uploaded; it runs hourly. Uploaded rows are deleted sooner, once they're past the 10-minute dedupe window. SQLite `secure_delete` overwrites deleted rows. |
| No collection in ME, NH, AR, GA | `geofence.py`: offline state lookup from bundled Census-derived outlines. Recognition doesn't even run inside those states, and any read within 2 km of their border is dropped. Points outside any US state are dropped too (fail closed). List is `blocked_states` in config. |
| Uploads go to the device's contributor account | `register` stores the account's API key in `$ALPR_HOME/api_key` (mode 0600). Over BLE, the phone uploads with its own login to the same account; the key never crosses Bluetooth. A rejected key stops sync and keeps the data. |
| Don't upload junk or repeats | 3-frame consensus at ≥0.80 confidence; local dedupe uses the backend's rule (same plate, 10 min, 200 m); each row's UUID is the backend's `client_report_id`, so retries are idempotent; sightings older than the backend's 3-day limit are marked expired instead of retried forever. |
| Trustworthy time and place | Needs a GPS fix under 3 s old with HDOP ≤ 5. The sighting's time is the satellites' UTC time from that fix (plus the fraction of a second since it arrived), never the system clock, so no RTC battery is needed. No GPS time, no record. The 21-day purge and the 3-day upload limit also run on GPS-corrected time, so a wrong system clock can't keep data longer. On the Pi, gpsd + chrony also set the system clock from GPS. |

## Layout

```
device/
  agent.py          pipeline + background sync/purge loop
  capture.py        Picamera2 (fixed shutter, gain loop, ROI crop), webcam, or video file
  recognizer.py     fast-alpr wrapper, plate normalisation (same rule as backend)
  consensus.py      multi-frame voting
  gps.py            gpsd + NMEA serial readers (GPIO UART or USB), simulated route, static, gps-check verdicts
  geofence.py       offline US state lookup + blocked states
  store.py          SQLite queue, dedupe, retention, latest photo per plate
  photo.py          vehicle crop around the plate, face blur, small JPEG without EXIF
  faces.py          on-device face detection (YuNet, data/) and irreversible blurring
  led.py            status LED on GPIO17 (pin 11): blinks on each confirmed plate
  fieldlog.py       per-frame read-rate log and report for test drives (no plate text)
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
docs/HARDWARE.md               why this hardware, Amazon shopping list, assembly, Pi setup
docs/PHONE_PROTOCOL.md         tethering and BLE relay protocol for the app developer
docs/FIELD_TEST.md             first test drive: how to run it and read the results
docs/UPDATES.md                automatic updates, release signing, auditing
```

## Known gaps

1. **Not yet run on a real Pi, camera or GPS.** Laptop paths are tested; the Picamera2 and
   gpsd code follows their documented APIs but hasn't touched hardware. The camera settings
   (1/1000 s, gain loop, ROI, focus) are reasoned defaults; the field test is how to tune them.
   The ROI benefit was checked only on synthetic plates. The GY-GPS6MV2 path (GPIO UART,
   `gps-check`) is tested against recorded-style NEO-6M sentences, not a real module yet.
2. **Accuracy on real roads is unmeasured.** The demo clip is synthetic. fast-alpr's global OCR
   model reads US plates, but it won't tell you the state, so `plate_region` is not sent.
   Night reads depend on headlights; an IR illuminator plus the NoIR camera is the upgrade.
3. **BLE peripheral is a scaffold.** The protocol, chunking and relay logic are tested over
   TCP; the `bless` GATT layer and pairing security need hardware and the companion app.
4. **Face blurring misses some faces.** YuNet finds frontal and partly turned faces down to about
   10 px; faces seen from the side or behind, heavily shadowed or tiny may not be found. It is set
   to over-blur, the crop keeps little beyond the vehicle, and the server checks again, but test
   it on real footage before selling photos.
5. **The backend should enforce the same geofence.** Its rules file doesn't block ME, NH, AR
   or GA yet, and it trusts the `jurisdiction` the device sends. Add those states to
   `jurisdiction_rules` with `allow_collection: false`, and reverse-geocode server-side
   (already on the backend's to-do list).
6. **Device identity is just an API key on the SD card.** Anyone who pulls the card can
   upload as that contributor. Next: per-device keys the contributor can revoke, ideally
   kept in a secure element.
7. **Geofence outlines are simplified**, which is why there's a 2 km border buffer. Counsel
   should confirm the blocked-state list and whether a buffer is enough.

## License

Copyright (C) 2026 the dalpr-device contributors.

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
Public License as published by the Free Software Foundation, version 3 or (at your option) any later version.
It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied
warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for details.

Third-party components keep their own licenses. The face detector `device/data/face_detection_yunet_2023mar.onnx`
is YuNet from the OpenCV Model Zoo, MIT license (see `device/data/YUNET_LICENSE.txt`). The plate detector weights that fast-alpr downloads at run
time are not part of this repository; their license is unclear (see the open-image-models project).
