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

## Shopping list

The full parts list, with links, is in **[PARTS.md](PARTS.md)** (generated from
[parts.csv](parts.csv)); the step-by-step build is **[BUILD.md](BUILD.md)**. The reference build
there is a Raspberry Pi 4 powered from the car's 12 V socket. The notes below explain the
differences between the Pi 4 and the Pi 5.

### Raspberry Pi 4 or Raspberry Pi 5

A Raspberry Pi 4 Model B (2 GB or more) is the reference build. Compared with a Pi 5 (parts P20-P24):

- **Camera cable:** none to buy. The Pi 4 has the full-size 15-pin camera connector, so the cable
  that comes with the Camera Module 3 plugs straight in.
- **Cooling:** any heatsink + fan already fitted to the Pi 4 is fine. Measure its height above
  the board and set `cooler_h` when you build the enclosure (see the enclosure README).
- **Speed:** the Pi 4's CPU is roughly 2-3x slower than the Pi 5's, so expect about
  **3-4 fps** through the plate models instead of 5 (about 3.5 fps measured on the bench). It's enough for parked and slow traffic and for oncoming cars at moderate speed, but
  fast cross traffic will be missed more often. Leave `process_fps` at 0 (as fast as the CPU
  allows).
- **Power:** the Pi 4 needs 5 V 3 A, which a good USB-C car charger in the 12 V socket supplies (P6, P7).
  The 5 A buck converter also works if you'd rather hardwire it. A weaker supply makes the Pi freeze under load.
- **Enclosure:** print the `pi4` variant. It moves the USB GPS opening to the Pi 4's middle USB
  stack and adds a relief for the audio jack. The GPS module goes inside the same way, and the box doesn't get taller for it.
- **GPS module:** wired the same way. If your fan is plugged into pins 4 and 6, power the GPS
  from pin 2 (5 V) and pin 14 (GND) instead. Its serial port is `/dev/serial0` on a Pi 4.

Plus the 3D-printed enclosure: STLs, print settings and assembly steps are in
[`../enclosure/README.md`](../enclosure/README.md).

### Optional camera upgrades: range and night

With the stock Camera Module 3 (66° horizontal), a plate gets the ~130 pixels OCR needs out to
about **8-9 m** using the full-resolution center crop the software now uses by default. Buy the
core build first and do the [field test](FIELD_TEST.md); these are for when you know what's
limiting you. Each one changes a few config values, shown below; put them in
`$ALPR_HOME/config.json`.

**A. Longer range, same-size board (easiest).** An IMX477 sensor on a Camera Module 3-sized board,
with an M12 lens mount, plus a lens kit so you can try several focal lengths.

