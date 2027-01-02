# Internal supercap UPS for the Pi 4 box (design, rev A draft)

A small board with two 85 °C-rated supercapacitors. It sits inside the existing `pi4` enclosure, in
the space left when the Pi 4's **Ethernet jack and both USB-A stacks are desoldered**. Nothing
plugs into them in this build. When the car is switched off, it keeps the Pi running for about
**40-50 s**. That is long enough for `device/power.py` to stop reading plates, finish a short
upload and shut down cleanly. Then it cuts power completely, so the Pi boots normally on the next
drive.

Status: **circuit, fit check and a drawn schematic done; KiCad schematic and PCB not started.** Nothing here has been built.

Schematic (drawn with `schematic.py`, not yet a KiCad file, so no ERC):
[sheet 1, power](ups_schematic_1_power.png) and [sheet 2, control and Pi wiring](ups_schematic_2_control.png).

## Why not a ready-made board

The boards on Amazon (Seengreat SCap, Geekworm UPS-SCAP) are full 85 x 56 mm HATs. They don't fit
in the box, and their caps are rated to 65 °C. A dash in a Georgia summer reaches 70-90 °C. Supercaps
survive 85 °C only at **2.3 V per cell** or less, not their 2.7 V rating. This board charges two cells
in series to 4.58 V, which is 2.29 V each.

## Where it goes

Measured from the enclosure model by `fit_check.py`. All 9 stand-ins clear everything, with at
least 1.0 mm to the GPS antenna cup above the caps.

| | x (mm) | y (mm) | z (mm) | Notes |
|---|---|---|---|---|
| Free bay with the jacks removed | 61-91 | 1-67 | 9-26 | 30 x 66 x 17. Above y=35 the GPS antenna cup's floor (z=25.7) is the ceiling |
| UPS PCB | 62-90 | 1-65.5 | 10.6-12.2 | 2 mm above the Pi's PCB on a nylon spacer (rear) and a foam pad (front) |
| Caps (2x, lying along y) | 63-75.5, 76.7-89.2 | 19-66 | 12.2-24.7 | Glued to the PCB with RTV silicone |
| Electronics zone | 62.5-89.5 | 1.5-15 | up to 16.2 | Chargers, converters, logic; parts up to 4 mm tall |
| USB-C input | 70-79 | -2.4-7 | 12.2-15.5 | Top-mount receptacle at the PCB's rear edge. Needs a new ~13 x 8 mm hole in the rear wall, centred x=74.5, z=13.8 |

Fixing: one M2.5 x 10 screw goes down through the UPS PCB, a 2 mm nylon spacer, the Pi's
rear-right mounting hole (x=64.5, y=4.5) and into the tub's standoff, replacing the Pi's own
screw there. The front end rests on 2 mm foam tape. The Pi's front-right hole sits under cap 1, so
it can't take a screw head.

Run it: `pip install cadquery && python3 hardware/ups/fit_check.py`

Not in the model, so check these on the real Pi before ordering:
- **PoE header (J14, 4 pins):** it sits between the GPIO header and the Ethernet jack and is
  about 5 mm tall. It would hit the UPS PCB, so desolder it or clip it flush.
- **Small parts on the Pi** under the board: they need to be under 2 mm tall. Put Kapton tape
  over the Pi's area under the board, including the pads left by the jacks.

## Circuit

```
 USB-C (car charger, 5 V) ──┬── TVS ──┬──────────────────► TPS2121 IN1 ──┐ (priority)
   CC1/CC2: 5.1 k to GND    │         │                                  ├── OUT ─► Pi 5 V (pins 2+4)
                            │         └─► CN3125 charger ─► caps (2S)    │          + GPS 5 V pad
                            │              0.5 A, 4.58 V,   │            │
                            │              balancing        └─► TPS61022 boost 5.1 V ─► IN2
                            │                                    EN = VIN_OK or KEEPALIVE
                            └─ 15k/22k ─► VIN_OK (3.0 V) ─► Pi GPIO27 (pin 13) = "car is on"
 Pi TXD (pin 8, idles high while Linux runs) ─► KEEPALIVE
 WAKE: VIN_OK and not KEEPALIVE ─► pulls Pi GPIO3 (pin 5) low ─► wakes a Pi that halted with the car on
 BLEED: boost off ─► 100 Ω across the caps (stops ~1.3 V), so they don't sit charged in a parked car
```

