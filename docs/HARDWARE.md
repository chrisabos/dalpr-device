# Hardware: reference build and shopping list

## Why this stack

| Choice | Why |
|---|---|
| **Raspberry Pi 5 (4 GB)** | Fast enough to run fast-alpr's ONNX models on the CPU at the 5 fps the pipeline needs (about 27 ms/frame on a 4-core laptop CPU; expect roughly 100-150 ms on a Pi 5, which is an estimate until measured on the board). Built-in WiFi and Bluetooth LE cover both upload paths. 4 GB is plenty; the models are about 11 MB. |
| **Camera Module 3 (standard, 75° diagonal)** | 12 MP Sony IMX708 with HDR, which helps with sun glare and headlights. The standard lens, not the Wide, puts more pixels on a plate 5-20 m ahead. Autofocus can be pinned to far focus in software. |
| **GY-GPS6MV2 GPS module (u-blox NEO-6M)** | A bare u-blox NEO-6M board with a 25 mm ceramic patch antenna. It talks NMEA at 9600 baud over the Pi's GPIO serial port (4 wires), sits inside the enclosure under the lid with the antenna looking up through a window, and has a backup battery so later starts get a fix in under a minute. It is also the clock: every sighting is stamped with the satellites' UTC time, and chrony sets the Pi's clock from it, so no RTC battery is needed. A **VK-162 USB puck** also works (plug-and-play on `/dev/ttyACM0`, and handy on a laptop); rebuild the enclosure with `gps="'usb'"` to get its USB-A opening back. |
| **Hardwired 12 V → 5 V 5 A USB-C** | A Pi 5 needs a steady 5 V; cigarette-lighter chargers sag during engine crank. A fuse tap on an ignition-switched circuit powers the device on and off with the car. |
| **High-endurance microSD** | Made for dash cams' constant writes. The queue is tiny, but the OS logs. |
| **No accelerator in the MVP** | CPU is enough at 5 fps. The Hailo AI HAT+ (13 TOPS) is the upgrade path if you want 15-30 fps or a second camera, but it needs the models compiled for Hailo, which is follow-up work. |

Nothing in this build records video. Frames are processed in memory and dropped; the only image kept
is one small crop of the vehicle around each confirmed plate (see `device/photo.py`), with faces blurred
on the device (`device/faces.py`), deleted once uploaded.

## Shopping list (Amazon)

Prices are approximate. Amazon blocks automated price checks, so these are typical prices
for each item, not quotes. Check the listing before buying.

### Core build, about $205

