# dalpr-device: a DIY license plate reader that pays the people who run it

**dalpr** (distributed ALPR) is an automatic license plate reader you build yourself from about
$200 of off-the-shelf parts and a 3D-printed case. It rides on your windshield, reads the plates of
cars you pass while you drive, tags each one with GPS time and position, and uploads them to the
dalpr network. Only verified police agencies can search those sightings. The public, private
investigators and data brokers can't. When a police department looking for a stolen car pays to find
out where it was last seen, **the driver whose device saw it gets paid**. That is the plan; it isn't
switched on yet:

> **Driver pay isn't open yet: signing up and running a camera is unpaid for now.** We're testing on the
> road and still building the payment system. We'll say so here when driver pay opens. The only drivers
> being paid today are a few we've invited to our pilot, under their own agreement with us.

Plate readers today are owned by a few companies and agencies, which sell or share what their
cameras collect. dalpr spreads the cameras out to ordinary drivers, pays them for what they
contribute, and puts the privacy rules in open-source code that anyone can read and check, rather
than in a policy document.

This repository is the **device**: its software, the 3D-printable enclosure, and the guide to
building one at home. The server it uploads to is
[dalpr-backend](https://github.com/chrisabos/dalpr-backend).

![The enclosure](enclosure/renders/pi4_overview.png)

- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Privacy and the rules built into the code](#privacy-and-the-rules-built-into-the-code)
- [Where you can use it](#where-you-can-use-it)
- [What you need to buy](#what-you-need-to-buy)
- [Building one at home](#building-one-at-home)
- [Using it day to day](#using-it-day-to-day)
- [How you get paid](#how-you-get-paid)
- [FAQ](#faq)
- [For developers](#for-developers)
- [Known gaps](#known-gaps)
- [License](#license)

## What it does

- **Reads plates on the device.** A Raspberry Pi runs an open plate detector and OCR model on
  every camera frame. Nothing is streamed: frames are processed in memory and thrown away.
- **Only keeps plates it is sure of.** A plate counts once it is read with a confidence of 0.70
  or more. When a car is read in several frames, the readings vote and the winner is saved. One good
  frame is still enough by default; set `min_frames` to 2 or 3 to require the same reading on several.
- **Sees past plate artwork.** Each plate is read in color and through the red channel, which fades
  art like Georgia's peach, and the more confident reading is kept.
- **Stamps each plate with satellite time and position.** A small GPS module supplies both, so a
  sighting's time can't be faked by changing the Pi's clock. No fix, no record.
- **Respects state lines.** It knows, offline, which US state it is in, and doesn't read plates at
  all in states where collection is off (today ME, NH and AR, plus 2 km around them).
- **Queues and uploads.** Sightings wait in a small SQLite queue and
  upload over home WiFi or a phone hotspot when the device is in range. Nothing is kept on the
  device for more than 21 days, uploaded or not.
- **Optionally sends one small photo per plate**, with every face blurred on the device before the
  photo even exists, so the agency can check the read was right.
- **Sends police the full photo too.** One picture of everything the camera saw, about 250 KB, for each
  saved plate, so an agency can see where the car was. Only that car's plate stays readable: the
  camera blurs every other plate and every face it finds first. Turn it off with `--no-scene-photos`.
- **Can help train the plate reader, if you turn it on.** `dalpr training-photos on` sends one whole
  picture about once a minute while driving, faces blurred, with no time or position. Off by default.
- **Updates itself**, safely: only signed releases from this repository, only when the car is parked,
  with automatic rollback.
- **Shows you what it's doing** with one colour LED in the back of the box: a short green blink
  once a minute while all is well, two quick green flashes for each plate saved, yellow flickers
  when it has no GPS, fast cyan flashing while it uploads, red for a plate it couldn't save.

## How it works

```
                     ┌──────────────────────── on your windshield (Raspberry Pi) ────────────────────────┐
 camera frame ─────► │ plate detector + OCR ─► plate confirm   ─► GPS fix + satellite time ─► geofence │
 (Camera Module 3)   │   (fast-alpr, ONNX)       (conf ≥ 0.70)        (fresh, HDOP ≤ 5)          (blocked  │
                     │                                                                           states)  │
                     │                         face-blurred vehicle photo ─► SQLite queue (21-day max) ◄─┘
                     └───────────────────────────────────────────────────────────────┬────────────────────┘
                                                                                     │ HTTPS, when WiFi
                                                                                     ▼ or a hotspot is in range
                     ┌──────────────────────────────── dalpr-backend (server) ───────────────────────────┐
                     │ checks: state from GPS, rate limits, duplicates, impossible-speed fraud check     │
                     │ stores the sighting in your contributor account; re-blurs faces in the photo      │
                     │                                                                                   │
   police lookup ──► │ "where was plate ABC123 last seen?" ─► one latest sighting, audited, paid ────────┼──► your earnings
  police agency  ──► │ "tell us when stolen plate XYZ789 shows up" ─► alert on the next match           │
                     └───────────────────────────────────────────────────────────────────────────────────┘
```

**On the device.** The camera runs its full 12 MP sensor at a fast 1/1000 s shutter (so passing
plates don't blur; down to 1/250 s in the dark), crops to the band of the image where plates actually appear (the car ahead,
the next lanes, parked cars), and hands that crop at full resolution to the plate detector. Focus
is fixed so that everything from 5 to 50 m is sharp. Each plate that passes the 3-frame vote is checked against a fresh GPS fix and the
geofence, then written to the local queue with the satellites' UTC time. A Pi 4 manages about
3-4 frames a second; a Pi 5 about 5.

**Uploading.** Every 30 seconds while it runs, the device tries to reach the server. At home it uses your WiFi; on the road it can use your phone's hotspot. Each
sighting carries a random ID, so a retry never double-counts. Sightings older than 3 days are no
longer accepted and expire on the device.

**On the server.** The [backend](https://github.com/chrisabos/dalpr-backend) works out the state
from the GPS position itself (it ignores what the device claims), refuses blocked states again,
drops repeats (same plate within 10 minutes and 200 m), and flags sightings that imply impossible
travel speeds. An agency never gets a history of where a car has been: a lookup returns **only the
plate's single most recent sighting**, and only if it is less than 21 days old. Every lookup needs
an approved purpose and a case reference, and every view is written to a tamper-evident audit log.

**Police alerts.** A verified police agency can ask to be told the next time a plate on its
hotlist (stolen car, Amber Alert, warrant) is seen. Your device doesn't know which plates are
wanted and the upload response is identical either way.

## Privacy and the rules built into the code

These are enforced in this repository's code and tested, so you don't have to take anyone's word
for them.

| Rule | Where |
|---|---|
| No video | Frames stay in memory (`capture.py`, `agent.py`). By default two images are kept per saved plate, both deleted once uploaded: a vehicle crop (`photo.py`, ≤640 px) and the full photo (`scene.py`, ≤1600 px). Neither has EXIF; a newer photo of the same plate replaces an unsent older one. The sighting upload is a fixed set of text fields (tested). Turn photos off entirely with `--no-photos`. |
| Only the plate police searched for is readable | Each saved plate gets its own copy of the full photo, with every other plate found in it blurred, whether it was read or not (`scene.py`). A second look at a lower threshold catches plates the reader passed over. Neighbours' plates in the vehicle crop are blurred as well. If either blur can't run, there is no full photo. Only police agencies and the operator's staff can open full photos, every view is logged, and they are deleted with the sighting. |
| Training photos are off until you turn them on | With `dalpr training-photos on`, one whole picture about once a minute at full size is face-blurred and queued, then deleted here once uploaded (`training.py`). Only while the car is driving with a GPS lock, never in or near a blocked state. The upload names the state, so its rules can be applied, and says whether it was day or night, the picture's settings, where the plate finder saw plates, and a random number shared by the photos of one drive. It carries no plate text, time or position; the server doesn't store the state or whose camera it was. Other cars' plates stay readable in the picture. `dalpr training-photos off` stops it. |
| Faces are blurred before a photo exists | `faces.py` runs the YuNet face detector on the crop, pixelates and blurs every face (tuned to over-blur), keeps the plate sharp, and only then makes the photo. If the detector can't run, no photo is kept (fail closed). The server re-checks every photo, and is told where the plate is so it keeps that sharp too. |
| 21-day local retention | `Store.purge` deletes anything older than 21 days, uploaded or not, every hour. Uploaded rows go sooner. SQLite `secure_delete` overwrites deleted rows. |
| No collection in ME, NH, AR | `geofence.py`: offline state lookup from bundled Census outlines. Recognition doesn't even run inside those states, any read within 2 km of their border is dropped, and points outside any US state are dropped (fail closed). |
| Trustworthy time and place | A GPS lock means a fix under 3 s old with HDOP ≤ 5, and the sighting's time is the satellites' UTC time. Without a lock the plate is still saved at the **last known coordinate** (the geofence checks that spot too), flagged `gps_locked: false` with `gps_fix_age_s`, the age of that coordinate. The last good fix is kept on disk, so this works after a restart too. With no coordinate at all, nothing is read. `upload_without_gps_lock: false` restores the strict rule. |
| No junk or repeats | one read at ≥0.70 confidence by default (`min_frames`, `min_confidence` raise it), up to 3 reads of a car vote on the text (`vote_frames`); local dedupe uses the server's rule (same plate, 10 min, 200 m); retries are idempotent. |
| Your camera key stays on the device | Pairing stores the camera's own key in `$ALPR_HOME/api_key` (mode 0600). The phone that pairs it never sees it, and it never crosses Bluetooth. |
| Only signed code runs | Updates must be signed with the project's offline release key; anyone can rebuild a release and check it matches ([docs/UPDATES.md](docs/UPDATES.md)). |

## Where you can use it

Plate-reader laws differ by state. The device ships with collection **off** in Maine, New
Hampshire and Arkansas, and within 2 km of their borders; drive there and it simply stops
reading (the LED goes quiet). The server enforces the same list. The list is a starting point
set out of caution, **not legal advice**, and may change as counsel reviews each state.

Also check your state's rules on windshield mounts. Most allow a small device behind the
rear-view mirror, outside the driver's view; some don't allow anything on the windshield, in which
case use the printed sun-visor clip.

## What you need to buy

The reference build is a **Raspberry Pi 4** with the **Camera Module 3**, a **NEO-6M GPS module**,
and a 3D-printed case, powered from the car's 12 V socket. That's the build this project is
tested on.

<!-- parts:begin -->

| # | Part | Buy | ~Price |
|---|---|---|---|
| P1 | Raspberry Pi 4 Model B (4 GB) | [Amazon](https://www.amazon.com/dp/B07TC2BK1X) | $55 |
| P2 | Raspberry Pi 4 heatsink + 30 mm fan kit | [Search Amazon](https://www.amazon.com/s?k=raspberry+pi+4+heatsink+fan+kit) | $10 |
| P3 | Raspberry Pi Camera Module 3 (standard lens) | [Amazon](https://www.amazon.com/dp/B0BRY6MVXL) | $27 |
| P4 | GY-NEO6MV2 / GY-GPS6MV2 GPS module (u-blox NEO-6M) with ceramic antenna | [Search Amazon](https://www.amazon.com/s?k=GY-NEO6MV2+GPS+module) | $10 |
| P5 | SanDisk High Endurance 64 GB microSD | [Amazon](https://www.amazon.com/dp/B07P3D6Y5B) | $13 |
| P6 | USB-C car charger (12 V socket) with a 5 V / 3 A USB-C port | [Search Amazon](https://www.amazon.com/s?k=usb+c+car+charger+5v+3a) | $12 |
| P7 | USB-C to USB-C cable 1 m (3 A rated) | [Search Amazon](https://www.amazon.com/s?k=usb+c+to+usb+c+cable+3a+3ft) | $8 |
| P8 | Windshield suction mount with 1/4-20 thread | [Amazon](https://www.amazon.com/dp/B0DWFJLDW4) | $10 |
| P9 | M2 / M2.5 / M3 countersunk + cap screw and nut assortment | [Amazon](https://www.amazon.com/dp/B0GR93P56C) | $15 |
| P10 | M2 self-tapping screw assortment | [Amazon](https://www.amazon.com/dp/B07VQZXGH2) | $8 |
| P11 | 1/4-20 stainless hex nuts | [Amazon](https://www.amazon.com/dp/B07D7Y65WK) | $7 |
| P12 | Female-to-female jumper wires 20 cm | [Search Amazon](https://www.amazon.com/s?k=dupont+jumper+wires+female+to+female+20cm) | $6 |
| P13 | 5 mm RGB LED, diffused, common cathode, with resistors | [Search Amazon](https://www.amazon.com/s?k=5mm+rgb+led+diffused+common+cathode+with+resistors) | $8 |
| P14 | ASA filament 1 kg (white or light grey) | [Search Amazon](https://www.amazon.com/s?k=ASA+filament+1.75mm+white) | $25 |
| P15 | Matte black PETG or ASA filament | [Search Amazon](https://www.amazon.com/s?k=matte+black+PETG+filament+1.75mm) | $22 |

**About $236** for the core build. Pi 5 parts, tools, optional extras and camera upgrades: [docs/PARTS.md](docs/PARTS.md).

_As an Amazon Associate the project earns from qualifying purchases. The links cost you nothing extra, and any listing that does the same job works just as well._

<!-- parts:end -->

You also need a 3D printer (or access to one), a soldering iron for four wires, and a microSD
card reader. Everything, including the Pi 5 option, tools, optional extras and camera upgrades
for longer range or night reads: **[docs/PARTS.md](docs/PARTS.md)**. Why each part was chosen:
[docs/HARDWARE.md](docs/HARDWARE.md).

## Building one at home

**Apply before you buy parts.** We add drivers a few at a time, and only an approved driver can pair a camera:
apply at [dalpr.com/drive](https://dalpr.com/drive/) and wait for our answer.

The full step-by-step guide, with photos of the printed parts and every command, is
**[docs/BUILD.md](docs/BUILD.md)**. It takes an afternoon plus print time, and needs no
programming. In short:

1. **Print the case** from [`enclosure/stl/pi4/`](enclosure/stl/pi4) (or `mvp/` for a Pi 5) in ASA
   or PETG, not PLA: a parked car's dash gets hotter than PLA can take. About 5-6 hours.
2. **Flash the microSD** with the ready-made dalpr image in Raspberry Pi Imager, with your home Wi-Fi
   in Imager's settings.
3. **Solder four wires to the GPS module**, and a resistor to each colour leg of the RGB status LED.
4. **Assemble**: camera to the front wall, Pi to the floor, GPS and antenna under the lid, wires
   onto the GPIO pins, LED into the hole in the rear wall, lid on, hood on.
5. **Add it from your phone** at home: plug it in, tap **Add camera** in the driver portal, open the
   camera's setup page and type the code. Add your phone's hotspot there too if you like.
6. **Mount it** behind the rear-view mirror, plug it into the 12 V socket, and drive. The first GPS
   fix outdoors takes 5-15 minutes, under a minute after that.
7. **Check your first drive** in the driver portal. Updates install themselves.

![Inside the box](enclosure/renders/pi4_inside.png)

## Using it day to day

Once it's set up you don't touch it. It starts when the car starts and stops when the car stops.

| LED | Meaning |
|---|---|
| one 1 s white flash | started |
| slow steady blue blinking (1 s on, 1 s off) | **not paired yet**: add it in the driver portal from a phone on the same Wi-Fi |
| three long green blinks | just paired |
| one short green blink every minute | **all good**: camera, GPS and location OK, reading plates |
| two quick green flashes | a plate was read **and saved** |
| one long red flash | a plate was read but **not saved** (`dalpr drives` says why) |
| three yellow flickers every 15 s | no GPS lock: still reading, saving plates at the last known spot (flagged). With no spot at all yet, not reading |
| fast steady cyan flashing | **uploading**. When it stops, it's safe to switch the car off |
| nothing at all | in or near a blocked state (ME, NH, AR): not reading, on purpose |

The blink patterns are the same with a single plain LED (older builds), just in one colour.

If you turned on SSH in Imager, these commands help (`dalpr` is a shortcut the image sets up):

```bash
dalpr drives          # what each drive read, saved and dropped, and why
dalpr status          # registration, queue, last run, miles and hours so far
dalpr focus-check     # does the lens focus where it should? (stop the service first)
dalpr gps-check       # satellites, fix, and what's wrong if there's none
dalpr led-test --colors   # check the LED wiring: red, green, blue, then white
journalctl -u alpr-device -f      # live log
```

To upload on the road, add your phone's hotspot on the camera's setup page: in the driver portal, tap
**Hotspot** next to the camera while it and your phone are on your home Wi-Fi. Otherwise everything
uploads when you get home.

The camera also keeps a daily tally of **miles driven, hours on, hours moving, hours reading plates and
plates read**, and sends it with the uploads; the driver portal shows it next to the camera. It is
totals only: no positions or routes (`device/metrics.py`). Hours moving include short stops such as red
lights: a stop of up to 5 minutes counts once the car drives on, and a longer one counts as parked.

**The server tunes the camera.** When the camera starts with internet, it fetches a few bundles of settings (shutter,
brightness, focus, how plates are read) and switches between them every 3 minutes. It reports how many plates each
bundle found and read, and the server keeps what works best, by day and by night apart. Only the settings and limits listed in `device/tuning.py`
can be changed this way: never where the camera may read, what is uploaded, or face blurring. To opt out,
set `"server_tuning": false` in `config.json`.

## How you get paid

> **Driver pay isn't open yet: signing up and running a camera is unpaid for now.** We're testing on the
> road and still building the payment system. We'll say so here when driver pay opens. The only drivers
> being paid today are a few we've invited to our pilot, under their own agreement with us.

This is how it will work once driver pay opens. You pair the camera with your **driver account** in the driver portal. Each sighting it uploads is
stored under that account. When a police agency pays to look up a plate and your sighting is the
one delivered, the sale price, minus the platform's fee, is credited to you. Earnings are held for a
short fraud and chargeback window, then you can cash out once you pass the minimum payout. Prices,
fees and payout thresholds are set by the network operator and shown in your account; the
[backend README](https://github.com/chrisabos/dalpr-backend#how-money-flows) explains the
mechanics.

What will earn: plates that someone later wants to find. Busy streets, parking lots and apartment
complexes see the most plates; the same car seen again by you within 10 minutes and 200 m doesn't
count twice. Uploads with impossible jumps in position are held for review, so spoofing doesn't pay.

You never see which agency looked up a sighting or why, and agencies never see who you are.

## FAQ

**Does it record video, like a dash cam?** No. Frames are processed in memory and dropped. The only
images kept are two stills per saved plate, one of the vehicle and one of the whole view, with faces
and other cars' plates blurred, plus training photos if you turn those on. You can turn
all of them off (`--no-photos`), or only the whole view (`--no-scene-photos`).

**Does it need the internet while I drive?** No. It reads offline and uploads later over WiFi.
A phone hotspot just gets data in sooner (sightings must reach the server within 3 days).

**How many plates will it read?** It depends on your route, your speed and light. Parked cars at
10-30 mph and the car ahead in traffic read best. The stock camera reads plates out to about 8-15 m;
the [camera upgrades](docs/HARDWARE.md#optional-camera-upgrades-range-and-night) reach 12-24 m.
At night it relies on headlights unless you add the infrared upgrade.

**Can I use a Raspberry Pi 5?** Yes, and it's faster. It needs 5 V at 5 A, so it's hardwired to a
fuse with a buck converter instead of the 12 V socket. See [docs/PARTS.md](docs/PARTS.md#building-on-a-raspberry-pi-5-instead).

**Can I use a USB GPS instead of soldering?** Yes: a VK-162 USB puck works with no wiring. Print
the enclosure with `gps="'usb'"` (see [enclosure/README.md](enclosure/README.md)).

**I don't have a 3D printer.** Any online print service can print the STL files in
[`enclosure/stl/`](enclosure/stl). Ask for ASA or PETG, in white or light grey.

**Will it drain my car battery?** No. It runs from a socket that switches off with the ignition.
(Keeping it alive for a few minutes after you park, to finish uploading, is covered in
[docs/UPS_OPTIONS.md](docs/UPS_OPTIONS.md).)

**What happens if someone steals the SD card?** They get at most 21 days of not-yet-purged sightings (usually far
less, since uploaded ones are deleted) and your device's API key, which the network operator can
disable. Per-device keys you can revoke yourself are on the to-do list.

**Can I check the code that's running on my device?** Yes. Every release can be rebuilt from this
repository and compared byte for byte; see [docs/UPDATES.md](docs/UPDATES.md#auditing-a-release).

## For developers

Run everything on a laptop with no hardware (a synthetic video and a simulated GPS route), run the
90 tests, and find your way around the code: [docs/DEVELOPING.md](docs/DEVELOPING.md).

| Doc | What's in it |
|---|---|
| [docs/BUILD.md](docs/BUILD.md) | Step-by-step home build |
| [docs/PARTS.md](docs/PARTS.md) | Parts list (generated from [docs/parts.csv](docs/parts.csv) by `tools/make_parts.py`) |
| [docs/HARDWARE.md](docs/HARDWARE.md) | Why this hardware, camera upgrades, GPS and LED wiring, Pi setup |
| [enclosure/README.md](enclosure/README.md) | Printing and assembling the case; parametric CadQuery source |
| [docs/FIELD_TEST.md](docs/FIELD_TEST.md) | Measuring read rates on a test drive and tuning the camera |
| [docs/UPDATES.md](docs/UPDATES.md) | Signed automatic updates, releasing, auditing a release |
| [docs/UPS_OPTIONS.md](docs/UPS_OPTIONS.md) | Backup power so uploads finish after you park |
| [docs/PHONE_PROTOCOL.md](docs/PHONE_PROTOCOL.md) | Phone hotspot and Bluetooth relay protocol for the companion app |

Contributions are welcome: open an issue or a pull request. Changes to the privacy rules above
need tests that prove the new behaviour.

## Known gaps

1. **Accuracy on real roads is still being measured.** The first devices are on the road now. The
   camera defaults are reasoned starting points; the [field test](docs/FIELD_TEST.md) is how to tune them.
2. **The plate OCR doesn't read the issuing state**, so sightings carry the plate text only.
3. **Night reads depend on headlights** unless you add the infrared camera and illuminator.
4. **The Bluetooth phone relay is a scaffold.** The protocol is tested over TCP; the real GATT layer
   needs the companion app, which isn't built yet. Use a phone hotspot for now.
5. **Face blurring can miss some faces** (side views, heavy shadow, very small). It over-blurs, the
   server checks again. Blurring other cars' plates in full photos can miss one too, and the server
   can't check that: in tests on 222 public car photos at four sizes, 1 of 856 plates was missed while
   still readable by software.
6. **Device identity is an API key on the SD card.** Per-device revocable keys are next.
7. **The geofence outlines are simplified**, hence the 2 km border buffer. Counsel should confirm
   the blocked-state list.
8. **The plate detector's weights** (downloaded by fast-alpr at run time) have an unclear license;
   see below.

## License

Copyright (C) 2026 the dalpr-device contributors.

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
Public License as published by the Free Software Foundation, version 3 or (at your option) any later version.
It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied
warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for details.

Third-party components keep their own licenses. The face detector `device/data/face_detection_yunet_2023mar.onnx`
is YuNet from the OpenCV Model Zoo, MIT license (see `device/data/YUNET_LICENSE.txt`). The plate detector weights that fast-alpr downloads at run
time are not part of this repository; their license is unclear (see the open-image-models project).

Amazon links in this repository may be affiliate links: as an Amazon Associate the project earns
from qualifying purchases, at no extra cost to you.