| Part | Parts list | ~Price |
|---|---|---|
| Arducam HQ Camera, 12 MP IMX477, M12 mount, 25 x 24 mm board | [U1](PARTS.md#camera-upgrades-range-and-night) | $60 |
| Arducam M12 lens kit for 1/2.3" sensors (wide to telephoto) | [U2](PARTS.md#camera-upgrades-range-and-night) | $50 |

Approximate plate range at 130 px (full resolution, IMX477 is 4056 px wide):

| Lens | Horizontal view | Range | Sees |
|---|---|---|---|
| Stock Camera Module 3 | 66° | ~8 m | car ahead, both neighbouring lanes, parked cars |
| 8 mm M12 | 43° | ~12 m | car ahead, neighbouring lanes |
| 12 mm M12 | 29° | ~18 m | mostly your lane and the next one |

Pick a lens with an aperture of f/2.8 or brighter (lower number); slow lenses (f/8) can't
work with a 1/1000 s shutter. Focus is manual: set it once at ~10 m and lock the ring.
Enclosure: use the case variant in `enclosure/stl/m12` (`pi4_m12` for a Pi 4) (deeper lens boss), see the
"Camera upgrades" section of [`../enclosure/README.md`](../enclosure/README.md).

```json
{"capture_size": [4056, 3040], "lens_position": null, "roi": [0.1, 0.25, 0.8, 0.55]}
```

**B. Longest range (bigger).** The official Pi HQ Camera with a 16 mm C-mount lens.

| Part | Parts list | ~Price |
|---|---|---|
| Raspberry Pi HQ Camera (IMX477, C/CS mount) | [U3](PARTS.md#camera-upgrades-range-and-night) | $50 |
| Arducam 16 mm C-mount lens, manual focus and aperture | [U4](PARTS.md#camera-upgrades-range-and-night) | $40 |

About 22° horizontal, so a plate gets 130 px out to roughly **24 m**: three times the stock
range, but it sees essentially only your own lane, so it's good for the car ahead and bad for parked cars.
Enclosure: use the case variant in `enclosure/stl/hq` (`pi4_hq` for a Pi 4). Remove the camera's tripod adapter and
fix the board with 4x M2.5 x 6 mm screws (in the screw assortment above); see the
"Camera upgrades" section of [`../enclosure/README.md`](../enclosure/README.md).

```json
{"capture_size": [4056, 3040], "lens_position": null, "roi": [0.0, 0.15, 1.0, 0.7]}
```

**C. Night reads.** Plates are retroreflective, so an infrared light next to the camera makes
them glow for an IR-sensitive camera.

| Part | Parts list | ~Price |
|---|---|---|
| Raspberry Pi Camera Module 3 NoIR (standard lens) | [U5](PARTS.md#camera-upgrades-range-and-night) | $27 |
| 850 nm IR illuminator, 12 V | [U6](PARTS.md#camera-upgrades-range-and-night) | $25 |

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

Print and assemble the case following [`../enclosure/README.md`](../enclosure/README.md). In short:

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
# Camera Module 3: move its link frequency off the GPS band. At the default (450 MHz) the camera
# jams the GPS (no lock while it streams); 447 MHz fixed it on the first build. See "GPS and camera noise".
sudo sed -i 's/^camera_auto_detect=1/camera_auto_detect=0/' /boot/firmware/config.txt
echo 'dtoverlay=imx708,link-frequency=447000000' | sudo tee -a /boot/firmware/config.txt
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
# Versioned install: /opt/alpr-device/releases/<version>, with "current" pointing at the one in use
# (the service runs from current; the updater switches it).
git clone https://github.com/chrisabos/dalpr-device.git
VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' dalpr-device/device/__init__.py)
sudo useradd -r -m -d /var/lib/alpr-device -G video,dialout,gpio alpr
sudo mkdir -p /opt/alpr-device/releases
sudo cp -r dalpr-device /opt/alpr-device/releases/$VER && sudo rm -rf /opt/alpr-device/releases/$VER/.git
sudo ln -sfn releases/$VER /opt/alpr-device/current
sudo python3 -m venv --system-site-packages /opt/alpr-device/.venv
sudo /opt/alpr-device/.venv/bin/pip install -r /opt/alpr-device/current/requirements.txt
cd /opt/alpr-device/current
sudo -u alpr env ALPR_HOME=/var/lib/alpr-device /opt/alpr-device/.venv/bin/python -m device register \
  --backend https://<network server address> --email you@example.com
# GPS check: prints satellites and fix every 5 s, then what's wrong if there's no fix.
sudo -u alpr /opt/alpr-device/.venv/bin/python -m device gps-check   # through gpsd, as the service uses it
sudo -u alpr /opt/alpr-device/.venv/bin/python -m device gps-noise   # does the camera jam the GPS? (see "GPS and camera noise")
sudo cp deploy/alpr-device.service /etc/systemd/system/ && sudo systemctl enable --now alpr-device
journalctl -u alpr-device -f
```

Then switch it to signed automatic updates from GitHub with `sudo bash deploy/install-updater.sh`
(see [UPDATES.md](UPDATES.md)).

To also upload through a phone hotspot, add it as a second WiFi network:
`sudo nmcli dev wifi connect "<phone hotspot>" password "<pw>"`. NetworkManager picks
whichever is in range, and the device uploads whenever `/health` answers.


## Status light

One RGB LED, in a 5 mm hole in the rear wall of the box (the side facing the driver), shows what
the device is doing. Colour says what kind of news it is; the blink pattern says which. The
patterns are the same as on the single LED older builds used, so a one-colour LED still works.

| Pattern | Meaning |
|---|---|
| one 1 s white flash | `run` started |
| slow steady blue blinking (1 s on, 1 s off) | **not paired yet** (add the camera from the driver portal) |
| three long green blinks | just paired |
| one short (0.3 s) green blink every minute | **all good**: frames coming from the camera, a fresh and precise GPS fix, outside every blocked state, plates being read. Skipped while uploading |
| two quick green flashes | a plate was confirmed **and saved** to the upload queue |
| one long (0.8 s) red flash | a plate was confirmed but **not saved**; `python -m device drives` says why |
| three short yellow flickers every 15 s | no GPS lock. Plates are still read and saved at the **last known coordinate**, flagged as taken without a lock. If the device has never had a fix, nothing is read. Run `gps-check` |
| fast steady cyan flashing (about 6 a second) | data is **uploading**. When it stops, everything that could be sent has gone, so it's safe to switch the car off |
| no heartbeat, no flickers | inside (or within 2 km of) a blocked state: not reading, on purpose. If the device is somewhere else, check the service (`systemctl status alpr-device`) |

Uploads go over WiFi (home, or a phone hotspot) whenever the backend answers, every 30 s and once more
when `run` stops. A plate read during an upload shows its own pattern, then the fast flashing picks up
again. If the car has no WiFi in reach, nothing flashes and the data waits for the next time it has.
`dalpr led-test --upload` shows the pattern, and `dalpr led-test --heartbeat` shows the once-a-minute blink. Set
`led_heartbeat_s` (or `ALPR_LED_HEARTBEAT_S`) to change the interval; `0` turns the heartbeat off.

Plates are only read when a confirmed plate could be saved: outside every blocked state and its
2 km border buffer. With a fresh, precise fix that is judged from the fix. Without one, the device
uses the last coordinate it had (kept in `$ALPR_HOME/last_fix.json`, so it survives a restart):
plates are saved there, flagged `gps_locked: false` with the age of that coordinate, and the
geofence checks that spot. With no coordinate at all it can't tell whether it is in a blocked
state, so it doesn't read. Set `upload_without_gps_lock` to `false` to only read with a lock.

Use a **5 mm diffused, common-cathode** RGB LED (legs, longest second from the left: red, common,
green, blue). Each colour leg gets its own resistor:

| LED leg | Resistor | Pi pin (physical) | GPIO (BCM) |
|---|---|---|---|
| red | 220 Ω | **15** | GPIO22 |
| green | 100 Ω | **11** | GPIO17 |
| blue | 100 Ω | **16** | GPIO23 |
| common (longest) | none | **9** (GND) | |

These pins are clear of the GPS on 4, 6, 8 and 10, of I2C (3, 5) used by UPS HATs, and of
GPIO27 (pin 13), which the ignition-sense option uses. Green and blue LEDs need about 3 V, so
they get 100 Ω to come out about as bright as red on 220 Ω, and every pin stays well under 16 mA.
Without a resistor the LED can burn out the pin.

Check it with `dalpr led-test --colors`: red, green, blue and white in turn, each named as it
lights. A missing colour is a loose leg; swapped colours mean swapped wires (move them, or set
`led_rgb_pins`). Settings (config file, or `ALPR_` plus the name in capitals):

| Setting | Default | |
|---|---|---|
| `led_type` | `rgb` | `rgb`, `single` (one plain LED on `led_pin`) or `none` |
| `led_rgb_pins` | `[22, 17, 23]` | BCM numbers for red, green, blue |
| `led_common_anode` | `false` | `true` for a common-anode LED: its common leg goes to 3.3 V (pin 1) |
| `led_brightness` | `1.0` | 0.05-1, dims every colour, for night driving. Needs PWM: if the pins can't do PWM, the log says so and the colours run full on |
| `led_pin` | `17` | the single LED's pin; `-1` turns the light off whatever the type |

**Older builds with one plain LED** (330 Ω from pin 11 to the LED's long leg, short leg to pin 9)
keep working without changes: GPIO17 is the RGB LED's green leg, so the single LED still shows the
start-up flash, the heartbeat, saved plates, the no-GPS flickers and uploading. Only the red
"not saved" flash and the blue "not paired" blinking are missing; set `led_type` to `single` to get
every pattern on the one LED.

The `alpr` user needs the `gpio` group (`sudo usermod -aG gpio alpr`); the service unit already adds it.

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

### GPS and camera noise

If `cgps` shows a fix within seconds with the service stopped, but with the service running it
sees satellites at low signal (SNR under about 25) and uses none, the camera is jamming the GPS.
The Camera Module 3 sends its pictures down the ribbon cable at about 900 Mbit/s, and that puts out
radio noise near the GPS frequency (1575 MHz). Measured on the first build (Dec 2026): the strongest
satellites dropped from 34-36 dB-Hz to 16-24, and the receiver used 0 of them.

Measure it (outside, clear sky, service stopped; takes 3 minutes):

```bash
sudo systemctl stop alpr-device
cd /opt/alpr-device/current && sudo -u alpr env ALPR_HOME=/var/lib/alpr-device \
  /opt/alpr-device/.venv/bin/python -m device gps-noise
sudo systemctl start alpr-device
```

It reports the signal with the camera off, on, then off again, and says what's wrong. A drop of
6 dB or more is the camera. Under 3 dB is fine.

What the software does (0.12.0): with no lock, the service stops the camera and waits for one,
up to 90 s at start-up and up to 30 s whenever the lock has been gone for 2 minutes
(`gps_quiet_start_s`, `gps_quiet_s`, `gps_quiet_after_s`; 0 turns each off). Finding satellites
takes about 14 dB more signal than keeping them, so a receiver that locks with the camera off often
holds the lock once the camera is back on. That gets a lock, but it doesn't remove the noise: fix
the hardware too, trying these in order and running `gps-noise` after each.

1. **Move the camera's link frequency.** Free, one line, and it fixed the first build completely
   (Dec 2026: 447 MHz, camera streaming, normal signal and fix; 453 MHz also worked, slightly weaker). The Pi setup above already does it. In `/boot/firmware/config.txt` change
   `camera_auto_detect=1` to `camera_auto_detect=0` and add
   `dtoverlay=imx708,link-frequency=447000000`, then reboot. If it doesn't help, try `453000000`.
   (450000000 is the default.) This moves the noise, so it helps only if it lands out of the GPS band.
2. **Keep the ribbon away from the antenna.** Route the camera ribbon along the far side of the
   box from the GPS, and never under or next to the antenna or the GPS board.
3. **Shield the ribbon.** Wrap the camera ribbon in copper tape over a layer of Kapton or
   electrical tape (the tape must not touch the contacts), and ground the copper to a GND pin.
   A clip-on ferrite on the ribbon near the Pi helps too.
4. **Give the antenna a ground plane.** The ceramic patch wants a metal sheet under it, about
   50 x 50 mm. The printed shield cups (`gps_shield`) with copper tape do this and also block the Pi.
5. **Move the antenna out.** An active GPS antenna on a cable (u.FL/IPEX plug, about $8) on
   the dash, 30 cm or more from the camera, fixes it however noisy the box is.

Optional, untested: set the receiver's "automotive" motion model, which smooths position at
speed, and save it to the module's memory: `ubxtool -P 14 -p MODEL,4` then `ubxtool -P 14 -p SAVE`
(from `gpsd-clients`, with gpsd running).
