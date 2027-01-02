# ALPR device enclosure (3D-printable)

A case for the dash ALPR MVP: **Raspberry Pi 5 + Active Cooler** and **Camera Module 3 (standard lens)**, with space for the optional RTC battery. It hangs from the **1/4"-20 windshield suction mount** by a captive nut in the lid. The **GY-GPS6MV2 GPS module and its patch antenna are inside**, clamped under the lid by two small printed brackets: the antenna faces up through a 20 mm square window in the lid, and four wires run from the module to the Pi's GPIO pins. A **5 mm RGB status LED** sits in a hole in the rear wall, the side that faces the driver. The 12/24 V to 5 V buck converter stays outside the box.

**Still using a VK-162 USB GPS puck?** Rebuild with `--set gps="'usb'"`: that gives a lid with no GPS pockets or window and puts the USB-A opening and zip-tie lug back in the tub's right wall. (`--set gps="'pod'"` puts the module in a cover on top of the lid instead, and prints an extra `stl/gps_pod.stl`.)

**Using a Raspberry Pi 4 you already have?** Print the `pi4` files instead. See [Raspberry Pi 4 build](#raspberry-pi-4-build) below.

![overview](renders/overview.png)

## What to print

| File | Print | Notes |
|---|---|---|
| `stl/mvp/tub_mvp.stl` | 1 | Main body. **Use this one now** (Pi 5 + cooler). 95.8 x 76.8 x 35 mm |
| `stl/mvp/lid_mvp.stl` | 1 | Lid with the 1/4"-20 nut pocket. It is already flipped so the top face goes on the bed |
| `stl/gps_board_bracket.stl` + `stl/gps_antenna_bracket.stl` | 1 each | Clamp the GPS board and its antenna up against the lid. Flat, print as they are (posts up). Same for every variant. ASA |
| `stl/<variant>/gps_board_shield_<variant>.stl` + `gps_antenna_shield_<variant>.stl` | 1 each, optional | **GPS shield cups**: print these **instead of** the two brackets if the GPS struggles to lock. They clamp the board and antenna the same way, but each has a solid floor and walls, so the GPS sits in a closed tray between it and the Pi and camera. Cover the outside in copper tape and ground it. Use the pair for your variant (`pi4` for a Pi 4 box). They fit the lid and tub you already printed. See [GPS shield](#gps-shield-optional) |
| `stl/<variant>/visor_clip_25mm.stl` (or `_20mm` / `_30mm`) | 1, optional | **Sun-visor mount** instead of the windshield suction mount. Pick the size closest to your visor's thickness. Print on its side, as the file is laid out. See [Visor mount](#visor-mount) |
| `stl/hood.stl` | 1 | Anti-glare camera hood. Print the flange side down. Use black filament |
| `stl/pi4/tub_pi4.stl` + `lid_pi4.stl` | 1 each | **Pi 4 instead of Pi 5.** Same footprint, 40 mm tall by default. Uses the same `hood.stl` |
| `stl/hat/tub_hat.stl` + `lid_hat.stl` | optional | 13 mm taller, with room for the Hailo AI HAT+ on 16 mm standoffs (phase 2). The hood is the same |

Camera upgrade variants (each one prints its own tub, lid and hood) are covered under [Camera upgrades](#camera-upgrades) below.

The assembled MVP box is 96 x 77 x 38 mm (5 mm taller than before, to make room for the GPS parts above the camera and cooler). With the hood and the zip-tie lug it is 96 x 101 x 38 mm.

**What changed for the GPS module:**
- **Lid:** two shallow pockets underneath that locate the GPS board and the antenna (3 mm walls), four screw bosses for the GPS brackets, a 1 mm relief for the solder joints on the board's back, a 20 mm square window above the antenna, and the 1/4"-20 nut moves about 9 mm toward the back so its boss clears the pockets. The vent slots are a little shorter at the front.
- **Tub:** the right wall is closed (no USB-A opening or zip-tie lug, since nothing plugs in there now), and there's a **finger notch under the microSD slot** on the left: the wall and floor edge are scooped away from the bottom up to the slot, so a fingertip or nail can get under the card's end to pull it out. The notch is 18 mm wide and reaches about 2.5 mm under the card; adjust it with `sd_notch`.
- The hood is unchanged.

**Status light (Dec 2026):** the tub's rear wall has a 5.2 mm round hole for a 5 mm RGB LED, centred over the USB-C opening and half way between its top and the lid. That's the side you see from the driver's seat. Change it with `led_hole` (0 = no hole) and `led_xz`. **Already printed your tub?** You don't need to reprint it: drill a 5 mm hole in the rear wall, centred over the USB-C opening, 24 mm up from the bottom of the box on the `pi4` tub (23 mm on `mvp`; about 10 mm above the top edge of the USB-C opening).

## GPS shield (optional)

![GPS shield cups](renders/gps_shield.png)

If the GPS won't lock, or `cgps -s` shows satellites with weak signal (SNR in the teens or lower) while the camera is running, the Pi and the camera ribbon may be drowning out the satellites. The Pi 4's USB 3.0 ports and the CSI ribbon both put out noise near the GPS frequency (1575 MHz). The fix is a grounded metal screen **between** the GPS and the Pi, with the antenna's sky face left open.

The **shield cups** are the two GPS brackets with a solid floor and walls added. They use the same bosses under the lid, so the lid and tub you already printed don't change. Every variant builds them and checks them against the lid, the tub and every stand-in, and none clash. They're trimmed where they would hit something: the lid's lip and screw columns, the 1/4"-20 nut boss, and a 3 mm (`gps_cam_gap`) space round the camera. So some walls have notches or are lower in places, more so on the HQ variants.

- **Board cup:** the board bracket's ring is filled in as a solid 2 mm floor, 0.5 mm below the module's parts. Same 4 corner posts. Walls go up to 0.4 mm under the lid, outside the lid's locating pocket. A **slot at the left end** lets the 4 GPS wires out, a **notch in the right wall** lets the antenna cable in, and there's a **ground lug** with a 2.4 mm hole at the rear left.
- **Antenna cup:** a solid floor under the antenna, with 1.8 mm of room for the u.FL cable between the floor and the antenna's back (it was 3 mm with the open bracket). The ring that clamps the antenna sits on the floor, with the same notch for the cable. Walls go up the antenna's sides and stop below its top face, so they don't block the sky. The window in the lid is unchanged.

**Copper tape:** cover the **outside only**: the underside of both floors and the outer faces of the walls. Don't put tape inside the cups. The board's parts sit 0.5 mm above the floor, and copper there could short them. Overlap the pieces by a few millimetres and press the seams down hard. If your tape's adhesive isn't conductive, put a dab of solder across each seam. Run one strip across from one cup's floor to the other, so both cups are joined. Wrap the tape round the edges of the wire slot and keep it 1-2 mm back from the wires' solder joints. Keep tape off the lid and away from the sky window.

**Ground wire:** cut a female jumper wire to about 15 cm. Push the stripped end through the lug's hole, fold it flat, and solder it to the tape on the lug (copper tape takes solder easily). Plug it onto a **free GND pin: pin 20** (pin 6 is the GPS and pin 9 is the status LED; 25, 30, 34 and 39 are also GND).

**Fitting:** same as step 4 of the assembly below, but with the cups instead of the brackets. The antenna goes in its pocket and the antenna cup goes over it, with the cable coming out through the ring's notch and the wall notch toward the board. Then the module goes in its pocket and the board cup goes over it, with the wires down through the slot and the cable in through the right-hand notch. Use 2 x M2.5 x 10 for the antenna cup and 2 x M2.5 x 8 for the board cup.

**Check it** with a multimeter before you close the lid. You should get a beep between the tape on each cup and the ground wire's pin, and **no** beep between the tape and any of the 4 GPS wires.

**Test it:** run `cgps -s` with the lid on, the camera running (`sudo systemctl start alpr-device`) and the box under open sky. Then compare satellites seen and used, and their SNR, with the shield and without it (the plain brackets). To check whether the Pi is to blame at all, compare `cgps -s` with the service running and with it stopped (`sudo systemctl stop alpr-device`). Print the cups in the same material as the box (ASA or PETG). They print as they are, floor down, with no supports.

Set `gps_shield=False` to stop building them. You can also tune `gps_sh_wall`, `gps_sh_floor`, `gps_sh_cable` (cable room under the antenna), `gps_sh_gap` and `gps_sh_lug`.

## Print settings

**Material:** use **ASA** if your printer has an enclosure, or **PETG** if it doesn't. Don't use PLA, because it softens around 55 °C and a car parked in the sun gets hotter than that behind the glass. PETG holds up to about 70 °C and works for the MVP. ASA holds up to about 95 °C and resists UV, so it's the better choice for a box that lives on the windshield. Print the tub and lid in **white or light grey** so they absorb less sun. Print the hood in **matte black** so it doesn't reflect light into the lens.

| Setting | PETG | ASA |
|---|---|---|
| Nozzle / layer height | 0.4 mm / 0.2 mm | 0.4 mm / 0.2 mm |
| Nozzle / bed temperature | 235-245 °C / 75-80 °C | 250-260 °C / 100-110 °C |
| Part cooling fan | 30-50 % | 0-20 % (keep the enclosure closed) |
| Walls (perimeters) | 4 | 4 |
| Top / bottom layers | 5 / 5 | 5 / 5 |
| Infill | 30 % gyroid (40 % for the lid) | same |
| Supports | **none needed** | none |
| Adhesion | glue stick on PEI (stops PETG pulling chunks off the bed) | 5 mm brim, glue stick |

Print orientation is already set in the STLs, so just drop them on the bed. Everything prints without supports: the screw columns have 45° undersides, and the camera window and port openings bridge short gaps. Expect about 60-80 g of filament and roughly 5-6 hours in total at normal speeds.

## Hardware

| Qty | Part | Where |
|---|---|---|
| 4 | M2.5 x 6 mm screws | Pi onto the floor standoffs (they thread straight into the plastic) |
| 4 | M2 x 5 mm self-tapping screws | Camera Module 3 onto the front-wall standoffs |
| 6 | M2.5 x 8 mm screws | 2 for the hood through the front wall, 4 for the GPS brackets (they thread into bosses under the lid) |
| (4) | M2.5 x 10 mm screws | Only with the GPS shield cups: the antenna cup's 2 ears are 3 mm thick, so 10 mm screws get the same thread as before (8 mm still hold with 5 mm of thread). The board cup uses the 8 mm screws, like the bracket |
| (1) | Copper foil tape with conductive adhesive, 10-25 mm wide, about 1 m | Only with the GPS shield cups |
| 4 | M3 x 8 mm countersunk (flat-head) screws | Lid onto the tub |
| 1 | 1/4"-20 hex nut (7/16" across flats) | Captive in the lid, for the suction mount or the visor clip |
| 1 | 1/4"-20 x 1/2" flat-head (countersunk) screw | Visor clip only. Not in the metric screw kit: any hardware store has it |
| 4 | Female-to-female jumper wires, ~20 cm | GY-GPS6MV2 to the Pi's GPIO pins. Cut one end off and solder it to the module (see below) |
| 1 | 5 mm RGB LED (diffused) with its 3 resistors and 4 jumper wires | Status light, pushed into the hole in the rear wall from inside. Wiring is in the device's [BUILD.md](../docs/BUILD.md#5-prepare-the-status-light) |
| 1-2 | Small zip ties (4 mm or narrower) | Strain relief for the USB-C power cable (and a USB GPS cable, if you use one) |
| - | Double-sided foam tape (optional) | Only if you fit the optional RTC battery: it goes on the left inner wall |

An M2/M2.5/M3 screw assortment kit covers all of the small screws.

## Assembly

1. **Nut:** press the 1/4"-20 nut into the hex pocket on the underside of the lid. It's a snug fit. If it's loose, add a drop of CA glue. The suction mount's screw pulls the nut up against the lid, so the nut can't come out under load.
2. **Camera:** attach the 300 mm 22-to-15-pin cable to the camera first. Then screw the camera to the 4 standoffs on the inside of the front wall, with the lens through the square window and the ribbon connector at the bottom.
3. **Pi:** connect the camera cable to the Pi. Then screw the Pi onto the 4 floor standoffs with the USB-C toward the back and the USB ports toward the right wall. Fold the extra ribbon flat under the camera in the space at the front. If you fit the optional RTC battery, plug it into J5 (BAT) and stick it to the left wall above the vent slots. The device gets its time from GPS, so the battery isn't needed.
4. **GPS module and antenna** (into the lid, before it goes on the box). Details and pin numbers are in the device's [HARDWARE.md](../docs/HARDWARE.md#gps-module-gy-gps6mv2).
   - Don't fit the 4-pin header that comes with the module. Cut 4 female-to-female jumper wires to about 15 cm, keeping the female end, and solder the cut ends to the module's VCC, RX, TX and GND holes **from the chip side**, keeping the back of the board flat. Note which colour is which.
   - Plug the antenna's cable into the module's u.FL socket (press straight down until it clicks).
   - Turn the lid upside down. Put the antenna in the pocket under the window **ceramic face down** (the silver square showing through the window), cable up. Lay the **antenna bracket** (the plain ring) over its back with the notch toward the board pocket, so the cable comes out through the middle and the notch, and drive in its 2 M2.5 x 8 screws. Snug is enough: the antenna's foam pad takes up the pressure.
   - Put the module in the other pocket with its **flat back against the lid**, wire end toward the left wall (the solder joints sit in the small relief). Lay the **board bracket** over it, posts toward the board so they press on its 4 corners, with the wires coming out through the notch at the left end, and drive in its 2 M2.5 x 8 screws.
5. **Status light:** push the RGB LED into the 5.2 mm hole in the rear wall (above the USB-C opening) from the inside, until its rim stops against the wall. It's a snug fit; if it's loose, add a drop of hot glue or CA behind the rim. Plug its 4 wires onto the GPIO pins: red to pin 15, green to pin 11, blue to pin 16, the common (longest) leg to pin 9. The wires run over the Pi to the header at the front; keep them off the fan.
6. **Lid:** plug the 4 GPS wires onto the Pi's GPIO pins (VCC to pin 4, GND to pin 6, module TX to pin 10, module RX to pin 8). Fit the lid (the lip locates it) and drive in the 4 M3 countersunk screws. Don't over-tighten, because they thread into the plastic.
7. **Hood:** screw the hood onto the front with the 2 M2.5 screws.
8. **Cables:** USB-C power goes in the back. Zip-tie it to the lug under its opening so a tug on the cable doesn't pull on the Pi's connector. (A USB GPS puck, if you use one instead, goes in the lower USB-A port of the rear stack on the right side, with its own lug.)
9. **Mount:** thread the suction mount into the lid, hand-tight. Any screw length from 5 to 12 mm works. Only 1.6 mm of plastic sits above the nut, so even a short camera screw gets full thread engagement, and a long one just pokes into the empty space above the cooler. Put the mount behind the rear-view mirror with the hood level and looking straight ahead, inside the wiper sweep. Keep metal away from the window above the antenna (some mirrors have a metal bracket or a sensor housing), and don't cover the window with a sticker or tape.

Openings: USB-C power and the status LED at the back and microSD on the left, with a finger notch below it so you can swap the card without opening the box. The right wall is closed. The micro-HDMI ports, Ethernet and the USB ports are covered. Air comes in through the floor slots, rises past the Pi and cooler, and leaves through the lid and upper side slots.

## Visor mount

![visor mount](renders/visor_mount.png)

Instead of the suction mount, the box can hang from the sun visor. The clip slides onto the visor from its front edge (with the visor folded up against the roof) and screws to the lid with one **1/4"-20 x 1/2" flat-head screw** through the same captive nut. Two small keys under the clip drop into the lid vent slots either side of the nut, so the box can't twist on the screw.

- **Pick the size.** Measure the visor's thickness near its front edge and print `visor_clip_20mm`, `_25mm` or `_30mm`, whichever is closest. Each clip closes in by 2.5 mm toward its tip, so it grips a visor up to about 2 mm thinner or 1 mm thicker than its size. For any other thickness: `python3 enclosure.py --only pi4 --set "visor_sizes=(23,)"`.
- **Print it on its side**, as laid out in the file, so the layers run along the arm that flexes. Use ASA like the rest, 4 walls and 40 % infill, no supports.
- **Fit it:** put the clip on the lid with the keys in the vent slots and the U toward the camera, drive the screw in from the top until the head is flush, then slide the clip over the visor's front edge until the visor touches the inside of the U.
- **Placement:** the camera and the GPS window stay in front of the visor's edge, so the camera sees the road and the antenna sees the sky past the visor. Keep the hood level; if the visor sits at an angle when folded up, the camera points the same way, so check the aim with the field-test steps. Don't fold the visor down while driving with the box on it.
- The clip covers the two lid vent slots its keys sit in, and the visor sits 4.5 mm above the lid, which still leaves room for warm air to escape. Fit the clip on a visor **without a lit vanity mirror** if you have the choice: the mirror's wiring and metal backing sit right above the box.

## Raspberry Pi 4 build

![Pi 4 enclosure](renders/pi4_overview.png)

The Pi 4 Model B has the same 85 x 56 mm board and the same four mounting holes as the Pi 5, so the footprint, floor standoffs, camera mount, hood, lid screws and 1/4"-20 nut are all unchanged. What's different:

| | Pi 5 (`mvp`) | Pi 4 (`pi4`) |
|---|---|---|
| Right edge, rear to front | USB, USB, Ethernet | **Ethernet, USB 2.0, USB 3.0** |
| USB GPS opening (right wall, only with `gps="'usb'"`) | lower port of the rear USB stack | **lower port of the middle (USB 2.0) stack**, 20 mm further forward. The zip-tie lug moves with it |
| GPS module inside the lid | same pockets and window | same. If your fan is wired to pins 4 and 6, use pin 2 (5 V) and pin 14 (GND) for the GPS |
| Rear edge | USB-C, 2 x micro-HDMI (status LED hole above the USB-C) | USB-C, 2 x micro-HDMI, **3.5 mm audio jack**. Its barrel sticks out past the board edge, so the rear wall has a round 7.5 mm relief for it |
| Camera cable | 300 mm 22-to-15-pin (bought separately) | **the 15-pin cable that comes with the camera**. Nothing extra to buy |
| Cooling | Active Cooler, 9 mm tall | your own heatsink + fan, set by `cooler_h` |
| Box | 96 x 77 x 38 mm | 96 x 77 x 40 mm (with the default `cooler_h=20`; the GPS parts fit without making it taller) |

The USB-C power, micro-HDMI and microSD positions are the same on both boards, so those openings don't move.

**Set the fan height before you print.** Measure from the top surface of the Pi's circuit board to the highest point of your fan (or its guard), then rebuild with that number:

```bash
python3 enclosure.py --only pi4 --set cooler_h=14
```

The box grows or shrinks so there's a 4 mm air gap (`cooler_gap`) between the top of the fan and the nut boss under the lid. The default `cooler_h=20` covers a typical heatsink plus a 30 mm fan, so the printed files work with anything up to 20 mm, just with a bit of wasted height. If your fan is taller than 20 mm, you must rebuild. The fan sits right under the lid vents, so it pulls cool air down through them.

**Pi 4 assembly** (replaces steps 2 and 3 above):
1. Plug the camera's own 15-pin ribbon into the camera, then screw the camera to the front-wall standoffs as usual.
2. Plug the other end into the Pi 4's **CAMERA** connector, the one between the second micro-HDMI port and the audio jack, with the silver contacts facing the HDMI ports.
3. Screw the Pi onto the floor standoffs with USB-C at the back and Ethernet at the rear-right. The ribbon runs from the camera's bottom edge, up over the front of the board (over the GPIO header) and back to the connector. Lay it beside the fan, not across its intake, and fold the slack flat in the front space.
4. The GPS module's wires go to the GPIO pins as on the Pi 5 (pins 4, 6, 8, 10, or 2 and 14 for power if the fan uses 4 and 6). A USB puck, if you use one instead, goes in the **lower port of the middle USB stack** (USB 2.0), through the opening in the right wall.

Camera upgrades also come in Pi 4 versions: `stl/pi4_m12/` (Arducam M12) and `stl/pi4_hq/` (HQ Camera). They are the same as `m12` and `hq` below but with the Pi 4 ports and a 40 mm-inside box with no AI HAT+ (the AI HAT+ only works on a Pi 5).

## 4G inside (mockups, `pi4_lte` and `pi4_hatb`)

![4G mockup](renders/pi4_lte_xray.png)

A fit study of the Pi 4 case with the Waveshare SIM7600G-H USB dongle, a stick-on 4G antenna and the GPS parts all inside. **Don't print it yet:** the sizes marked "assumed" below need checking against real parts, so no STLs are included.

- **Box:** 140 x 77 x 62 mm, against 96 x 77 x 40 mm for `pi4`. The dongle's case is 89 mm long, and its USB plug and antenna jack stick out of opposite ends, so it can't fit the current footprint.
- **Lower deck:** the dongle sits on the floor between rails. The Pi moves up onto a printed tray that screws to four floor posts (4 x M2.5 x 8).
- **4G antenna:** a Taoglas FXUB63 (96 x 21 mm) flat on the inside of the front wall, under the camera. Its datasheet asks for at least 10 mm from metal, and 20 mm is better. The closest part, the camera board, is 10.4 mm away. The GPS antenna is 27 mm away.
- **GPS:** same pockets, window and brackets as `pi4`. To use the dongle's own GPS instead, its case has to be opened to reach the GNSS socket.

| Size | Source |
|---|---|
| Dongle case 89.2 x 45.26 x 14.62 mm | Waveshare drawing |
| USB plug 15 mm and SMA jack 7 mm past the case | Scaled from Waveshare product photos, with margin |
| 25 mm for an angled USB-A socket on the plug | Assumed |
| 18 mm for the SMA adapter (SMA male to u.FL jack) | Assumed |
| Antenna 96 x 21 x 0.2 mm | Taoglas datasheet |

Measure those and set `lte_usb_room`, `lte_sma_room`, `lte_usb`, `lte_sma` and `cooler_h` before printing. Build it with `python3 enclosure.py --only pi4_lte`; the STEP file includes the parts inside, and the fit check also reports the 4G antenna's distance to metal.

### Smaller: Waveshare 4G HAT (B) under the Pi (`pi4_hatb`)

![4G HAT (B) mockup](renders/pi4_hatb_xray.png)

The same modem and antennas, with the 65 x 32 mm Waveshare SIM7600G-H 4G HAT (B) in place of the dongle. The box is **113 x 77 x 62 mm**. The HAT lies on floor posts under the Pi and connects by USB only, so the GPS and status LED keep their header pins. All its antenna sockets are on the board, so no SMA adapter is needed.

Also not ready to print: the heights of its parts (`hatb_below`, `hatb_above`) are estimated from photos, and the angled USB plugs are assumed. The 4G antenna sets the height, because it needs 10 mm between it and the camera above. The angled USB plug at the Pi sets the length.

### Full-size 4G HAT on top of the Pi, no fan (`pi4_4ghat`)

![Case for the SIM7600NA-H HAT](renders/pi4_4ghat_xray.png)

For the Waveshare **SIM7600NA-H 4G HAT** (65 x 56 mm) plugged onto the Pi 4's header. The box is **117 x 87 x 43 mm**. Draft until the HAT is here to measure.

- **Antennas:** the 96 x 21 mm Taoglas FXUB63 sticks under the lid along the rear edge; the GPS board and its antenna stay at the front of the lid. Both plug into small u.FL sockets (the 4G one into `MAIN`).
- **Lid:** two tongues hook into the rear wall and three M3 screws hold the front corners and the right side, so no screw sits next to the 4G antenna.
- **USB link:** a short cable with right-angle plugs, from a Pi USB 2.0 port round the rear to the HAT's `USB` socket (not `USB TO UART`).
- **Serial jumpers:** take both yellow caps off the HAT's `UART JMP` block. In their default place (B) they join the modem to pins 8 and 10, which the GPS module uses.
- **GPS and status light wires:** the HAT covers the header, so solder them to the header's pin stubs on top of the HAT. The HAT's own control lines (GPIO4, GPIO6) don't touch the light's pins.
- **Camera ribbon:** the header blocks the straight way to the front, so the ribbon goes out behind the HAT and forward over the top (about 130 mm of it, estimated).
- **Build order:** camera, Pi, 11 mm M2.5 standoffs, HAT, ribbon, lid.
- **Heat:** no fan is modelled. There is room for a 5 mm stick-on heatsink on the processor.

Measure on the real HAT, then set: `hat4_gap` (Pi board to HAT), `hat4_pins_h` (yellow pins; they set the box height), `hat4_cap_h`, `hat4_plug`. Also check that the USB-C power plug reaches: the Pi sits 11 mm in from the rear wall, so the plug's body must fit through the 13 x 8 mm opening.

## Camera upgrades

These follow the "Optional camera upgrades" in the device's HARDWARE.md. The base build stays the same.

![camera upgrades](renders/camera_upgrades.png)

| Camera | Print | What changes |
|---|---|---|
| **Camera Module 3 NoIR** (night) | the normal `mvp` or `hat` files | Nothing. It's the same board, so it drops straight in. |
| **Arducam HQ IMX477 M12** (B0B1MN721K) | `stl/m12/tub_m12.stl`, `lid_m12.stl`, `hood_m12.stl` | Uses the tall box (it also has room for the AI HAT+). The camera sits 6 mm higher. The lens window is a 21 mm round hole, so the lens holder and focus ring pass through. The hood is longer (22 mm) and wider for the M12 lens. Same 4 x M2 camera screws and 2 x M2.5 hood screws. Box with hood: 96 x 108 x 46 mm. The GPS parts fit without making it taller. |
| **Raspberry Pi HQ Camera + 16 mm C-mount lens** | `stl/hq/tub_hq.stl`, `lid_hq.stl`, `hood_hq.stl` | Uses the tall box with a 15 mm longer front section. The 38 x 38 mm board sits on 18 mm standoffs, so its lens mount ends at the front wall and only the lens goes through a 31.5 mm hole, which also steadies it. **Take the tripod adapter off the camera first.** Fix it with 4 x M2.5 x 6 mm screws. The hood is a slip-on tube that pushes over the front of the lens; there are no hood screws. The box is 96 x 92 x 46 mm, and about 160 mm deep including the lens and hood. |

Check these against the real camera before printing the full part:
- **M12:** I couldn't find a drawing showing where the lens sits on the Arducam board. The model assumes it's in the same spot as on Camera Module 3 (12.5 mm from the left, 14.5 mm up from the ribbon edge). If yours is somewhere else, set `cam_lens_at` in the `m12` entry of `VARIANTS`. The window has about 1.5 mm of slack all around.
- **HQ:** measure the lens diameter and set `hq_lens_od` (default 30 mm) and `hq_lens_len` (default 45 mm). The hood grips the lens with 0.3 mm clearance (`tube_fit`). The 30 x 30 mm hole pattern and the 36 x 17.4 mm mount body come from published drawings.
- **850 nm IR illuminator:** this doesn't go in the box. Light from it would reflect off the windshield straight into the lens. Mount it outside, or press it flat against the glass through a foam gasket with its own bracket.

## Changing dimensions

Everything is parametric in [`enclosure.py`](enclosure.py) (CadQuery). The parameters at the top cover clearances, wall thickness, port positions, the camera window, the hood length and FOV, the nut size and the box heights. After you change them, rebuild:

```bash
pip install cadquery trimesh
python3 enclosure.py                       # rebuilds every variant (stl/, step/, build/) and prints a fit check
python3 enclosure.py --only mvp,hq         # just some variants
python3 enclosure.py --set fit=0.4 --set usb_a_cut="(18,10)"   # quick overrides
python3 render.py build/mvp renders        # previews (needs vtk; on headless Linux: apt install libosmesa6)
```

Each build checks that the lid seats on the tub without touching it (lip vs screw columns) and checks 3D stand-ins of the Pi 5, its ports, the Active Cooler, the AI HAT+, the camera board and lens (Camera Module 3, the M12 holder and barrel, or the HQ mount and C-mount lens), the nut, and the GPS module and antenna against every printed part and reports any clash. With the GPS inside, each build also picks the lowest box height that keeps the module and antenna clear of everything below them, then places the GPS parts so they stay at least 3 mm (`gps_cam_gap`) from the camera (3.1 mm in every variant, 4.2 mm in `hat`). The optional GPS shield cups are checked the same way, against the lid, the tub, each other and every stand-in. They stay 3 mm or more from the camera (3.0 mm in every variant, 3.2 mm in `hat`) and don't change the box height. All seven variants (mvp, hat, m12, hq, pi4, pi4_m12, pi4_hq) currently report **no clashes**. The Pi 4 stand-ins add the audio jack, the camera connector and a 30 x 30 mm fan block of height `cooler_h` over the SoC. The stand-in dimensions come from published drawings, not measured boards, so **do a quick test print first**. Print just the bottom 10 mm of the tub (stop the print early) to check the standoff hole pattern, the USB-C and microSD positions and the finger notch against your actual Pi before you commit to the full print.

Likely tweaks once the parts arrive:
- `fit` (lid lip clearance): raise it to 0.4 if the lid is tight on your printer.
- `lip_notch_clear` (default 0.8 mm): the gap between the lid lip's four cut-outs and the tub's screw columns, including the webs that join each column to the walls. Raise it if the lid still catches on the columns.
- `nut_af`: if the nut is loose or won't go in, adjust in steps of 0.1.
- `usb_a_cut` / `usbc_cut`: make them bigger if your GPS or power plug has a bulky moulded end.
- `hood_len`: shorten it if the hood touches the glass at your windshield angle.
- `gps_board` / `gps_ant`: the GY-GPS6MV2 board (36 x 25.8 mm) and its antenna (25.5 x 25.5 x 8.8 mm with the pad) come from a seller's listing. Clones vary: if yours is bigger, raise these and rebuild; the pockets grow to fit and the box gets taller only if it must. `gps_window` sets the window (0 = no hole: the plastic lets GPS through, so this works too and keeps dust out).
- `gps="'usb'"`: no GPS module, original lid, and the USB-A opening + lug back in the tub (for the VK-162 puck). `gps="'pod'"`: module in a cover on top of the lid.
- `sd_notch`: radius and centre offset of the microSD finger scoop; `(0, 0)` turns it off.
- `cam_window`: Camera Module 3's lens block is about 11.5 mm square, and the window is 13 mm.