| # | Part | Amazon link | ~Price | Why this one |
|---|---|---|---|---|
| 1 | Raspberry Pi 5, 4 GB (board only) | [B0CPM3SM72](https://www.amazon.com/Raspberry-4GB-Single-Board-Computer/dp/B0CPM3SM72) | $70 | The computer. See above. |
| 2 | Official Raspberry Pi 5 Active Cooler | [B0CNW52ZMC](https://www.amazon.com/Official-Active-Cooler-Raspberry-Temperature-Controlled/dp/B0CNW52ZMC) | $10 | A parked car's dash gets past 60 °C; without a fan the Pi throttles. |
| 3 | Raspberry Pi Camera Module 3 (standard) | [B0BRY6MVXL](https://www.amazon.com/Raspberry-Pi-Camera-Module/dp/B0BRY6MVXL) | $27 | Plate camera. Get the standard, not Wide or NoIR. |
| 4 | Pi 5 camera cable, 22-pin to 15-pin, 300 mm | [B0CX1SFD44](https://www.amazon.com/waveshare-CSI-Cable-Pi5-Camera/dp/B0CX1SFD44) | $6 | The camera ships with a Pi 4-style cable that doesn't fit the Pi 5's smaller connector. |
| 5 | GY-GPS6MV2 / GY-NEO6MV2 GPS module (u-blox NEO-6M) with ceramic antenna | search "GY-NEO6MV2" | $8-12 | GPS fix and satellite time for every sighting. Wired to GPIO; see [GPS module](#gps-module-gy-gps6mv2). (Alternative: VK-162 USB puck, [B01EROIUEW](https://www.amazon.com/VK-162-G-Mouse-External-Navigation-Raspberry/dp/B01EROIUEW), $15, no wiring.) |
| 6 | SanDisk High Endurance 64 GB microSD | [B07P3D6Y5B](https://www.amazon.com/SanDisk-Endurance-microSDXC-Adapter-Monitoring/dp/B07P3D6Y5B) | $13 | OS + queue. Rated for dash-cam write loads. |
| 7 | 12/24 V → 5 V 5 A USB-C buck converter (2-pack) | [B0FVG5VW36](https://www.amazon.com/Step-Down-Converter-Adapter-Raspberry-Cellphone/dp/B0FVG5VW36) | $15 | Clean 5 V at the 5 A a Pi 5 wants. Spare for a second unit. |
| 8 | Add-a-circuit fuse tap kit (all blade sizes) | [B0H218L5BY](https://us.amazon.com/TMH-Circuit-Standard-Profile-Motorcycles/dp/B0H218L5BY) | $10 | Taps an ignition-switched fuse without cutting wires. Kit has every blade size, since cars differ. |
| 9 | Windshield suction mount, 1/4"-20 thread | [B0DWFJLDW4](https://www.amazon.com/ThtRht-Suction-Windshield-Camcorder-Recorder/dp/B0DWFJLDW4) | $10 | Holds the enclosure, which has a 1/4"-20 nut, behind the mirror. |
| 10 | M2/M2.5/M3 countersunk + cap screw and nut assortment | [B0GR93P56C](https://www.amazon.com/Metric-Assortment-Stainless-Washers-Countersunk/dp/B0GR93P56C) | $15 | Enclosure needs 4x M2.5x6, 6x M2.5x8 (hood + GPS brackets) and 4x M3x8 countersunk. |
| 11 | M2 self-tapping screw assortment | [B07VQZXGH2](https://www.amazon.com/Tapping-400Pcs-Screws-Assortment-Plastic/dp/B07VQZXGH2) | $8 | Enclosure needs 4x M2x5 self-tapping (camera board). |
| 12 | 1/4"-20 stainless hex nuts (20-pack) | [B07D7Y65WK](https://www.amazon.com/4-20-Stainless-Steel-Bright-Finish/dp/B07D7Y65WK) | $7 | Captive in the enclosure lid; the suction mount screws into it. |
| 13 | Female-to-female jumper wires (any 20 cm pack) | search "dupont jumper wires female" | $6 | GPS module to the Pi's GPIO pins. You need 4. A soldering iron is needed to attach them to the module. |
| | **Core total** | | **≈ $206** | |

### Using a Raspberry Pi 4 you already own

A Raspberry Pi 4 Model B (2 GB or more) works in place of the Pi 5. Skip items 1, 2 and 4 above
(Pi 5, Active Cooler and the Pi 5 camera cable), which takes about $86 off the core total:

- **Camera cable:** none to buy. The Pi 4 has the full-size 15-pin camera connector, so the cable
  that comes with the Camera Module 3 plugs straight in.
- **Cooling:** any heatsink + fan already fitted to the Pi 4 is fine. Measure its height above
  the board and set `cooler_h` when you build the enclosure (see the enclosure README).
- **Speed:** the Pi 4's CPU is roughly 2-3x slower than the Pi 5's, so expect about
  **2-4 fps** through the plate models instead of 5. This is an estimate until measured on the
  board. It's enough for parked and slow traffic and for oncoming cars at moderate speed, but
  fast cross traffic will be missed more often. Leave `process_fps` at 0 (as fast as the CPU
  allows).
- **Power:** the Pi 4 needs 5 V 3 A, so the 5 A buck converter has plenty of headroom.
- **Enclosure:** print the `pi4` variant. It moves the USB GPS opening to the Pi 4's middle USB
  stack and adds a relief for the audio jack. The GPS module goes inside the same way, and the box doesn't get taller for it.
- **GPS module:** wired the same way. If your fan is plugged into pins 4 and 6, power the GPS
  from pin 2 (5 V) and pin 14 (GND) instead. Its serial port is `/dev/serial0` on a Pi 4.

Plus the 3D-printed enclosure: STLs, print settings and assembly steps are in
[`../../alpr-enclosure/README.md`](../../alpr-enclosure/README.md). And a few zip ties for the cable lugs.

### Optional

| Part | Amazon link | ~Price | When you'd want it |
|---|---|---|---|
| Official 27 W USB-C power supply | [B0D2XQWFRK](https://www.amazon.com/Official-Type-C-Supply-Raspberry-Length/dp/B0D2XQWFRK) | $12 | Bench setup at home before it goes in the car. |
| Official Raspberry Pi RTC battery | [B0CND716CR](https://www.amazon.com/Raspberry-Pi-EB82184-RTC-Battery/dp/B0CND716CR) | $6 | Not needed: GPS supplies the time. Only useful if you want the Pi's clock right in the first minute after a cold start, before the GPS locks (nothing is recorded then anyway). |
| Raspberry Pi AI HAT+ (13 TOPS, Hailo-8L) | [B0DM956761](https://www.amazon.com/AI-HAT-Intelligence-Accelerator-8L-13TOP/dp/B0DM956761) | $70-110 | Higher frame rate or two cameras. Needs Hailo model compilation (not done yet). |

You also need a microSD card reader on your computer to flash the card, if you don't have one.

### Optional camera upgrades: range and night

With the stock Camera Module 3 (66° horizontal), a plate gets the ~130 pixels OCR needs out to
about **8-9 m** using the full-resolution center crop the software now uses by default. Buy the
core build first and do the [field test](FIELD_TEST.md); these are for when you know what's
limiting you. Each one changes a few config values, shown below; put them in
`$ALPR_HOME/config.json`.

**A. Longer range, same-size board (easiest).** An IMX477 sensor on a Camera Module 3-sized board,
with an M12 lens mount, plus a lens kit so you can try several focal lengths.

| Part | Amazon link | ~Price |
|---|---|---|
| Arducam HQ Camera, 12 MP IMX477, M12 mount, 25 x 24 mm board | [B0B1MN721K](https://www.amazon.com/Arducam-Raspberry-Camera-Distortion-Compatible/dp/B0B1MN721K) | $60 |
| Arducam M12 lens kit for 1/2.3" sensors (wide to telephoto) | [B088D85GGX](https://www.amazon.com/Arducam-Raspberry-Telephoto-CS-Mount-Cleaning/dp/B088D85GGX) | $50 |

Approximate plate range at 130 px (full resolution, IMX477 is 4056 px wide):

| Lens | Horizontal view | Range | Sees |
|---|---|---|---|
| Stock Camera Module 3 | 66° | ~8 m | car ahead, both neighbouring lanes, parked cars |
| 8 mm M12 | 43° | ~12 m | car ahead, neighbouring lanes |
| 12 mm M12 | 29° | ~18 m | mostly your lane and the next one |

Pick a lens with an aperture of f/2.8 or brighter (lower number); slow lenses (f/8) can't
work with a 1/1000 s shutter. Focus is manual: set it once at ~10 m and lock the ring.
Enclosure: use the case variant in `alpr-enclosure/stl/m12` (deeper lens boss), see the
"Camera upgrades" section of [`../../alpr-enclosure/README.md`](../../alpr-enclosure/README.md).

```json
{"capture_size": [4056, 3040], "lens_position": null, "roi": [0.1, 0.25, 0.8, 0.55]}
```

**B. Longest range (bigger).** The official Pi HQ Camera with a 16 mm C-mount lens.

| Part | Amazon link | ~Price |
|---|---|---|
| Raspberry Pi HQ Camera (IMX477, C/CS mount) | [B0BHF4D1QY](https://us.amazon.com/Raspberry-Pi-Camera-Compatible-CS-Mount/dp/B0BHF4D1QY) | $50 |
| Arducam 16 mm C-mount lens, manual focus and aperture | [B088GV5V8X](https://us.amazon.com/Arducam-C-Mount-Raspberry-Adjustable-Aperture/dp/B088GV5V8X) | $40 |

About 22° horizontal, so a plate gets 130 px out to roughly **24 m**: three times the stock
range, but it sees essentially only your own lane, so it's good for the car ahead and bad for parked cars.
Enclosure: use the case variant in `alpr-enclosure/stl/hq`. Remove the camera's tripod adapter and
fix the board with 4x M2.5 x 6 mm screws (in the screw assortment above); see the
"Camera upgrades" section of [`../../alpr-enclosure/README.md`](../../alpr-enclosure/README.md).

```json
{"capture_size": [4056, 3040], "lens_position": null, "roi": [0.0, 0.15, 1.0, 0.7]}
```

**C. Night reads.** Plates are retroreflective, so an infrared light next to the camera makes
them glow for an IR-sensitive camera.

| Part | Amazon link | ~Price |
|---|---|---|
| Raspberry Pi Camera Module 3 NoIR (standard lens) | [B0BRY3L9H7](https://www.amazon.com/Raspberry-Pi-Camera-Module-NoIR/dp/B0BRY3L9H7) | $27 |
| 850 nm IR illuminator, 12 V | [B01G6EDOO2](https://www.amazon.com/Univivi-Illuminator-Waterproof-Infrared-Security/dp/B01G6EDOO2) | $25 |

- The NoIR is the same board as the stock camera, so it uses the base enclosure files. It has no IR
  filter, so daytime colours look washed out; plates still read, but expect somewhat lower daytime
  accuracy. Run one camera or the other, or the NoIR only at night.
- The illuminator must sit **outside the cabin or pressed against the glass with a foam
  gasket**. Inside the car, its light reflects off the windshield straight into the camera.
  It runs from 12 V directly (a second fuse tap), not from the Pi.
- 850 nm LEDs glow faint red. Many states restrict red or non-standard forward-facing lights
  on vehicles. Check your state's vehicle lighting rules before using one on public roads.
  940 nm is invisible but has noticeably less range.
- At night, raise `max_gain` to its maximum and consider `"shutter_us": 1500`.


## Assembly

Print and assemble the case following [`../../alpr-enclosure/README.md`](../../alpr-enclosure/README.md). In short:

1. Stick the Active Cooler on the Pi and plug its fan into the FAN header. (Pi 4: use your
   existing heatsink and fan.)
2. Connect the camera with the 22-to-15-pin cable (contacts facing the board on the Pi end).
   (Pi 4: use the camera's own 15-pin cable, contacts facing the HDMI ports.)
3. GPS module: solder 4 wires to it and clamp it and the antenna under the lid with the two printed brackets (enclosure README, step 4), then
   plug the wires onto the GPIO pins as in [GPS module](#gps-module-gy-gps6mv2). (USB puck instead:
   plug it into a USB 2 port and put it on the dash near the windshield.)
4. Wiring in the car: fuse tap in an **ignition-switched** slot (radio or 12 V socket fuse,
   check your car's fuse map) → buck converter input (red to tap, black to a chassis
   ground bolt) → USB-C into the Pi. Keep the original fuse in the tap's lower slot and a
   5 A fuse in the upper one.
5. Mount behind the rear-view mirror, camera level, looking straight ahead, inside the wiper sweep.

## Pi setup

```bash
# Flash Raspberry Pi OS Lite (64-bit, Bookworm or later) with Raspberry Pi Imager.
# In Imager set hostname, your user, SSH, and your home WiFi.
sudo apt update && sudo apt install -y python3-venv python3-picamera2 python3-gpiozero python3-lgpio git
# GPS module on the GPIO serial port: hardware on, login console off (raspi-config > Interface
# Options > Serial Port: "login shell" No, "serial port hardware" Yes). Same thing, scripted:
sudo raspi-config nonint do_serial_cons 1 && sudo raspi-config nonint do_serial_hw 0
sudo reboot
# The port: Pi 5 = /dev/ttyAMA0, Pi 4 = /dev/serial0. (On a Pi 5, /dev/serial0 is the little
# debug connector, not GPIO pins 8/10.) USB puck instead: /dev/ttyACM0.
GPS_PORT=$( grep -q "Raspberry Pi 5" /proc/device-tree/model && echo /dev/ttyAMA0 || echo /dev/serial0 )
ls -l $GPS_PORT       # Pi 5: if it's missing, add dtparam=uart0=on to /boot/firmware/config.txt, reboot
# GPS is the clock: gpsd reads the module, chrony sets the system clock from it (and from NTP when online).
sudo apt install -y gpsd gpsd-clients chrony
sudo sed -i "s|^DEVICES=.*|DEVICES=\"$GPS_PORT\"|; s|^GPSD_OPTIONS=.*|GPSD_OPTIONS=\"-n\"|; s|^USBAUTO=.*|USBAUTO=\"false\"|" /etc/default/gpsd
echo 'refclock SHM 0 refid GPS precision 1e-1 offset 0.1 delay 0.2' | sudo tee /etc/chrony/conf.d/gps.conf
echo 'makestep 1 -1' | sudo tee -a /etc/chrony/conf.d/gps.conf   # allow big jumps (no RTC battery)
sudo systemctl enable --now gpsd chrony
chronyc sources        # after the GPS locks, "GPS" shows up as a time source
cgps                   # live view: satellites, fix, time (q to quit)
# The buck converter can't announce 5 A over USB-PD, so tell the Pi it's a 5 A supply:
sudo rpi-eeprom-config --edit   # add: PSU_MAX_CURRENT=5000
sudo useradd -r -m -d /var/lib/alpr-device -G video,dialout,gpio alpr
sudo mkdir -p /opt/alpr-device && sudo cp -r alpr-device/* /opt/alpr-device/
cd /opt/alpr-device && sudo python3 -m venv --system-site-packages .venv \
  && sudo .venv/bin/pip install -r requirements.txt
sudo -u alpr env ALPR_HOME=/var/lib/alpr-device .venv/bin/python -m device register \
  --backend https://api.your-domain.example --email you@example.com
# GPS check: prints satellites and fix every 5 s, then what's wrong if there's no fix.
sudo -u alpr .venv/bin/python -m device gps-check        # through gpsd, as the service uses it
sudo cp deploy/alpr-device.service /etc/systemd/system/ && sudo systemctl enable --now alpr-device
journalctl -u alpr-device -f
```

Then switch it to signed automatic updates from GitHub with `sudo bash deploy/install-updater.sh`
(see [UPDATES.md](UPDATES.md)).

To also upload through a phone hotspot, add it as a second WiFi network:
`sudo nmcli dev wifi connect "<phone hotspot>" password "<pw>"`. NetworkManager picks
whichever is in range, and the device uploads whenever `/health` answers.


## Status LED

An LED on GPIO17 shows what the device is doing:

| Pattern | Meaning |
|---|---|
| one 1 s flash | `run` started |
| two quick flashes | a plate was confirmed **and saved** to the upload queue |
| one long (0.8 s) flash | a plate was confirmed but **not saved**; `python -m device drives` says why |
| three short flickers every 15 s | no usable GPS fix, so plates are **not being read**; run `gps-check` |
| fast steady flashing (about 6 a second) | data is **uploading**. When it stops, everything that could be sent has gone, so it's safe to switch the car off |

Uploads go over WiFi (home, or a phone hotspot) whenever the backend answers, every 30 s and once more
when `run` stops. A plate read during an upload shows its own pattern, then the fast flashing picks up
again. If the car has no WiFi in reach, nothing flashes and the data waits for the next time it has.
`sudo -u alpr .venv/bin/python -m device led-test --upload` shows the pattern.

Plates are only read when a confirmed plate could be saved: a fresh GPS fix with good precision,
outside every blocked state and its 2 km border buffer. Without a fix the device can't tell
whether it is in a blocked state, so it doesn't read at all.

| Part | Pi pin (physical) |
|---|---|
| GPIO17 → 330 Ω resistor → LED long leg (+) | **11** |
| LED short leg (−) | **9** (GND) |

Pins 9 and 11 sit side by side on the inner row, clear of the GPS on 4, 6, 8 and 10. Any
220-470 Ω resistor works; without one the LED can burn out the pin. Check it with
`sudo -u alpr .venv/bin/python -m device led-test`. Another pin: set `led_pin` (a BCM number) in
the config or `ALPR_LED_PIN`; `-1` turns the LED off. The `alpr` user needs the `gpio` group
(`sudo usermod -aG gpio alpr`); the service unit already adds it.

## GPS module (GY-GPS6MV2)

The GY-GPS6MV2 (also sold as GY-NEO6MV2) is a u-blox NEO-6M receiver on a 36 x 26 mm board with a
separate 25 x 25 mm ceramic patch antenna on a short u.FL cable. It has a 3.3 V regulator, so it
runs from the Pi's 5 V pin, and its TX/RX are 3.3 V logic, which the Pi's pins expect.

### Wiring

| Module pin | Pi pin (physical) | Pi function |
|---|---|---|
| VCC | 4 (or 2) | 5 V |
| GND | 6 (or 14) | GND |
| TX | **10** | GPIO15, UART RXD |
| RX | **8** | GPIO14, UART TXD |

TX goes to RX and RX to TX. If `gps-check` says "no data from the module", the two data wires are
almost always swapped. Pin 1 is the corner pin nearest the microSD card end of the header, and even
numbers are on the board's outer edge. On a Pi 4 with a fan on pins 4 and 6, use 2 and 14.

Solder the wires straight to the module instead of fitting the header pins. A soldered wire can't
shake loose in a car, and it lets the board's back lie flat in its pocket under the lid. Push each wire through
its hole from the chip side and solder it on the back.

### Serial port

| Pi | Port | Notes |
|---|---|---|
| Pi 5 | `/dev/ttyAMA0` | Turned on by raspi-config's "serial port hardware" (it adds `dtparam=uart0=on`). `/dev/serial0` on a Pi 5 is the 3-pin debug connector, **not** pins 8/10. |
| Pi 4 | `/dev/serial0` (the mini UART, `ttyS0`) | Fine at 9600 baud. Bluetooth keeps the main UART, so the BLE phone relay still works. |
| USB puck | `/dev/ttyACM0` | No setup. |

`python -m device run --gps uart` and `gps-check --gps uart` pick the right GPIO port for the board
they run on. The service uses `--gps gpsd`, which follows whatever `DEVICES` in
`/etc/default/gpsd` names, so moving between the module and a USB puck needs only that line.

### First fix

The first fix ever ("cold start") can take **5-15 minutes**, outdoors or on the dash with a clear
view of the sky. The module's backup battery then keeps the satellite data, so later starts take
under a minute. The battery charges while the module is powered; after a few days unpowered it's
a cold start again. The board's LED blinks once a second once it has a fix.

Watch it with `python -m device gps-check` (or `cgps`). Nothing is recorded until there's a fix
with HDOP 5 or better, so the slow first fix costs nothing but the first few minutes of a drive.

Antenna placement: the antenna is inside the box, next to the Pi, looking up through a window
in the lid. That works for a dash unit, but the Pi's own electronics put out some radio noise,
so if fixes are slow or HDOP stays above 2 with a clear sky, move the antenna out: if its cable
reaches, sit it on top of the lid over the window, or rebuild the enclosure with `gps="'pod'"`.

Optional, untested: set the receiver's "automotive" motion model, which smooths position at
speed, and save it to the module's memory: `ubxtool -P 14 -p MODEL,4` then `ubxtool -P 14 -p SAVE`
(from `gpsd-clients`, with gpsd running).