**Blocks:**

1. **Input:** USB-C receptacle (power only, 5.1 kΩ on CC1 and CC2 so a USB-C car charger gives
   5 V). SMF5.0A TVS diode. The car charger has to supply about 2 A: the Pi plus 0.5 A of charging.
2. **Charger: CN3125** (LCSC C559037, ESOP-8). This is the same chip the Seengreat SCap uses. It
   charges two cells in series by itself and balances them at MID.
   - Vreg = 1.205 x (1 + R1/R2), with R1 = 280 k and R2 = 100 k, gives **4.58 V** (2.29 V per cell).
     A DNP option of R1 = 316 k gives 5.01 V: about 25 % more hold-up, but then the caps are only
     good to about 75 °C.
   - I = 1188 / R_ISET, with R_ISET = 2.37 k, gives **0.5 A**. That's about 3 minutes from empty.
     When the chip gets hot it limits its own current at 130 °C junction.
   - CE is tied to VIN through 10 k. PG (open drain, low when the caps reach 94 % of Vreg) goes
     to **CAP_OK** (pin 31, GPIO6, with the Pi's pull-up).
   - With VIN gone it draws under 3 µA from the caps.
3. **Boost: TPS61022** (LCSC C915088, VQFN 2 x 2). Steps the caps (4.58 V down to about 1.8 V)
   up to 5.1 V.
   - R1 = 750 k, R2 = 100 k, with VREF = 0.6 V, gives 5.1 V.
   - 100 pF feed-forward capacitor across R1.
   - L = 1.0 µH, Isat ≥ 9 A, DCR ≤ 12 mΩ, ≤ 6 x 6 x 4 mm (part chosen at layout).
   - Cin = 2 x 22 µF, Cout = 3 x 22 µF, all X7R 0805.
   - MODE to GND (auto PFM).
   - It has **true output disconnect** when EN is low, so with the car off and the Pi halted the
     Pi gets no power at all.
4. **Power path: TPS2121** (LCSC C485916, VQFN 2.5 x 2). This is a priority power mux: IN1 is the
   car, IN2 is the boost. It switches in 5 µs, so the Pi doesn't notice.
   - XCOMP mode, with PR1 = IN1 x 10/30 and CP2 = IN2 x 10/34. It switches to the boost when the
     car supply drops below **4.5 V**.
   - OV1 = IN1 x 10/57: cuts off a faulty charger above **6.0 V**.
   - OV2 to GND.
   - R_ILIM = 31.6 k: about **3.5 A** current limit. This is the fuse, because feeding the Pi through
     its GPIO 5 V pins skips the Pi's own polyfuse.
   - C_SS = 100 nF.
   - ST to GND.
5. **Power-fail signal:** a 15 k / 22 k divider from VIN gives **VIN_OK**, 2.97-3.12 V for a
   5.0-5.25 V input. It goes through 1 k to GPIO27. The software already reads this:
   `power_sense="gpio"`, `power_sense_pin=27`, `power_sense_on_level="high"`.
6. **Keep-alive:** the Pi's UART TXD (pin 8, already wired to the GPS's RX) stays high while Linux
   runs, and drops low once shutdown finishes. The LiFePO4wered/Pi+ uses the same trick.
   - TXD → 10 k → 1 µF filter (TXD_F) removes the short low bits of the Pi's messages to the GPS.
   - **Boost EN** = BAT54C diode-OR of VIN_OK and TXD_F, with 1 M + 100 nF to GND (about 100 ms
     hold).
   - With the car off: the Pi keeps running on the boost. When it halts, EN falls, the boost
     disconnects, and the Pi is fully off.
7. **Wake:** if the car comes back on during the last seconds of a shutdown, the Pi halts with
   power still present and would never boot.
   - Three BSS138s pull GPIO3 (pin 5) low through 100 Ω whenever VIN_OK is high and TXD_F is low.
   - A halted Pi 4 boots when GPIO3 goes low (EEPROM `WAKE_ON_GPIO=1`, the default).
   - GPIO3 is I2C SCL, which this build doesn't use.
   - Solder jumper JP1 disables it, for bench use where `sudo poweroff` should stay off.
