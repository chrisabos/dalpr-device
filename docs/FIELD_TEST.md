# First field test: a daytime drive past parked cars

Goal: find out how often the device actually reads plates on real streets, at which speeds,
and what's limiting it (range, blur, light or CPU). Takes about 30 minutes.

## Before you go

1. Device assembled and set up per [HARDWARE.md](HARDWARE.md). Park outside with a clear view of
   the sky and run `sudo -u alpr /opt/alpr-device/.venv/bin/python -m device gps-check` until it
   says `OK: fix`. The very first fix of a new GPS module can take 15 minutes; do this the day before.
2. Check the camera aim at home. Park facing another car about 5 m away and run:
   ```bash
   sudo systemctl stop alpr-device
   cd /opt/alpr-device && sudo -u alpr env ALPR_HOME=/var/lib/alpr-device \
     .venv/bin/python -m device run --source picam --gps gpsd --no-sync --field-log /tmp/aim.csv
   ```
   After about 30 seconds stop it (Ctrl-C) and run `python -m device fieldreport /tmp/aim.csv`. You
   want `frames_with_plate_pct` near 100 and `confirmed_plates` ≥ 1. If not, the plate is
   probably outside the search area (the camera's whole width, minus the top and bottom tenth):
   re-aim the camera so plates sit near the middle of the photos.
3. Pick a route **outside ME, NH and AR** (the device won't run there) with lots of
   parked cars: a residential street, a parking lot aisle, a downtown block.

## The drive

Start the field log, then drive normally:

```bash
sudo -u alpr env ALPR_HOME=/var/lib/alpr-device .venv/bin/python -m device run \
  --source picam --gps gpsd --field-log /var/lib/alpr-device/drive1.csv
```

(Or add `--field-log` to `ExecStart` in the systemd unit for the day.) Drive three passes of the
same stretch so you can compare speeds:

| Pass | Speed | What it tests |
|---|---|---|
| 1 | 10-15 mph | best case for parked cars |
| 2 | 25-30 mph | normal residential speed; blur limit for a 1/1000 s shutter |
| 3 | following traffic, any speed | the car ahead in your lane |

For one pass, have a passenger count the parked cars whose plates face you. That count is your
ground truth for the read rate.

Don't touch the device while driving.

## Read the results

First check that the drive saved anything at all (works without `--field-log` or the journal):

```bash
cd /opt/alpr-device && sudo -u alpr env ALPR_HOME=/var/lib/alpr-device .venv/bin/python -m device drives
```

If it says plates were dropped for `no_gps_fix` or that GPS never had a usable fix, fix the GPS first
(`gps-check`; HARDWARE.md). Then, for the field log:

```bash
.venv/bin/python -m device fieldreport /var/lib/alpr-device/drive1.csv
```

| Field | What it tells you | Rough target for a first test |
|---|---|---|
| `fps` | frames processed per second | ≥ 4 |
| `infer_ms_p50` / `_p95` | time per frame in recognition | < 250 ms |
| `frames_with_plate_pct` | how often a plate was detected at all | depends on traffic |
| `valid_reads_pct_of_detections` | detected plates that OCR could read | > 50% |
| `confirmed_plates` | reads that passed the 3-frame check and were queued | compare with your count |
| `confirmed_per_km` | throughput | |
| `by_speed` | detections and confirmed reads per speed band | |
| `by_focus` | frames, detections and confirmed reads per focus distance (one row, 9 m, unless `focus_mode` is `"speed"`) | |
| `gain_p50`, `gain_max` | camera gain; if `gain_max` hit `max_gain` (16), it got too dark | |

**Read rate** for the counted pass = `confirmed_plates` in that pass ÷ cars counted. The log has
no plate text. Each confirmed read has a short hash in `confirmed_ids` instead, so you can see
whether the same car was confirmed twice without the log turning into a plate list.

## What to change

| Symptom | Likely cause | Try |
|---|---|---|
| Plates detected, few valid reads, worse at speed | motion blur | `"shutter_us": 500` (gain will rise) |
| Few detections beyond the car ahead, or in the next lane | plates too small for the detector, or outside the `roi` | [Bigger detector](#bigger-detector); then lens upgrade A or B in HARDWARE.md |
| Many `reads_cut_off` in the drive log | plates sit at the edge of the `roi`: camera aimed too low or too high | re-aim so plates sit near the middle of the photos |
| Parked cars or the next lane missed only at speed | each side is read only every fourth frame | raise `fps` (next row); compare the `view` column in the field log |
| With `"focus_mode": "speed"`: `by_focus` shows one distance confirming almost nothing | focus aimed past what the camera resolves | lower `focus_far_m`, or change `sweep_distances_m` |
| `fps` < 3 | CPU-bound | `"detector_model": "yolo-v9-t-256-license-plate-end2end"`, smaller `roi`, or the AI HAT+ |
| Many valid reads, few confirmed | reads below `min_confidence` | lower `min_confidence` a little (more OCR errors get through) |
| Wrong plates confirmed (one character off) | OCR slips, mostly on cars read in only one frame | `"ocr_large_model": true` (needs internet once to download; watch `fps`), or `"min_frames": 2` or `3` (plates seen only briefly are missed) |
| Plates blurry in dry daylight, even parked | lens focuses somewhere else than it is told | [Check the focus](#check-the-focus) |
| Night plates smeared sideways | shutter too slow for the speed | `"night_shutter_us": 2000` |
| Night plates dark and grainy | too little light | `"night_shutter_us": 8000` (more motion blur); then the night upgrade in HARDWARE.md |
| `gain_max` = 16 in daylight | lens dirty or camera behind a tinted windshield strip | clean, re-aim below the tint band |

Change one thing per drive, so you know what helped. While the server tunes the camera (`device/tuning.py`), it
changes `shutter_us`, `target_luma`, `lens_position`, `vote_frames` and the OCR settings itself, and sends `min_confidence` too, so set
`"server_tuning": false` before testing those by hand.

### Check the focus

The lens is told to focus at 9 m, but lenses differ a little. Park in dry daylight with the camera
facing something detailed about 10 m (33 ft) away, such as a sign, bricks or a parked car, then:

```bash
sudo systemctl stop alpr-device
dalpr focus-check --distance 10
sudo systemctl start alpr-device
```

It moves the focus through its range, measures sharpness, and says whether the lens is off and by how
much. No picture is kept. Add `--save` to correct for it from then on (`lens_offset` in `config.json`).

### Bigger detector

The software looks for plates across the camera's full width, one part per frame: the road ahead,
the left, the road ahead, the right. The detector shrinks each part to 384 px, where a plate needs
to be about 14 px wide to be found reliably. This drop-in uses the 640 px detector instead, to find
plates further away. Not yet road tested. It takes roughly 2.4 times as long per frame (measured on
a PC), so check `frames/s processed` in the journal. Install it while online: the new model
downloads at the first start.

```bash
sudo mkdir -p /etc/systemd/system/alpr-device.service.d
sudo tee /etc/systemd/system/alpr-device.service.d/detector.conf << 'EOF'
[Service]
Environment=ALPR_DETECTOR_MODEL=yolo-v9-t-640-license-plate-end2end
EOF
sudo systemctl daemon-reload && sudo systemctl restart alpr-device
```

To undo it, delete `detector.conf` and run the last line again. If you installed the older
`wide.conf` trial, delete it first: from 0.13.0 on, its settings replace the wider search area.

## Training photos

To help train our own plate finder and reader, the camera can keep one whole picture about once a
minute while you drive:

```bash
dalpr training-photos on      # or: on --every 120, off, or nothing to see the setting
sudo systemctl restart alpr-device
```

They upload after the plates, over WiFi or a hotspot, at roughly 1 to 4 MB each: about 60 to
240 MB per hour of driving, most at night, when pictures are noisy. Mind that on a phone plan. Up to 300 wait on the
camera (about 1 GB at most); after that the oldest is dropped.
A photo is taken only with a GPS lock and only if the car has moved since the last one. `dalpr status` shows
how many are waiting (`training_photos_waiting`), and `dalpr drives --json` how many were uploaded.

## Afterwards

The queue uploads as usual when you're back on WiFi. The field log stays on the device; delete
it when you're done (`rm /var/lib/alpr-device/drive*.csv`). It holds locations and times but no
plates.
