# Build a dalpr device at home

This guide takes you from a pile of parts to a device that reads plates on your windshield and
uploads them to your contributor account. It follows the reference build: a **Raspberry Pi 4**,
the **Camera Module 3**, a **NEO-6M GPS module** inside the case, and power from the car's 12 V
socket. Pi 5 differences are noted where they matter.

**Apply before you buy parts.** We add drivers a few at a time, and only an approved driver can pair a camera:
apply at [dalpr.com/drive](https://dalpr.com/drive/) and wait for our answer.

**Time:** about 6 hours of 3D printing, plus an afternoon of assembly and setup.
**Skills:** basic soldering (four wires). No terminal needed: you set the camera up from your phone.
**Cost:** about $200-240 in parts; see [PARTS.md](PARTS.md). Part numbers like **P4** below refer to it.

Contents:

1. [Get the parts](#1-get-the-parts)
2. [Print the case](#2-print-the-case)
3. [Flash the microSD card](#3-flash-the-microsd-card)
4. [Prepare the GPS module](#4-prepare-the-gps-module)
5. [Prepare the status light](#5-prepare-the-status-light)
6. [Assemble](#6-assemble)
7. [Add the camera from your phone](#7-add-the-camera-from-your-phone)
8. [Install it in the car](#8-install-it-in-the-car)
9. [First drive](#9-first-drive)
10. [Updates](#10-updates)
11. [Troubleshooting](#troubleshooting)
12. [Appendix: set it up over SSH instead](#appendix-set-it-up-over-ssh-instead)

---

## 1. Get the parts

Order everything in the **Core build** table of [PARTS.md](PARTS.md). If you'd rather use a
Raspberry Pi 5, add the Pi 5 table instead of P1, P2, P6 and P7.

Before you start, check:

- The camera is the **standard** Camera Module 3, not the Wide or NoIR.
- The car charger's **USB-C port says 5V 3A** (15 W) or more. A Pi 4 on a weak supply freezes
  under load, and that's the most common cause of problems we've seen.
- Your car's 12 V socket **turns off with the ignition**. Turn the car off, wait a minute, and see
  whether a phone still charges from it. If the socket is always on, use the hardwired fuse-tap
  setup (P23 + P24) on an ignition-switched fuse instead, or the device will flatten your battery.
## 2. Print the case

Files are in [`enclosure/stl/`](../enclosure/stl). For a Pi 4 print:

| File | Qty | Filament |
|---|---|---|
| `stl/pi4/tub_pi4.stl` | 1 | white or light grey ASA (P14) |
| `stl/pi4/lid_pi4.stl` | 1 | white or light grey ASA |
| `stl/gps_board_bracket.stl` | 1 | ASA |
| `stl/gps_antenna_bracket.stl` | 1 | ASA |
| `stl/hood.stl` | 1 | matte black (P15) |
| `stl/pi4/visor_clip_25mm.stl` | optional | ASA; instead of the suction mount |

(Pi 5: use `stl/mvp/` instead of `stl/pi4/`.)

- **Material:** ASA if your printer is enclosed, PETG if not. **Never PLA**: it softens around
  55 °C and a parked car's dash gets far hotter.
- **No supports needed.** The STLs are already oriented; drop them on the bed.
- **Fan height (Pi 4 only):** the box fits a heatsink + fan up to 20 mm tall. If yours is taller,
  regenerate the files with your measurement (`python3 enclosure.py --only pi4 --set cooler_h=24`).
- **Test the fit first:** stop the tub print after about 10 mm and check the four standoffs, the
  USB-C and the microSD openings against your Pi.

Full print settings, the visor clip and the camera-upgrade variants: [enclosure/README.md](../enclosure/README.md).

![The printed parts, exploded](../enclosure/renders/pi4_exploded.png)
## 3. Flash the microSD card

The dalpr image is Raspberry Pi OS Lite (64-bit) with the camera software already installed. You
give it your home Wi-Fi in Raspberry Pi Imager, and the camera does the rest.

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on your computer and put
   the microSD card (P5) in your card reader (T3).
2. Tell Imager where the dalpr image is: in **App options**, choose **Content repository**, then
   **Use custom URL**, and paste
   `https://github.com/chrisabos/dalpr-device/releases/latest/download/dalpr-imager.json`.
   (Or start Imager from a terminal with `rpi-imager --repo <that URL>`.)
3. Choose your Pi model, then **dalpr camera** as the operating system, then your card.
4. When Imager offers to customise the OS, edit the settings:
   - your **home Wi-Fi** name and password, and your **country**. This is the one setting you need.
   - leave the hostname as `dalpr`.
   - a username, password and SSH only if you want to log in to the camera later. You don't need them.
5. Write the card.

Your Wi-Fi password stays on the card; it isn't sent anywhere else. To change your home Wi-Fi later,
or to start over, flash the card again the same way and add the camera again in step 7.

## 4. Prepare the GPS module

The GPS module (P4) gives every sighting its position and its time. Its pins are VCC, GND, TX and RX.

1. **Don't fit the header pins** that come with it. Instead take 4 female-to-female jumper wires
   (P12), cut them to about 15 cm keeping one female end, and strip the cut ends.
2. Push each wire through its hole **from the chip side** and solder it on the back. Keep the back
   flat: it sits against the lid. Write down which colour went to which pin.
3. Plug the patch antenna's little cable into the module's u.FL socket; press straight down until
   it clicks.

Soldered wires are the point here. Push-on header wires shake loose in a car; on our first test
drive a loose GPS wire meant the device read plates for an hour and saved none of them.
## 5. Prepare the status light

One RGB LED (P13) tells you what the device is doing by its colour, without looking at a screen:
green means all good, yellow means waiting for GPS, cyan means uploading, blue means waiting to be
paired, and red means a plate couldn't be saved. Use a **5 mm diffused, common-cathode** RGB LED.
It has four legs; the **longest one is the common (−) leg**. Looking at the LED with its legs
down and the longest leg second from the left, the legs are **red, common, green, blue**.

1. Solder a resistor to each colour leg: **220 Ω on red**, **100 Ω on green** and **100 Ω on blue**
   (green and blue need more voltage, so they get the smaller resistor to match red's brightness).
2. Solder a jumper wire to the free end of each resistor, and one to the common leg: 4 wires.
   Use a different colour for each, or label them.
3. Cover every joint with heat-shrink (T2) so the legs can't touch each other.

Never connect an LED to a Pi pin without its resistor: it can burn out the pin. A **common-anode**
LED works too: its common leg goes to 3.3 V (pin 1) instead of GND, and you set
`led_common_anode` to true (see [HARDWARE.md](HARDWARE.md#status-light)).

**Older build with one plain LED?** It keeps working: the green leg's pin (11) is the one the
single LED used, so it still shows the green, white, yellow and cyan patterns. To get all of them
back on one colour, set `led_type` to `single`.
## 6. Assemble

Follow the [assembly steps in the enclosure guide](../enclosure/README.md#assembly) (and its
[Pi 4 notes](../enclosure/README.md#raspberry-pi-4-build)). The short version:

1. **Nut:** press a 1/4"-20 nut (P11) into the hex pocket under the lid.
2. **Cooling:** fit your heatsink and fan to the Pi 4 (Pi 5: the Active Cooler, fan into the FAN header).
3. **Camera:** plug the ribbon into the camera, then screw the camera to the front-wall standoffs
   with 4x M2x5 self-tapping screws (P10), lens through the window.
4. **Pi:** plug the ribbon into the Pi's CAMERA connector (Pi 4: contacts facing the HDMI ports),
   then screw the Pi to the floor standoffs with 4x M2.5x6 screws (P9), USB-C toward the back.
5. **GPS in the lid:** antenna ceramic face down in the pocket under the window, held by the
   antenna bracket; module flat in the other pocket, held by the board bracket. 4x M2.5x8 screws.
6. **Wires onto the GPIO header** (pin 1 is the corner nearest the microSD end; even numbers are on
   the outer edge):

   | Wire | Pi pin |
   |---|---|
   | GPS VCC | **4** (5 V) |
   | GPS GND | **6** (GND) |
   | GPS TX | **10** (the Pi's RX) |
   | GPS RX | **8** (the Pi's TX) |
   | LED red (through 220 Ω) | **15** (GPIO22) |
   | LED green (through 100 Ω) | **11** (GPIO17) |
   | LED blue (through 100 Ω) | **16** (GPIO23) |
   | LED common (longest leg) | **9** (GND) |

   TX goes to RX and RX to TX. If your fan is already plugged into pins 4 and 6, power the GPS
   from pin 2 (5 V) and pin 14 (GND) instead.
7. **Status light:** push the LED into the round hole in the **rear wall** (above the USB-C
   opening) from the inside, until its rim stops against the wall. It's a snug fit; add a drop of
   hot glue or CA behind the rim if it's loose. The rear wall faces you when the box is on the
   windshield, so the light is in view from the driver's seat.
8. **Lid:** fit it and drive in 4x M3x8 countersunk screws. Don't over-tighten; they thread into plastic.
9. **Hood:** 2x M2.5x8 screws through the front wall.

![GPS module and antenna under the lid](../enclosure/renders/gps_inside.png)
## 7. Add the camera from your phone

Do this at home, on your desk, before anything goes in the car.

1. Put the card in the Pi and plug the Pi into a proper USB-C supply (B1) within reach of your home
   Wi-Fi. After one long white flash, the LED **blinks blue slowly (1 s on, 1 s off)**: the camera
   is online and waiting to be paired. The first boot takes 2-3 minutes.
2. On your phone, **connected to the same home Wi-Fi**, open the driver portal, go to **Cameras**
   and tap **Add camera**. It shows an 8-character code and an **Open camera setup** button for the
   camera it found on your Wi-Fi.
3. Tap **Open camera setup**. On the camera's page, type the code, give the camera a name, and if
   you want it to upload on the road, add your **phone's hotspot** name and password. Tap
   **Pair camera**.
4. The LED gives **three long green blinks**, and the portal shows the camera as online.

If the portal doesn't find the camera, check your phone isn't on mobile data or a guest network,
then try `http://dalpr.local` on the phone. Still nothing after 5 minutes: the Wi-Fi name or
password in Imager was probably wrong; flash the card again.

To add or change the hotspot later, tap **Hotspot** next to the camera in the portal while the
camera and your phone are both on your home Wi-Fi.

**Optional bench test:** hold a printed photo of a car with a readable plate about 2-3 m in front
of the camera, near a window so the GPS gets a fix. You should get two quick green flashes.

## 8. Install it in the car

1. **Mount:** screw the suction mount (P8) into the lid, hand-tight. Stick it to the windshield
   **behind the rear-view mirror**, inside the wiper sweep, with the hood level and pointing
   straight ahead. Keep the lid's GPS window clear of metal brackets and stickers.
2. **Power:** plug the car charger (P6) into the 12 V socket and run the USB-C cable (P7) along the
   headliner and down the A-pillar trim to the device. Tuck it in so it can't snag. Zip-tie the
   cable to the lug by the USB-C opening so a tug doesn't pull on the Pi.
3. Start the car. One long white flash means it started; three yellow flickers every 15 seconds
   mean it's still waiting for GPS.

**Pi 5 / hardwired option:** fuse tap (P24) in an ignition-switched slot of the fuse box (radio or
12 V socket fuse; check your car's fuse map), original fuse in the tap's lower slot and a 5 A fuse
in the upper one, red wire of the buck converter (P23) to the tap, black to a chassis ground bolt.
## 9. First drive

Drive somewhere with parked cars, **outside ME, NH and AR**: a residential street, a parking
lot, a downtown block. A short green blink once a minute means it's reading; two quick green
flashes is a plate saved, and a long red flash is a plate it couldn't save. When you get home and
the LED's fast cyan flashing stops, the upload is done.

The driver portal shows each camera's last upload and today's plates. If you set up SSH, `dalpr drives`
shows, for each drive, how many plates were read, saved and dropped, and why (no GPS fix,
blocked state, duplicate). To measure read rates properly and tune the camera aim, follow
[FIELD_TEST.md](FIELD_TEST.md).
## 10. Updates

The camera updates itself: it checks this repository's releases every 30 minutes and installs a new
version only when it's signed with the project's release key, the car is parked and online, and no
plate was read in the last 5 minutes. A version that doesn't start is rolled back. Your settings,
queue and camera key are never touched. Details: [UPDATES.md](UPDATES.md).

---

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Pi freezes, SSH drops, or the SD card gets corrupted | **Power.** Run `vcgencmd get_throttled`: anything other than `throttled=0x0` means undervoltage or overheating. Use a 5 V 3 A supply (Pi 5: 5 A) and check the fan. |
| Three yellow flickers every 15 s | **No GPS lock.** Plates are still saved at the last known spot, flagged; if the device never had a fix, nothing is saved. Run `gps-check`. "No data" means a loose or swapped TX/RX wire; check every GPS wire is firmly on its pin. |
| `drives` shows plates dropped as `no_gps_fix` | Same as above: the device has had no fix at all, so it has no spot to save plates at. |
| Nothing at all is read | You may be in or within 2 km of a blocked state. `journalctl -u alpr-device` says so. |
| "Camera busy" or the camera won't open | The service already has it. `sudo systemctl stop alpr-device` before running commands by hand. |
| `pip install` fails partway or the model file is corrupt | A download was cut off. Re-run with `sudo /opt/alpr-device/.venv/bin/pip install --force-reinstall --no-cache-dir -r /opt/alpr-device/current/requirements.txt`. |
| `ImportError` or a numpy error when the camera starts | The venv's own numpy clashes with the one `python3-picamera2` was built for. `sudo /opt/alpr-device/.venv/bin/pip uninstall -y numpy` so the system numpy is used. |
| LED never lights | Run `dalpr led-test --colors`: it lights red, green, blue and white in turn. Nothing at all: the common (longest) leg isn't on pin 9, or it's a common-anode LED (set `led_common_anode`). |
| One colour missing, or the colours are wrong | A loose leg, or two colour legs swapped. `led-test --colors` names each colour as it lights it; move the wires to match, or set `led_rgb_pins` [red, green, blue]. |
| Paired in the portal ("waiting on first upload"), but the LED still blinks blue | The key was saved where the service doesn't look, usually by a pair command run without `dalpr`. Check `sudo ls /var/lib/alpr-device/api_key`. If it's missing and `~/.alpr-device/api_key` exists, move it: `sudo install -o alpr -g alpr -m 600 ~/.alpr-device/api_key ~/.alpr-device/config.json /var/lib/alpr-device/ && sudo systemctl restart alpr-device`. Current versions of `pair` refuse to save it in the wrong place. |
| Plate photos are short strips, or the drive summary counts many reads ignored at the top or bottom of the search area | The camera is aimed too low or too high, so plates sit at the edge of the area being read. If the photos show bumper and road, tilt the camera up; if they show mostly car above the plate and the plate is cut off at the bottom, tilt it down. |
| Plate photos are upside down | The enclosure holds the camera upside down, so the software turns the picture 180° by default. If your camera is mounted the other way up, set `"camera_rotation": 0` in `/var/lib/alpr-device/config.json` and run `sudo systemctl restart alpr-device`. |
| Plates are seen but rarely confirmed | Aim. Park 5 m behind a car and follow step 2 of [FIELD_TEST.md](FIELD_TEST.md); tilt the camera down a little. |
| GPS fix takes many minutes every time | The module's backup battery charges while powered; after a few days unpowered it's a cold start again. If HDOP stays above 2 under open sky, the Pi's noise may be the cause; see [HARDWARE.md](HARDWARE.md#first-fix). |

Still stuck? Open an issue with the output of `dalpr status`, `dalpr gps-check` and the last
50 lines of `journalctl -u alpr-device`. Don't post your API key or your GPS position.

## Appendix: set it up over SSH instead

If you'd rather install by hand on plain Raspberry Pi OS Lite (64-bit), set a hostname, user, home Wi-Fi and **Enable SSH** in Imager's settings, log in with `ssh <your user>@<hostname>.local`, and follow these steps.

### Install the software

SSH into the Pi and run these. They install the camera and GPIO libraries, make the GPS module the
system clock, and install this repository as a service.

```bash
sudo apt update && sudo apt install -y python3-venv python3-picamera2 python3-gpiozero python3-lgpio git gpsd gpsd-clients chrony

# Turn on the GPIO serial port for the GPS (and turn off the login console on it), then reboot.
sudo raspi-config nonint do_serial_cons 1 && sudo raspi-config nonint do_serial_hw 0

# Camera Module 3: move its link frequency off the GPS band. At the default (450 MHz) the camera
# jams the GPS: no lock while it runs. 447 MHz fixed it on the first build.
# See HARDWARE.md, "GPS and camera noise". (Pi 5 with the camera on CAM0: add ,cam0 to that line.)
sudo sed -i 's/^camera_auto_detect=1/camera_auto_detect=0/' /boot/firmware/config.txt
grep -q '^dtoverlay=imx708' /boot/firmware/config.txt || echo 'dtoverlay=imx708,link-frequency=447000000' | sudo tee -a /boot/firmware/config.txt
sudo reboot
```

Log back in, then:

```bash
# The GPS's serial port: /dev/serial0 on a Pi 4, /dev/ttyAMA0 on a Pi 5.
GPS_PORT=$( grep -q "Raspberry Pi 5" /proc/device-tree/model && echo /dev/ttyAMA0 || echo /dev/serial0 )
sudo sed -i "s|^DEVICES=.*|DEVICES=\"$GPS_PORT\"|; s|^GPSD_OPTIONS=.*|GPSD_OPTIONS=\"-n\"|; s|^USBAUTO=.*|USBAUTO=\"false\"|" /etc/default/gpsd
echo 'refclock SHM 0 refid GPS precision 1e-1 offset 0.1 delay 0.2' | sudo tee /etc/chrony/conf.d/gps.conf
echo 'makestep 1 -1' | sudo tee -a /etc/chrony/conf.d/gps.conf
sudo systemctl enable --now gpsd chrony
sudo systemctl restart gpsd
grep '^DEVICES' /etc/default/gpsd   # should name the port above; if not, the sed didn't match: edit the file

# The software: each version goes in /opt/alpr-device/releases/<version>, and "current" points
# at the one in use (the automatic updater switches it later). It runs as its own user, "alpr".
git clone https://github.com/chrisabos/dalpr-device.git
VER=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' dalpr-device/device/__init__.py)
sudo useradd -r -m -d /var/lib/alpr-device -G video,dialout,gpio alpr
sudo mkdir -p /opt/alpr-device/releases
sudo cp -r dalpr-device /opt/alpr-device/releases/$VER && sudo rm -rf /opt/alpr-device/releases/$VER/.git
sudo ln -sfn releases/$VER /opt/alpr-device/current
sudo python3 -m venv --system-site-packages /opt/alpr-device/.venv
sudo /opt/alpr-device/.venv/bin/pip install -r /opt/alpr-device/current/requirements.txt

# The "dalpr" command: runs the device's commands as the alpr user, in the service's folder.
# Always use it (dalpr pair, dalpr status, ...): a plain `python -m device pair` would save the key
# where the service can't see it, and the camera would keep blinking blue.
sudo install -m 755 /opt/alpr-device/current/deploy/dalpr /usr/local/bin/dalpr

# Keep logs across reboots, so you can see what happened on a drive.
sudo mkdir -p /var/log/journal && sudo systemctl restart systemd-journald
```

**Pi 5 on the hardwired 5 A converter only:** the converter can't tell the Pi it supplies 5 A,
so tell it yourself: `sudo rpi-eeprom-config --edit` and add `PSU_MAX_CURRENT=5000`.

Check the LED and camera:

```bash
dalpr led-test --colors            # the LED should light red, green, blue, then white
rpicam-hello --list-cameras        # should list imx708
```

More detail on each step: [HARDWARE.md, Pi setup](HARDWARE.md#pi-setup). The rest of this guide uses the `dalpr` shortcut;
it's a small script in `/usr/local/bin/dalpr` (from [deploy/dalpr](../deploy/dalpr)), so it works in any new SSH window.
### Get a GPS fix

Take the device outside (or put it on a windowsill with a clear view of the sky) and run:

```bash
dalpr gps-check
```

It prints the satellites it sees every 5 seconds and ends with `OK: fix` or a plain-English
diagnosis. **The very first fix of a new module takes 5-15 minutes**; after that the module's
backup battery keeps it under a minute. The module's own LED blinks once a second once it has a fix.

If it says "no data from the module", the TX and RX wires are swapped or one is loose.
### Pair and start the service

Sign in to the driver portal (your approval came with a link to set up the account), then pair from the terminal. The camera prints a code;
type it in the portal under **Cameras > Pairing from the command line**:

```bash
dalpr pair --backend https://<network server address>
```

Then start the service and the phone setup page, which run at every boot from now on:

```bash
sudo cp /opt/alpr-device/current/deploy/alpr-device.service /opt/alpr-device/current/deploy/alpr-setup.service /etc/systemd/system/
sudo cp /opt/alpr-device/current/deploy/5*-alpr-*.rules /etc/polkit-1/rules.d/ && sudo systemctl restart polkit
sudo systemctl daemon-reload && sudo systemctl enable --now alpr-device alpr-setup
journalctl -u alpr-device -f      # watch it start; Ctrl-C to stop watching
```

You should see one long white LED flash as it starts. If you're in a state where collection is off (ME,
NH, AR), it starts and then reads nothing; that's expected.

**Optional bench test:** hold a printed photo of a car with a readable plate about 2-3 m in front
of the camera. You should get two quick green flashes. (Stop the service first with
`sudo systemctl stop alpr-device` if you want to run commands by hand; only one program can use the
camera at a time.)

**Upload on the road:** add your phone's hotspot as a second WiFi network and the device uses
whichever is in range:

```bash
sudo nmcli dev wifi connect "<hotspot name>" password "<password>"
```
### Turn on automatic updates

```bash
cd ~/dalpr-device && git pull && sudo bash deploy/install-updater.sh
```

(This works once the project has published its signed release key in `deploy/allowed_signers`; until
then the script says so and changes nothing, and you can update by hand: `git pull` and run the
release-copy lines from "Install the software" above again with the new version.)

From then on the device checks this repository's releases every 30 minutes and installs a new
version only when it's signed with the project's release key, the car is parked and online, and
no plate was read in the last 5 minutes. A version that doesn't start is rolled back. Your
settings, queue and account key are never touched. Details: [UPDATES.md](UPDATES.md).

---