8. **Bleed:** an AO3400A plus 2 x 200 Ω 1206 resistors across the caps, gated on (through a
   BSS138) whenever the boost is off. It discharges the caps to about 1.3 V within about an hour
   of parking, because charged caps age fastest in heat. The cost: the first ~3 minutes of the
   next drive have no backup.

**Hold-up** (2 x 40 F in series = 20 F nominal, 18 F at the -10 % tolerance; boost about 85 %
efficient; usable down to 2.0 V):

| Pi 4 load after parking | 4.58 V charge | 5.01 V charge (DNP option) |
|---|---|---|
| 3.0 W (idle, WiFi) | ~48 s (43 s at 18 F) | ~59 s |
| 3.5 W (uploading) | ~41 s (37 s at 18 F) | ~51 s |

Device settings for this board: `park_grace_s=3`, `park_upload_max_s=20`, `park_poweroff=true`.

## Wiring to the Pi

| UPS pad | Pi pin | |
|---|---|---|
| 5V | 2 and 4 | One 3-pin Dupont housing on 2, 4, 6. Use 20-22 AWG |
| GND | 6 | |
| GPS 5V, GPS GND | (GPS module) | The GPS moves off pins 4 and 6 onto these pads |
| VIN_OK | 13 (GPIO27) | "Car is on", 3.0 V |
| KEEPALIVE | 8 (GPIO14, TXD) | Splice onto the existing GPS RX wire |
| WAKE | 5 (GPIO3) | |
| CAP_OK | 31 (GPIO6) | Low = caps charged. Optional, for the software later |

The car's USB-C cable plugs into the UPS through the new rear-wall hole. The Pi's own USB-C stays
empty.

## Parts (rev A)

| Ref | Part | LCSC | Notes |
|---|---|---|---|
| C_CAP1, C_CAP2 | Kyocera AVX **SCCT47B406SRB**, 40 F 2.7 V, 12.5 x 47 mm, 5.5 mm pitch | (DigiKey/Mouser) | -40 to 85 °C at 2.3 V. Hand-soldered, not assembled by JLC. Check stock |
| U1 | CN3125 | C559037 | 2-cell supercap charger with balancing |
| U2 | TPS61022RWUR | C915088 | Boost with output disconnect (JLC extended part) |
| U3 | TPS2121RUXR | C485916 | Priority power mux (JLC extended part) |
| L1 | 1.0 µH, Isat ≥ 9 A | TBD | |
| J1 | USB-C 16-pin top-mount | TBD | |
| D1 | BAT54C | basic | |
| Q1-Q4 | BSS138 | basic | |
| Q5 | AO3400A | basic | |
| D2 | SMF5.0A | TBD | |
| R, C | 0402 / 0805 passives | basic | |

Rough cost from JLCPCB (2-layer, 5 PCBs, 2 assembled): about $45-70 shipped, plus about $10 in
caps per board. Expect about 2 weeks from ordering to boards in hand.

## Software and Pi settings

- `config.txt`: `enable_uart=1` is already set for the GPS. TXD then idles high.
- Check the EEPROM with `rpi-eeprom-config`: it needs `WAKE_ON_GPIO=1` and `POWER_OFF_ON_HALT=0`
  (both are the defaults).
- Don't use the `gpio-poweroff` overlay: it disables GPIO3 wake.
- Device config: `power_sense="gpio"`, `power_sense_pin=27`, `power_sense_on_level="high"`,
  `park_grace_s=3`, `park_upload_max_s=20`.

## Open items before ordering

1. Schematic and PCB in KiCad. The electronics zone is only about 27 x 13 mm, so passives may go
   on the bottom side, or the zone may need more room.
2. Pick the inductor and USB-C receptacle from JLC stock.
3. Confirm the PoE header and the parts under the board on the real Pi.
4. Add the rear-wall USB-C hole to `enclosure.py` (an `ups="internal"` option).
5. Bench test: hold-up time at real Pi load, switchover glitch, wake-after-halt, bleed time, and
   temperature of the CN3125 while charging.
