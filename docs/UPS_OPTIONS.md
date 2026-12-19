# Uploading after you park: UPS options (on file, not built yet)

Chris's call (2026-12-13): keep the device on cigarette-lighter power and pick a UPS later.
Until then the status LED flashes fast while data uploads, so you can wait for it to stop
before switching the car off (see HARDWARE.md, "Status light").

The software side already exists (alpr-device 0.4.0, `device/power.py`) and is off by default
(`power_sense="none"`).

| Option | Cost | Runtime after parking | Heat | Notes |
|---|---|---|---|---|
| **Geekworm UPS-SCAP 100F supercap** (recommended) | about $54 | about 3 min at Pi idle | rated -40 to 65 °C; loses capacity in heat, can't catch fire | Needs 12 V in (USB-C PD 12 V or a 9-24 V barrel lighter plug). Made for the Pi 5 (power-loss signal on GPIO26 by pogo pin). On a Pi 4 it feeds the USB-C, and the signal needs a wire to a free pin; check that with `power-check`. Same 85 x 56 footprint, so the pod gets taller. Set `park_grace_s` about 5 and `park_upload_max_s` about 90 |
| **LiFePO4wered/Pi+ under the seat** | about $47 | hours | out of the sun | Cable from the seat to the pod. Longer I2C wires are a risk, so use a GPIO sense signal instead |
| **LiFePO4wered/Pi+ in the pod** | about $47 | hours | rated 0-50 °C, ages fast above 60 °C, no charge-temperature cutoff listed | Uses pins 2, 3, 4, 5, 6, 8 (no clash with the GPS or LED through a stackable header), but it sits about 12 mm above the Pi, where the Pi 4's fan is, so the pod needs a redesign |
| Car battery + ignition sense + delay-off relay | about $20 | as long as needed | no battery in the car | Ruled out: Chris wants to keep the lighter plug |
| Home-made supercap box | varies | depends on the caps | like the UPS-SCAP | Needs cell balancing, inrush limiting, a boost converter and a power-loss signal. Buy the board instead |

Sources: [LiFePO4wered/Pi+ on Tindie](https://www.tindie.com/products/silicognition/lifepo4weredpi-2/),
[product brief](https://lifepo4wered.com/files/LiFePO4wered-Pi+-Product-Brief.pdf),
[Geekworm UPS-SCAP](https://geekworm.com/products/rpi5-ups-scap-pd5v5a),
[CNX review](https://www.cnx-software.com/2026/10/05/geekworm-ups-scap-5v5a-a-supercapacitor-ups-hat-for-raspberry-pi-5/).

## Setup notes for the LiFePO4wered/Pi+ (if chosen)

On cigarette-lighter power the Pi loses power the moment the car is switched off, so anything
read on the way home waits for the next drive. A small UPS between the lighter adapter and the
Pi keeps it running long enough to upload over your home WiFi, then the device powers the Pi off
cleanly (no SD-card corruption) and the UPS cuts power until the car is switched on again.

**Part:** LiFePO4wered/Pi+ with the 2000 mAh 18650 LiFePO4 cell and the stackable header
([Tindie](https://www.tindie.com/products/silicognition/lifepo4weredpi-2/), about $47).
LiFePO4 (lithium iron phosphate) doesn't go into thermal runaway the way ordinary Li-ion 18650
cells can, which matters on a dash. Its rated range is still 0-50 °C, so on hot days park in
the shade or take the device in. 2000 mAh runs an idle Pi 4 for roughly two hours; an upload
takes minutes. Input 5-24 V, so the lighter adapter's USB output plugs straight into it, and it
powers the Pi through GPIO pins 2/4 (the Pi's own USB-C stays empty).

**Pins:** it uses 5 V (pins 2, 4), GND, I2C (pins 3, 5) and watches TX (pin 8) to see when the
Pi has finished shutting down. None clash with what's wired now: the GPS (pins 4, 6, 8, 10) and
the LED (pins 9, 11) plug onto the stackable header's pins on top. Pin 8 is only listened to,
so the GPS keeps working.

**Setup on the Pi:**

```bash
sudo raspi-config nonint do_i2c 0                       # I2C on
sudo apt install -y build-essential git libsystemd-dev i2c-tools
git clone https://github.com/xorbit/LiFePO4wered-Pi.git && cd LiFePO4wered-Pi
make all && sudo make user-install && sudo reboot
lifepo4wered-cli get VIN                                # mV at the input; ~5000 with the car on
# Boot whenever the car powers it; as a safety net, shut down by itself 30 min after power goes
# (the device normally powers off well before that, as soon as the upload is done):
lifepo4wered-cli set AUTO_BOOT 3
lifepo4wered-cli set AUTO_SHDN_TIME 30
lifepo4wered-cli set cfg_write 0x46                     # keep these settings
# Let the device read it (I2C) and power the Pi off when the upload is done:
sudo usermod -aG i2c alpr
sudo cp /opt/alpr-device/current/deploy/50-alpr-poweroff.rules /etc/polkit-1/rules.d/
sudo systemctl edit alpr-device     # add under [Service]:
#   SupplementaryGroups=dialout gpio i2c
#   Environment=ALPR_POWER_SENSE=lifepo4wered
sudo systemctl restart polkit alpr-device
sudo -u alpr /opt/alpr-device/.venv/bin/python -m device power-check   # switch the car off and on
```

Make sure the Pi knows your home WiFi (`sudo nmtui`, or set it in Raspberry Pi Imager).

**What happens when you park** (alpr-device 0.4.0, `device/power.py`): 20 s after the input
drops (`park_grace_s`, so engine cranking and a stall don't count) the device stops reading
plates and keeps uploading sightings and photos until both are done, for at most 15 minutes
(`park_upload_max_s`). Then it runs `systemctl poweroff`, the HAT sees pin 8 go quiet and cuts
power. If you start the car again before then, it goes straight back to reading plates.
`ALPR_PARK_POWEROFF=false` keeps it running instead of powering off.

Other UPS boards work through `power_sense="gpio"`: a Geekworm X728 (`power_sense_pin=6`) or
a 12 V optocoupler on an ignition-switched fuse (`power_sense_pin=27`, physical pin 13), both
with `power_sense_on_level="low"`.

