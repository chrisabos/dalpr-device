#!/usr/bin/env python3
"""
Parametric enclosure for the dash/windshield ALPR device (CadQuery).

Hardware (from the device MVP bill of materials):
  * Raspberry Pi 5 + official Active Cooler, or (pi4* variants) a Raspberry Pi 4 Model B
    with a heatsink + fan stack of height `cooler_h`
  * Raspberry Pi Camera Module 3 (standard lens), 25 x 24 mm board
  * Optional Hailo AI HAT+ (phase 2) -> use the "hat" variant (taller box)
  * GPS: GY-GPS6MV2 (u-blox NEO-6M, UART) board + 25 mm ceramic patch antenna, both INSIDE
    under the lid (gps="inside", default): the antenna faces up through a window in the lid, the
    board sits beside it, 4 wires to the Pi's GPIO UART. The box grows only as tall as each
    variant needs for them to clear the parts below (checked against the stand-ins).
    gps="pod": both in a cover on top of the lid instead. gps="usb": no module; the tub gets a
    USB-A opening + zip-tie lug for a VK-162 puck.
  * 12/24V -> 5V 5A buck converter OUTSIDE the box (USB-C opening + zip-tie lug)
  * Windshield suction mount with 1/4"-20 screw -> captive 1/4"-20 hex nut in the lid

Parts:
  tub   - main body: Pi standoffs, camera bosses, port cut-outs, vents
  lid   - top plate: 1/4"-20 captive nut boss, vents, 4 x M3 screws into the tub
  hood  - anti-glare camera hood, 2 x M2.5 screws through the front wall
  gps_pod - (gps="pod" only) cover over the GPS board and antenna on the lid
  gps_board_bracket, gps_antenna_bracket - (gps="inside") clamp the board and antenna under the lid
  gps_board_shield, gps_antenna_shield - (gps="inside", optional) the same brackets as RF shield cups:
            solid floor + walls, to cover in copper tape and ground; printed instead of the brackets

Coordinate frame (all mm): x = left->right, y = back->front (front faces the road),
z = up. Origin = inner rear-left corner of the tub at floor level (z=0 is the bottom face).

Usage:
  python3 enclosure.py                       # builds every variant into ./stl and ./step
  python3 enclosure.py --only mvp,hq         # just some variants
  python3 enclosure.py --set wall=2.8 --set cam_window=14
"""
import math
import os
import sys

import cadquery as cq
from cadquery import Vector as V

# ----------------------------------------------------------------------------
# PARAMETERS - change these once the real parts arrive
# ----------------------------------------------------------------------------
P = dict(
    # --- printing / shell ---
    wall=2.4,            # side wall thickness (6 perimeters at 0.4 mm)
    floor_t=3.0,         # floor thickness
    lid_t=2.6,           # lid plate thickness
    corner_r=5.0,        # outer corner radius
    fit=0.3,             # clearance per side for parts that slot together

    # --- board ---
    board="pi5",         # pi5 | pi4  (port layout + stand-ins; same 85x56 PCB and hole pattern)
    # Pi 4 only: heatsink + fan stack already fitted on the SoC. Measure from the top of
    # the PCB to the top of the fan and set cooler_h; the box height follows.
    cooler_h=20.0,       # PCB top -> top of fan (default covers a heatsink + 30 mm fan)
    cooler_gap=4.0,      # air gap above the fan (intake + room for the camera ribbon)
    cooler_xy=(14.0, 17.0, 30.0, 30.0),  # stand-in footprint x, y, w, d from PCB rear-left
    audio_x=54.0,        # Pi 4 3.5 mm jack centre from PCB left edge (sticks out past the rear edge)
    audio_cut=7.5,       # round relief in the rear wall for the jack barrel

    # --- Raspberry Pi 5 / 4 ---
    pi_l=85.0, pi_w=56.0, pi_t=1.6,
    pi_holes=((3.5, 3.5), (61.5, 3.5), (3.5, 52.5), (61.5, 52.5)),
    pi_standoff_h=4.0,   # floor -> underside of PCB
    pi_standoff_d=6.0,
    pi_screw_pilot=2.2,  # M2.5 screw threads straight into the plastic
    clear_left=3.0,      # gap PCB -> left inner wall (microSD side)
    clear_right=3.0,     # gap PCB -> right inner wall (USB side, ports poke into wall)
    clear_rear=1.0,      # gap PCB -> rear inner wall (USB-C side)
    front_zone=15.0,     # space in front of the PCB for camera + ribbon
    usbc_x=11.2,         # USB-C centre, from PCB left edge
    usb_a_y=9.0,         # centre of the USB-A stack used for the GPS, from PCB rear edge
                         # (Pi 5: rear stack at 9; Pi 4: USB 2.0 stack at 29, Ethernet is at the rear)
    sd_y=28.0,           # microSD centre, from PCB rear edge

    # --- variant switches (see VARIANTS below) ---
    hat=False,           # True = tall box (room for the Hailo AI HAT+)
    cam_kind="cm3",      # cm3 | m12 | hq  (stand-in model used for the fit check)
    cam_window_round=False,
    hood_kind="flare",   # flare = screwed-on rectangular hood; tube = slip-on lens hood (HQ)
    m12_holder=(14.0, 6.0),      # Arducam M12 lens holder block: square size, height off the board
    m12_barrel=(18.0, 20.0),     # barrel + focus/lock ring: diameter, length from the board
    hq_mount=(36.0, 17.4),       # HQ Camera C/CS mount body: diameter, length from the board
    hq_lens_od=30.0,             # C-mount lens outer diameter (measure yours!)
    hq_lens_len=45.0,            # C-mount lens length in front of the mount
    tube_grip=10.0,              # slip-on hood: length that grips the lens
    tube_fit=0.3,                # slip-on hood: diametral clearance on the lens
    tube_len=20.0,               # slip-on hood: flare length past the lens front

    # --- heights (set by variant) ---
    inner_h=27.0,        # floor top -> lid underside, MVP (Pi + Active Cooler)
    inner_h_hat=40.0,    # same, with Hailo AI HAT+ on 16 mm standoffs

    # --- Camera Module 3 ---
    cam_board=(25.0, 24.0),      # width, height
    cam_holes=((2.0, 2.0), (23.0, 2.0), (2.0, 14.5), (23.0, 14.5)),  # from board bottom-left, ribbon at bottom
    cam_lens_at=(12.5, 14.5),    # lens centre on the board
    cam_z0=1.0,                  # board bottom edge above floor top
    cam_standoff=3.0,            # board front face -> inner front wall
    cam_standoff_d=4.5,
    cam_pilot=1.7,               # M2 self-tapping
    cam_window=13.0,             # square window for the lens block
    cam_hfov=66.0, cam_vfov=41.0,  # Camera Module 3 standard lens
    fov_margin=3.0,              # extra degrees per side so the hood never vignettes
    lens_aperture=8.0,

    # --- hood ---
    hood_len=16.0,
    hood_wall=1.8,
    hood_flange_t=2.5,
    hood_flange=(46.0, 26.0),
    hood_screw_dx=19.0,          # screws at lens_x +/- this
    hood_screw_clear=2.9,        # M2.5 clearance
    hood_screw_pilot=2.1,        # M2.5 into the tub's inner bosses
    hood_boss_d=6.0, hood_boss_l=5.0,

    # --- lid fastening ---
    lid_boss_r=3.5, lid_boss_h=8.0,
    lid_pilot=2.5,               # M3 straight into plastic
    lid_clear=3.4, lid_csk=6.6,  # M3 countersunk
    lip_h=3.0, lip_t=1.6,
    lip_notch_clear=0.8,         # gap between the lid's lip cut-outs and the tub's screw columns + their webs

    # --- 1/4"-20 mount nut ---
    nut_af=11.35,                # 7/16" nut across flats (11.11) + fit
    nut_h=5.8,                   # 7/32" nut (5.56) + fit
    nut_hole=6.8,
    nut_ceiling=1.6,             # plastic above the nut (keep short camera screws engaged)
    nut_boss_d=19.0,
    nut_pos=None,                # (x, y); None = centre of the lid

    # --- openings ---
    usbc_cut=(13.0, 8.0),        # w, h  (fits a moulded USB-C plug)
    usb_a_cut=(17.0, 9.5),       # w, h  (one USB-A plug, lower port of rear stack)
    sd_cut=(15.0, 4.5),
    sd_notch=(10.5, 5.5),        # finger scoop under the microSD slot: radius, centre outside the wall
                                 # (reaches ~2.6 mm under the card's end, ~18 mm wide at the wall)
    slot_w=2.0,
    led_hole=5.2,                # status light: hole in the rear wall (faces the driver) for a 5 mm RGB LED,
                                 # pushed in from inside until its rim stops on the wall (0 = no hole)
    led_xz=None,                 # (x, z) of the LED hole; None = above the USB-C opening, half way to the lid lip

    # --- GPS pod on the lid (GY-GPS6MV2 + ceramic patch antenna) ---
    gps="inside",                # inside = GY-GPS6MV2 + antenna under the lid, sky window in the lid;
                                 # pod = both in a cover on top of the lid;
                                 # usb = no module, USB-A opening + lug in the right wall (VK-162 puck)
    gps_window=20.0,             # inside: square window over the antenna's ceramic face (0 = solid lid,
                                 # the plastic passes GPS signals; the hole just lets it "see" the sky)
    gps_pocket=(1.6, 3.0),       # inside: locating walls under the lid around board and antenna (t, h)
    gps_cable_room=3.0,          # inside: space below the antenna for the u.FL cable to bend
    gps_right=9.0,               # inside: antenna's right edge this far in from the right inner wall
    gps_gap=7.0,                 # inside: space between the board and antenna pockets (two screw bosses)
    # brackets that clamp the board and the antenna up against the lid (gps="inside")
    gps_br_t=2.0,                # bracket plate thickness
    gps_br_ring=3.5,             # ring width under the antenna's back edge / board's edges
    gps_br_post=4.0,             # board bracket: square posts under the board's 4 corners
    gps_br_comp=0.5,             # board bracket: gap under the board's parts
    gps_boss_d=5.5,              # bosses under the lid for the bracket screws
    gps_br_pilot=2.2, gps_br_clear=2.9,  # M2.5 x 8 screws: pilot in the boss, clearance in the ear
    gps_ear=6.0,                 # bracket ear width
    gps_clear=0.8,               # inside: min gap between the GPS parts and anything below them
    # RF shield cups (gps="inside"): print these INSTEAD of the two brackets. Same screws, same
    # bosses, same box: each cup is its bracket with a solid floor and walls up to the lid, so the
    # board and antenna sit in a closed tray between them and the Pi/camera. Copper tape on the
    # OUTSIDE (floor + walls), one wire to a Pi GND pin. The antenna's sky face stays open.
    gps_shield=True,             # also export the shield cups (stl/<variant>/gps_*_shield_<variant>.stl)
    gps_sh_wall=1.2,             # cup wall thickness
    gps_sh_floor=1.2,            # antenna cup floor (the board cup's floor is its 2 mm bracket plate)
    gps_sh_cable=1.8,            # antenna cup: room for the u.FL cable between the floor and the antenna
    gps_sh_gap=0.4,              # air between the cup walls and the lid's pockets / bosses / lip
    gps_sh_top=0.4,              # gap between the wall tops and the lid's underside
    gps_sh_lug=(7.0, 8.0, 2.4),  # ground lug on the board cup (out, wide, hole) for the ground wire
    # --- visor clip: slides onto the sun visor, screws into the lid's 1/4"-20 nut ---
    visor_sizes=(20.0, 25.0, 30.0),  # visor thicknesses to export clips for (measure yours)
    clip_w=36.0,                 # clip width (x); its two keys drop into the lid vent slots either side of the nut
    clip_plate_t=4.5,            # lower arm (screwed to the lid); countersunk for a 1/4"-20 flat-head screw
    clip_arm_t=3.2,              # upper arm (springs over the visor's top face)
    clip_wall_t=3.0,             # the U bend at the visor's edge
    clip_arm_len=55.0,           # upper arm length from the U bend toward the driver
    clip_grip=2.5,               # upper arm closes in by this much near its tip, for grip
    clip_key=(1.6, 8.0, 1.5),    # anti-twist keys under the plate: width, length, depth into the vent slots
    clip_csk=(13.0, 6.6),        # 1/4"-20 flat-head countersink: head diameter, through hole
    gps_cam_gap=3.0,             # inside: min gap from the camera (board, lens) to any GPS part or bracket
    gps_back=None,               # inside: move the GPS parts this far back from the front lip;
                                 # None = try 0-25 mm and keep the lowest box (e.g. behind the camera board)
    gps_board=(36.0, 25.8, 4.5), # module PCB length, width, height incl. parts (battery, chip, u.FL)
    gps_ant=(25.5, 25.5, 8.8),   # patch antenna incl. its foam pad: length, width, height
    gps_fit=0.5,                 # clearance per side around board and antenna
    gps_head=0.7,                # air above the taller of the two, under the pod roof
    gps_wall=2.0, gps_roof=1.6,  # thin roof over the antenna (plastic is transparent to GPS)
    gps_rib=1.6,                 # divider between board and antenna (has a notch for the cable)
    gps_wire_slot=(4.0, 12.0),   # lid slot under the module's 4 pads (x, y): 4 wires go down to GPIO
    gps_pad_x=2.5,               # pad row centre from the board's header end
    gps_channel=(3.0, 1.2),      # groove in the lid top for the antenna cable (width, depth)
    gps_ear_d=7.5,               # screw columns on the pod's ends
    gps_screw_clear=3.4, gps_cbore=(6.2, 5.0),  # M3 clearance; counterbore for the head (dia, depth)
    gps_lid_pilot=2.5, gps_lid_boss=(7.0, 7.0), # M3 into the lid: pilot; boss under the lid (dia, h)
    gps_mount_clear=14.0,        # pod edge -> nut centre (room for the suction mount's base)
)


# 4G modem bay (modem="dongle"): a lower deck under the Pi for the Waveshare SIM7600G-H USB dongle,
# and a flexible 4G antenna stuck inside the front wall below the camera. The Pi moves onto a printed
# tray that screws to four floor posts.
P.update(
    modem=None,                  # None | "dongle" | "hat_b" | "hat"
    lte_body=(89.2, 45.26, 14.62),   # dongle case: length, width, height (Waveshare drawing)
    lte_usb=(15.0, 12.0, 4.5),   # its USB-A plug (length scaled from a product photo, +margin)
    lte_sma=(7.0, 6.35),         # its SMA jack: length, diameter (scaled from a product photo)
    lte_xy=(20.0, 7.5),          # dongle case's rear-left corner (room on the left for the SMA adapter)
    lte_usb_room=25.0,           # dongle case -> end of a right-angle USB-A socket on its plug (assumed)
    lte_sma_room=18.0,           # dongle case -> end of the SMA adapter (assumed)
    lte_foot=0.6,                # foam under the dongle
    lte_rail=(1.6, 5.0, 0.5),    # locating rails on the floor: thickness, height, clearance
    lte_ant=(96.0, 21.0, 0.3),   # Taoglas FXUB63 flex antenna (0.2 mm + adhesive)
    lte_ant_z=0.5,               # antenna's lower edge above the floor
    lte_ant_gap=10.0,            # its datasheet: at least 10 mm from metal, 20 mm is better
    # modem="hat_b": Waveshare SIM7600G-H 4G HAT (B), lying under the Pi and wired by USB only
    hatb=(65.0, 32.0, 1.6),      # board (Waveshare drawing); holes 3.5/4.5 mm in from the edges
    hatb_xy=(24.0, 13.0),        # its rear-left corner
    hatb_below=8.5, hatb_above=4.7,  # parts under / over the board (estimated from photos: measure!)
    hatb_lift=9.0,               # floor posts under the board
    hatb_clear=2.2,              # its tallest part -> underside of the Pi's board
    # modem="hat": full-size Waveshare SIM7600NA-H 4G HAT (65 x 56 mm) plugged onto the Pi's header,
    # its USB socket wired to a Pi USB port; the 4G antenna is stuck under the lid, along the rear edge.
    # Plan positions are read off Waveshare's dimension drawing; heights are estimates: measure!
    hat4_gap=11.0,               # Pi board top -> underside of the HAT (8.5 mm socket + header base)
    hat4_modem_h=3.2,            # modem can above the HAT
    hat4_cap_h=7.7,              # round capacitor above the HAT
    hat4_pins_h=8.5,             # yellow side header and its jumper caps above the HAT
    hat4_plug=9.0,               # right-angle micro USB plug: how far it sticks out behind the HAT
    hat4_lid_screw_y=38.0,       # right side lid screw: 10 mm from the antenna (none in the rear corners)
    tongue=(14.0, 1.5, 6.0),     # lid tongues that hook into the rear wall instead: width, reach, drop
    tray_t=2.4,                  # Pi tray thickness
    tray_gap=1.0,                # dongle top -> tray
    tray_post_d=7.0,
    tray_posts=((20.0, 3.5), (112.0, 3.5), (20.0, 59.0), (112.0, 59.0)),
)


# Each variant = parameter overrides on top of P.
VARIANTS = {
    # Camera Module 3 / Module 3 NoIR, Pi 5 + Active Cooler (print this now)
    "mvp": dict(),
    # same camera, tall box with room for the Hailo AI HAT+
    "hat": dict(hat=True),
    # Arducam HQ IMX477 M12 (B0B1MN721K): same 25x24 board and holes, long M12 barrel.
    # Tall box so the camera can sit higher and the longer hood stays below the lid.
    "m12": dict(hat=True, cam_kind="m12", cam_z0=7.0, cam_window=21.0, cam_window_round=True,
                cam_hfov=60.0, cam_vfov=46.0, lens_aperture=12.0, hood_len=22.0),
    # Official Raspberry Pi HQ Camera (38x38 board, C/CS mount) + 16 mm C-mount lens.
    # Board sits on long standoffs so the mount body ends at the wall and only the
    # lens passes through; longer front section; slip-on lens hood.
    "hq": dict(hat=True, cam_kind="hq", front_zone=30.0, cam_board=(38.0, 38.0),
               cam_holes=((4.0, 4.0), (34.0, 4.0), (4.0, 34.0), (34.0, 34.0)),
               cam_lens_at=(19.0, 19.0), cam_standoff=18.0, cam_standoff_d=6.0, cam_pilot=2.1,
               cam_window=31.5, cam_window_round=True, hood_kind="tube",
               cam_hfov=22.1, cam_vfov=16.8),
}

# Raspberry Pi 4 Model B builds. Same PCB size and hole pattern as the Pi 5, but the
# right edge is swapped (Ethernet at the rear, USB 2.0 in the middle, USB 3.0 at the
# front), there is a 3.5 mm audio jack on the rear edge, and the camera uses the stock
# 15-pin ribbon. No AI HAT+ (it is Pi 5 only), so the tall camera boxes just get
# inner_h=40 without the HAT stand-in.
PI4 = dict(board="pi4", usb_a_y=29.0)
VARIANTS["pi4"] = dict(PI4)
# Pi 4 + 4G dongle and both antennas inside (mockup: check the parts marked "assumed" before printing)
VARIANTS["pi4_lte"] = dict(PI4, modem="dongle", clear_right=47.0, cam_z0=31.5, inner_h=56.5)
VARIANTS["pi4_hatb"] = dict(PI4, modem="hat_b", clear_right=20.0, cam_z0=31.5, inner_h=56.5)
# Pi 4 without a fan + full-size 4G HAT (SIM7600NA-H) on the header, both antennas under the lid
VARIANTS["pi4_4ghat"] = dict(PI4, modem="hat", cooler_h=0.0, clear_right=24.0, clear_rear=11.0, inner_h=36.0,
                             gps_right=8.8, led_xz=(101.0, 12.0))
VARIANTS["pi4_m12"] = dict(VARIANTS["m12"], **PI4, hat=False, inner_h=40.0)
VARIANTS["pi4_hq"] = dict(VARIANTS["hq"], **PI4, hat=False, inner_h=40.0)


def apply_overrides(argv):
    for i, a in enumerate(argv):
        if a == "--set" and i + 1 < len(argv):
            k, v = argv[i + 1].split("=", 1)
            P[k] = eval(v, {}, {})


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def box(x0, y0, z0, dx, dy, dz):
    return cq.Solid.makeBox(dx, dy, dz, V(x0, y0, z0))


def rbox(x0, y0, z0, dx, dy, dz, r):
    s = cq.Workplane("XY").box(dx, dy, dz, centered=False)
    if r > 0:
        s = s.edges("|Z").fillet(r)
    return s.val().translate(V(x0, y0, z0))


def cyl(x, y, z, d, h, axis=(0, 0, 1)):
    return cq.Solid.makeCylinder(d / 2, h, V(x, y, z), V(*axis))


def hexprism(x, y, z, af, h):
    return (cq.Workplane("XY").polygon(6, af / math.cos(math.pi / 6))
            .extrude(h).val().translate(V(x, y, z)))


def slot_xz(xc, y0, zc, w, h, depth, r=None):
    """rounded rectangle window in a wall normal to y, from y0 to y0+depth"""
    r = min(w, h) / 2 - 0.01 if r is None else r
    s = (cq.Workplane("XZ").center(xc, zc).rect(w, h).extrude(-depth)
         .edges("|Y").fillet(r).val())
    return s.translate(V(0, y0, 0))


def slot_yz(x0, yc, zc, w, h, depth, r=None):
    r = min(w, h) / 2 - 0.01 if r is None else r
    s = (cq.Workplane("YZ").center(yc, zc).rect(w, h).extrude(depth)
         .edges("|X").fillet(r).val())
    return s.translate(V(x0, 0, 0))


def slot_xy(xc, yc, z0, w, l, h):
    return (cq.Workplane("XY").center(xc, yc).slot2D(l, w, 90).extrude(h)
            .val().translate(V(0, 0, z0)))


def fuse(*shapes):
    out = shapes[0]
    for s in shapes[1:]:
        out = out.fuse(s)
    return out.clean()


def cut(base, *shapes):
    for s in shapes:
        base = base.cut(s)
    return base.clean()


# ----------------------------------------------------------------------------
# derived geometry
# ----------------------------------------------------------------------------
class G:
    def __init__(self, ih=None, gps_back=0.0):
        p = P
        self.hat = hat = p["hat"]
        self.ix = p["clear_left"] + p["pi_l"] + p["clear_right"]
        self.iy = p["clear_rear"] + p["pi_w"] + p["front_zone"]
        self.ih = ih or (p["inner_h_hat"] if hat else p["inner_h"])
        self.pi4 = p["board"] == "pi4"
        self.lte = p["modem"] == "dongle"
        # floor -> top of the Pi tray (0 = no modem bay, the Pi stands on the floor)
        self.bay = (p["lte_foot"] + p["lte_body"][2] + p["tray_gap"] + p["tray_t"]) if self.lte else 0.0
        self.hatb = p["modem"] == "hat_b"
        if self.hatb:   # taller floor posts instead of a tray
            self.bay = p["hatb_lift"] + p["hatb"][2] + p["hatb_above"] + p["hatb_clear"] - p["pi_standoff_h"]
        self.hat4 = p["modem"] == "hat"
        if self.pi4 and p["cooler_h"] > 0:
            # fan stack + air gap must fit under the nut boss in the middle of the lid
            nut_drop = p["nut_h"] - p["lid_t"] + p["nut_ceiling"]
            need = self.bay + p["pi_standoff_h"] + p["pi_t"] + p["cooler_h"] + p["cooler_gap"] + nut_drop
            self.ih = max(self.ih, math.ceil(need * 2) / 2)
        self.w = p["wall"]
        self.ox, self.oy = self.ix + 2 * self.w, self.iy + 2 * self.w
        self.ftop = p["floor_t"]
        self.ztop = p["floor_t"] + self.ih          # top rim of the tub = lid underside
        self.pi_x0 = p["clear_left"]
        self.pi_y0 = p["clear_rear"]
        self.pcb_z = self.ftop + self.bay + p["pi_standoff_h"]
        self.pcb_top = self.pcb_z + p["pi_t"]
        bw, bh = p["cam_board"]
        self.cam_x0 = self.ix / 2 - p["cam_lens_at"][0]
        self.cam_z0 = self.ftop + p["cam_z0"]
        self.lens_x = self.cam_x0 + p["cam_lens_at"][0]
        self.lens_z = self.cam_z0 + p["cam_lens_at"][1]
        self.cam_front_y = self.iy - p["cam_standoff"]
        br = p["lid_boss_r"]
        # lid screw bosses: two front corners, rear-left corner, rear wall between
        # the camera-connector area and the USB stack (rear-right corner is taken by USB)
        self.lid_bosses = [
            (br, br),
            (self.pi_x0 + 61.0, br),
            (br, self.iy - br),
            (self.ix - br, self.iy - br),
        ]
        # HAT on the header: underside / top of its board, and the top of its tallest part
        self.hat4_z = self.pcb_top + p["hat4_gap"]
        self.hat4_top = self.hat4_z + 1.6
        if self.hat4:    # 4G antenna under the lid, lte_ant_gap above the HAT's tallest part below it
            need = self.hat4_top + p["hat4_pins_h"] + p["lte_ant_gap"] + p["lte_ant"][2] - self.ftop
            if self.ih < need:
                self.ih = math.ceil(need * 2) / 2
                self.ztop = self.ftop + self.ih
            # no screw on the left: its column would stop the HAT going straight down onto the header
            self.lid_bosses[:2] = [(self.ix - br, p["hat4_lid_screw_y"])]
            self.ant4_y0 = p["fit"] + p["lip_t"] + 0.5
            self.ant4_y1 = self.ant4_y0 + p["lte_ant"][1]
            self.tongues = (self.ix * 0.25, self.ix * 0.75)
        elif p["modem"]:   # wider box: the rear-right corner is free
            self.lid_bosses[1] = (self.ix - br, br)
        self.gps_pod = p["gps"] == "pod"
        self.gps_in = p["gps"] == "inside"
        if self.gps_in:
            bl, bw, bh = p["gps_board"]
            al, aw, ah = p["gps_ant"]
            f, (pt, _) = p["gps_fit"], p["gps_pocket"]
            # cavities (x0, y0, x1, y1) under the lid; antenna on the right, board to its left,
            # both against the front, inside the lid's locating lip
            y1 = self.iy - p["fit"] - p["lip_t"] - 0.3 - pt - gps_back
            self.gps_back = gps_back
            ax1 = self.ix - p["gps_right"]
            self.gps_ant_cav = (ax1 - al - 2 * f, y1 - aw - 2 * f, ax1, y1)
            bx1 = self.gps_ant_cav[0] - p["gps_gap"]
            self.gps_brd_cav = (bx1 - bl - 2 * f, y1 - bw - 2 * f, bx1, y1)
            self.gps_y0 = min(self.gps_ant_cav[1], self.gps_brd_cav[1]) - pt
            # bracket screw positions: board ears left end (front) + gap (rear); antenna ears gap (front) + right end
            ax0, ay0, ax1, ay1 = self.gps_ant_cav
            bx0, by0, bx1, by1 = self.gps_brd_cav
            gx = (bx1 + ax0) / 2
            r = p["gps_boss_d"] / 2
            self.gps_brd_ears = [(bx0 - r - 0.5, by1 - r - 1.5), (gx, by0 + r + 1.5)]   # clear of the pad notch
            self.gps_ant_ears = [(gx, ay1 - r - 1.5), (ax1 + r + 0.5, (ay0 + ay1) / 2)]
            self.gps_ant_z = self.ftop + self.ih - p["gps_ant"][2]                      # top of the antenna ring
            self.gps_brd_z = self.ftop + self.ih - p["gps_board"][2] - p["gps_br_comp"]  # top of the board ring
        if self.gps_pod:
            bl, bw, bh = p["gps_board"]
            al, aw, ah = p["gps_ant"]
            f, gw = p["gps_fit"], p["gps_wall"]
            self.pod_cw = max(bw, aw) + 2 * f                         # cavity width (y)
            self.pod_cl = bl + 2 * f + p["gps_rib"] + al + 2 * f      # cavity length (x)
            self.pod_ch = max(bh, ah) + p["gps_head"]                 # cavity height
            self.pod_h = self.pod_ch + p["gps_roof"]
            self.pod_y1 = self.iy + self.w - 1.0                      # outer front, just inside the lid edge
            self.pod_y0 = self.pod_y1 - self.pod_cw - 2 * gw
            self.pod_cx0 = self.ix / 2 - self.pod_cl / 2              # cavity left (board side)
            self.pod_cy0 = self.pod_y0 + gw
            self.pod_rib_x = self.pod_cx0 + bl + 2 * f                # divider, board | antenna
            self.pod_ears = [(self.pod_cx0 - gw - p["gps_ear_d"] / 2 + 2.0, (self.pod_y0 + self.pod_y1) / 2 + 2.0),
                             (self.pod_cx0 + self.pod_cl + gw + p["gps_ear_d"] / 2 - 2.0, (self.pod_y0 + self.pod_y1) / 2 + 2.0)]
        default_nut = (self.ix / 2, self.iy / 2)
        if self.gps_pod:   # keep the suction mount's base clear of the pod
            default_nut = (self.ix / 2, min(self.iy / 2, self.pod_y0 - p["gps_mount_clear"]))
        if self.gps_in:    # nut boss under the lid clear of the GPS pockets
            default_nut = (self.ix / 2, min(self.iy / 2, self.gps_y0 - p["nut_boss_d"] / 2 - 1.0))
        self.nut_pos = p["nut_pos"] or default_nut
        # status light: straight above the USB-C power opening (clear of the rear vents, the rear-left
        # lid screw column and the Pi's rear connectors), half way up to the lid's lip
        usbc_top = self.pcb_top + 1.6 + p["usbc_cut"][1] / 2
        self.led_x, self.led_z = p["led_xz"] or (self.pi_x0 + p["usbc_x"], (usbc_top + self.ztop - p["lip_h"]) / 2)


def boss_footprint(g, bx, by, br, c, z0, h):
    """Plan shape of a lid screw column plus its webs to the walls, grown by c, as a prism."""
    out = [cyl(bx, by, z0, 2 * (br + c), h)]
    if bx - br < 0.5:
        out.append(box(-1, by - br - c, z0, bx + 1, 2 * (br + c), h))
    if bx + br > g.ix - 0.5:
        out.append(box(bx, by - br - c, z0, g.ix + 1 - bx, 2 * (br + c), h))
    if by - br < 0.5:
        out.append(box(bx - br - c, -1, z0, 2 * (br + c), by + 1, h))
    if by + br > g.iy - 0.5:
        out.append(box(bx - br - c, by, z0, 2 * (br + c), g.iy + 1 - by, h))
    return fuse(*out)


def lid_boss(g, bx, by, br, bh):
    """Screw column joined to the nearest wall(s) by webs, with a 45 deg tapered
    underside so it prints without support."""
    zb = g.ztop - bh
    pieces = [(bx, by, 2 * br, 2 * br, "c")]
    if bx - br < 0.5:
        pieces.append(((bx - 0.6) / 2, by, bx + 0.6, 2 * br, "r"))
    if bx + br > g.ix - 0.5:
        pieces.append(((bx + g.ix + 0.6) / 2, by, g.ix + 0.6 - bx, 2 * br, "r"))
    if by - br < 0.5:
        pieces.append((bx, (by - 0.6) / 2, 2 * br, by + 0.6, "r"))
    if by + br > g.iy - 0.5:
        pieces.append((bx, (by + g.iy + 0.6) / 2, 2 * br, g.iy + 0.6 - by, "r"))
    out = []
    for cx, cy, dx, dy, kind in pieces:
        wp = cq.Workplane("XY", origin=(cx, cy, zb))
        sk = wp.circle(dx / 2) if kind == "c" else wp.rect(dx, dy)
        out.append(sk.extrude(bh).val())
        wp = cq.Workplane("XY", origin=(cx, cy, zb + 0.01))
        sk = wp.circle(dx / 2) if kind == "c" else wp.rect(dx, dy)
        out.append(sk.extrude(-(min(dx, dy) / 2 - 0.2), taper=45).val())
    return fuse(*out)


# ----------------------------------------------------------------------------
# TUB
# ----------------------------------------------------------------------------
def make_tub(g):
    p = P
    w = g.w
    outer = rbox(-w, -w, 0, g.ox, g.oy, g.ztop, p["corner_r"])
    inner = rbox(0, 0, g.ftop, g.ix, g.iy, g.ih + 1, max(p["corner_r"] - w, 0.5))
    tub = outer.cut(inner)

    adds = []
    # Pi standoffs
    for hx, hy in (() if g.lte else p["pi_holes"]):
        adds.append(cyl(g.pi_x0 + hx, g.pi_y0 + hy, g.ftop - 0.1, p["pi_standoff_d"], g.bay + p["pi_standoff_h"] + 0.1))
    if g.hatb:
        (bx, by), (bl, bw, _) = p["hatb_xy"], p["hatb"]
        for hx, hy in ((3.5, 4.5), (bl - 3.5, 4.5), (3.5, bw - 4.5), (bl - 3.5, bw - 4.5)):
            adds.append(cyl(bx + hx, by + hy, g.ftop - 0.1, 5.5, p["hatb_lift"] + 0.1))
    if g.lte:
        for tx, ty in p["tray_posts"]:
            adds.append(cyl(tx, ty, g.ftop - 0.1, p["tray_post_d"], g.bay - p["tray_t"] + 0.1))
        (bx, by), (bl, bw, _), (rt, rh, rc) = p["lte_xy"], p["lte_body"], p["lte_rail"]
        for x0 in (bx + 12, bx + bl - 27):          # along both long sides
            for y0 in (by - rc - rt, by + bw + rc):
                adds.append(box(x0, y0, g.ftop - 0.1, 15, rt, rh + 0.1))
        for x0 in (bx - rc - rt, bx + bl + rc):     # end stops, either side of the SMA jack and USB plug
            for y0 in (by + 8, by + bw - 14):
                adds.append(box(x0, y0, g.ftop - 0.1, rt, 6, rh + 0.1))
    # lid screw bosses: column + 45 deg cone underneath (prints without support)
    br, bh = p["lid_boss_r"], p["lid_boss_h"]
    for bx, by in g.lid_bosses:
        adds.append(lid_boss(g, bx, by, br, bh))
    # camera standoffs (horizontal, from the front wall inwards)
    for hx, hz in p["cam_holes"]:
        adds.append(cyl(g.cam_x0 + hx, g.iy + 0.1, g.cam_z0 + hz, p["cam_standoff_d"],
                        p["cam_standoff"] + 0.1, axis=(0, -1, 0)))
    # hood screw bosses
    for sx in ((-1, 1) if p["hood_kind"] == "flare" else ()):
        adds.append(cyl(g.lens_x + sx * p["hood_screw_dx"], g.iy + 0.1, g.lens_z,
                        p["hood_boss_d"], p["hood_boss_l"] + 0.1, axis=(0, -1, 0)))
    # zip-tie lugs (outside): under the USB-C plug and under the USB-A plug
    usbc_x = g.pi_x0 + p["usbc_x"]
    adds.append(box(usbc_x - 5, -w - 5, 0, 10, 5.2, 6))
    usba_y = g.pi_y0 + p["usb_a_y"]
    usb_gps = p["gps"] == "usb"
    if usb_gps:
        adds.append(box(g.ix + w - 0.2, usba_y - 5, 0, 5.2, 10, 6))
    tub = fuse(tub, *adds)

    cuts = []
    # standoff pilot holes
    for hx, hy in (() if g.lte else p["pi_holes"]):
        cuts.append(cyl(g.pi_x0 + hx, g.pi_y0 + hy, 1.0 + g.bay, p["pi_screw_pilot"], 20))
    if g.hatb:
        (bx, by), (bl, bw, _) = p["hatb_xy"], p["hatb"]
        for hx, hy in ((3.5, 4.5), (bl - 3.5, 4.5), (3.5, bw - 4.5), (bl - 3.5, bw - 4.5)):
            cuts.append(cyl(bx + hx, by + hy, g.ftop + 1, p["pi_screw_pilot"], 20))
    # lid pilot holes
    for bx, by in g.lid_bosses:
        cuts.append(cyl(bx, by, g.ztop - 10, p["lid_pilot"], 11))
    # camera pilots
    for hx, hz in p["cam_holes"]:
        cuts.append(cyl(g.cam_x0 + hx, g.iy + w + 1, g.cam_z0 + hz, p["cam_pilot"], w + p["cam_standoff"] + 0.5, axis=(0, -1, 0)))
    # hood pilots (through wall + boss)
    for sx in ((-1, 1) if p["hood_kind"] == "flare" else ()):
        cuts.append(cyl(g.lens_x + sx * p["hood_screw_dx"], g.iy + w + 1, g.lens_z,
                        p["hood_screw_pilot"], w + p["hood_boss_l"] + 1.5, axis=(0, -1, 0)))
    # lens window
    cw = p["cam_window"]
    if p["cam_window_round"]:
        cuts.append(cyl(g.lens_x, g.iy - 1, g.lens_z, cw, w + 2, axis=(0, 1, 0)))
    else:
        cuts.append(box(g.lens_x - cw / 2, g.iy - 1, g.lens_z - cw / 2, cw, w + 2, cw))
    # rear wall: USB-C power
    uw, uh = p["usbc_cut"]
    cuts.append(slot_xz(usbc_x, -w - 1, g.pcb_top + 1.6, uw, uh, w + 2, r=2.5))
    # rear wall: status LED (5 mm). Small enough to bridge without support.
    if p["led_hole"] > 0:
        cuts.append(cyl(g.led_x, -w - 1, g.led_z, p["led_hole"], w + 2, axis=(0, 1, 0)))
    # right wall: one USB-A (USB GPS puck only)
    if usb_gps:
        aw, ah = p["usb_a_cut"]
        cuts.append(slot_yz(g.ix - 1, usba_y, g.pcb_top + 3.6, aw, ah, w + 2, r=2.0))
    if g.hat4:   # rear wall: pockets for the lid's tongues (not through the wall)
        tw, tr, td = p["tongue"]
        for xc in g.tongues:
            cuts.append(box(xc - tw / 2 - 0.5, -p["fit"] - tr + 0.1, g.ztop - td - 0.3, tw + 1, tr + 1, 3.7))
    # left wall: microSD (card is under the PCB)
    sw, sh = p["sd_cut"]
    cuts.append(slot_yz(-w - 1, g.pi_y0 + p["sd_y"], g.pcb_z - sh / 2 + 0.6, sw, sh, w + 2, r=1.5))
    # finger scoop: wall and floor edge cut away below the slot, so a fingertip or nail gets
    # under the card's end. Rises from the bottom face into the slot (prints without support).
    nr, nc = p["sd_notch"]
    if nr > 0:
        cuts.append(cyl(-w - nc, g.pi_y0 + p["sd_y"], -1, 2 * nr, g.pcb_z - 1.0 + 1)
                    if not g.bay else
                    cyl(-w - nc, g.pi_y0 + p["sd_y"], g.pcb_z - 15, 2 * nr, 14))
    # Pi 4: the 3.5 mm jack barrel pokes past the rear edge of the PCB -> round relief
    if g.pi4 and not g.hat4:
        cuts.append(cyl(g.pi_x0 + p["audio_x"], -w - 1, g.pcb_top + 3.0, p["audio_cut"], w + 2, axis=(0, 1, 0)))
    # zip-tie slots through the lugs (vertical)
    cuts.append(box(usbc_x - 2.25, -w - 3.6, -1, 4.5, 2.0, 8))
    if usb_gps:
        cuts.append(box(g.ix + w + 1.6, usba_y - 2.25, -1, 2.0, 4.5, 8))

    # vents -----------------------------------------------------------------
    s = p["slot_w"]
    if g.lte:
        for tx, ty in p["tray_posts"]:
            cuts.append(cyl(tx, ty, g.ftop + g.bay - p["tray_t"] - 9, p["pi_screw_pilot"], 10))
        for k in range(14):        # floor, under the dongle
            cuts.append(slot_xy(28 + 5.7 * k, p["lte_xy"][1] + p["lte_body"][1] / 2, -1, s, 30, g.ftop + 2))
        for yc in (12, 18, 24, 30, 36, 42, 48):     # right wall, lower deck
            cuts.append(slot_yz(g.ix - 1, yc, g.ftop + 10, s, 12, w + 2))
        for yc in (10, 48, 54):                      # left wall, lower deck (clear of the microSD notch)
            cuts.append(slot_yz(-w - 1, yc, g.ftop + 10, s, 12, w + 2))
    elif g.hatb:
        for k in range(10):        # floor, between the HAT's posts
            cuts.append(slot_xy(33 + 5 * k, 29, -1, s, 26, g.ftop + 2))
        for yc in (12, 18, 24, 30, 36, 42, 48):
            cuts.append(slot_yz(g.ix - 1, yc, g.ftop + 10, s, 12, w + 2))
        for yc in (10, 48, 54):
            cuts.append(slot_yz(-w - 1, yc, g.ftop + 10, s, 12, w + 2))
    else:
        # floor: rows of slots under the Pi (cool air in from below)
        for xc in [g.pi_x0 + x for x in (14, 19, 24, 29, 34, 39, 44, 49, 54)]:
            cuts.append(slot_xy(xc, g.pi_y0 + 28, -1, s, 34, g.ftop + 2))
        for xc in (g.pi_x0 + 71, g.pi_x0 + 76, g.pi_x0 + 81):
            cuts.append(slot_xy(xc, g.pi_y0 + 38, -1, s, 22, g.ftop + 2))
        # floor: front zone, either side of the camera
        for xc in (10, 15, 20, g.ix - 20, g.ix - 15, g.ix - 10):
            cuts.append(slot_xy(xc, g.iy - 7.5, -1, s, 8, g.ftop + 2))
    # left wall: upper slots (hot air out), clear of the microSD slot
    vz0, vz1 = g.pcb_top + 4, g.ztop - 4
    if vz1 - vz0 > 6:
        for yc in [g.pi_y0 + y for y in (10, 16, 22, 28, 34, 40, 46)]:
            cuts.append(slot_yz(-w - 1, yc, (vz0 + vz1) / 2, s, vz1 - vz0, w + 2))
    # rear wall: slots between USB-C and lid boss
    for xc in [g.pi_x0 + x for x in ((26, 31, 36, 41, 46) if g.pi4 else (26, 31, 36, 41, 46, 51))]:
        cuts.append(slot_xz(xc, -w - 1, (vz0 + vz1) / 2 + 1, s, vz1 - vz0 - 2, w + 2))
    # right wall: above the USB stack
    if g.ztop - 4 - (g.pcb_top + 17) > 5:
        z0 = g.pcb_top + 17
        for yc in [g.pi_y0 + y for y in (6, 12, 18, 24, 30, 36, 42, 48)]:
            if g.hat4 and abs(yc - g.lid_bosses[0][1]) < 5.5:
                continue
            cuts.append(slot_yz(g.ix - 1, yc, (z0 + g.ztop - 4) / 2, s, g.ztop - 4 - z0, w + 2))
    return cut(tub, *cuts)


def make_tray(g):
    """Deck between the 4G dongle and the Pi: carries the Pi's four standoffs, screws to the floor posts."""
    p = P
    zt = g.ftop + g.bay
    z0, t = zt - p["tray_t"], p["tray_t"]
    x1, y1 = p["tray_posts"][1][0] + 5.0, p["tray_posts"][2][1] + 4.5
    tray = rbox(0.5, 0.5, z0, x1 - 0.5, y1 - 0.5, t, 2.0)
    adds = [cyl(g.pi_x0 + hx, g.pi_y0 + hy, zt - 0.1, p["pi_standoff_d"], p["pi_standoff_h"] + 0.1)
            for hx, hy in p["pi_holes"]]
    tray = fuse(tray, *adds)
    cuts = [cyl(g.pi_x0 + hx, g.pi_y0 + hy, z0 - 1, p["pi_screw_pilot"], 20) for hx, hy in p["pi_holes"]]
    cuts += [cyl(tx, ty, z0 - 1, 2.9, t + 2) for tx, ty in p["tray_posts"]]
    br = p["lid_boss_r"]
    cuts.append(box(-1, -1, z0 - 1, 2 * br + 2, 2 * br + 2, t + 2))           # passes the rear-left screw column
    cuts.append(rbox(g.pi_x0 + p["pi_l"] + 3, 9, z0 - 1, 40, 47, t + 2, 3))   # opening for the USB cable
    cuts += [slot_xy(g.pi_x0 + x, g.pi_y0 + 28, z0 - 1, p["slot_w"], 34, t + 2) for x in range(14, 80, 5)]
    return cut(tray, *cuts)


# ----------------------------------------------------------------------------
# LID
# ----------------------------------------------------------------------------
def make_lid(g):
    p = P
    w, f = g.w, p["fit"]
    z = g.ztop
    lid = rbox(-w, -w, z, g.ox, g.oy, p["lid_t"], p["corner_r"])
    # locating lip that drops inside the walls
    ri = max(p["corner_r"] - w, 0.5)
    lip_o = rbox(f, f, z - p["lip_h"], g.ix - 2 * f, g.iy - 2 * f, p["lip_h"] + 0.1, ri)
    lip_i = rbox(f + p["lip_t"], f + p["lip_t"], z - p["lip_h"] - 1,
                 g.ix - 2 * (f + p["lip_t"]), g.iy - 2 * (f + p["lip_t"]), p["lip_h"] + 2, 0.5)
    lip = lip_o.cut(lip_i)
    if p["cam_board"][0] > 30:    # big camera (HQ): open the front lip above it
        lip = lip.cut(box(g.lens_x - 22, g.iy - 5, z - p["lip_h"] - 1, 44, 6, p["lip_h"] + 1))
    for bx, by in g.lid_bosses:   # notch the lip around the screw columns AND the webs joining them to the walls
        lip = lip.cut(boss_footprint(g, bx, by, p["lid_boss_r"], p["lip_notch_clear"], z - 10, 11))
    nx, ny = g.nut_pos
    # pocket goes up into the lid plate so a short (~6 mm) camera screw still gets
    # nearly full thread engagement; only nut_ceiling of plastic sits above the nut
    pocket_top = z + p["lid_t"] - p["nut_ceiling"]
    boss_h = (z - (pocket_top - p["nut_h"]))          # boss below the lid underside
    boss = cyl(nx, ny, z - boss_h, p["nut_boss_d"], boss_h + 0.1)
    extra = []
    if g.gps_pod:   # bosses under the lid that take the pod's M3 screws
        bd, bh = p["gps_lid_boss"]
        for ex, ey in g.pod_ears:
            extra.append(cyl(ex, ey, z - bh, bd, bh + 0.1))
    if g.gps_in:   # locating walls around the antenna and the board, hanging under the lid
        pt, ph = p["gps_pocket"]
        for x0, y0, x1, y1 in (g.gps_ant_cav, g.gps_brd_cav):
            ring = box(x0 - pt, y0 - pt, z - ph, x1 - x0 + 2 * pt, y1 - y0 + 2 * pt, ph + 0.1)
            extra.append(ring.cut(box(x0, y0, z - ph - 1, x1 - x0, y1 - y0, ph + 2)))
        for (ex, ey), zb in [(e, g.gps_brd_z) for e in g.gps_brd_ears] + [(e, g.gps_ant_z) for e in g.gps_ant_ears]:
            extra.append(cyl(ex, ey, zb, p["gps_boss_d"], z - zb + 0.1))
    if g.hat4:   # tongues on the rear lip: hook the lid in at the rear, then screw it down
        tw, tr, td = p["tongue"]
        for xc in g.tongues:
            extra.append(box(xc - tw / 2, f, z - td, tw, p["lip_t"], td + 0.1))
            extra.append(cq.Workplane("YZ", origin=(xc - tw / 2, 0, 0))
                         .polyline([(f + 0.1, z - td), (f + 0.1, z - td + 1.6 + tr - 0.2), (f - tr + 0.2, z - td + 1.6), (f - tr + 0.2, z - td)])
                         .close().extrude(tw).val())
    lid = fuse(lid, lip, boss, *extra)

    cuts = []
    for bx, by in g.lid_bosses:
        cuts.append(cyl(bx, by, z - 1, p["lid_clear"], p["lid_t"] + 2))
        # countersink on the outside (top) face
        cuts.append(cq.Solid.makeCone(p["lid_clear"] / 2, p["lid_csk"] / 2 + 0.1,
                                      (p["lid_csk"] - p["lid_clear"]) / 2 + 0.1,
                                      V(bx, by, z + p["lid_t"] - (p["lid_csk"] - p["lid_clear"]) / 2), V(0, 0, 1)))
    # captive 1/4"-20 nut: hex pocket opening downwards (inside), thread hole up through the top
    cuts.append(hexprism(nx, ny, z - boss_h - 0.1, p["nut_af"], p["nut_h"] + 0.1))
    cuts.append(cyl(nx, ny, z - boss_h - 1, p["nut_hole"], boss_h + p["lid_t"] + 2))
    # vents: slots either side of the nut boss, above the Active Cooler
    s = p["slot_w"]
    vy0, vy1 = g.pi_y0 + 11, g.pi_y0 + 45
    if g.hat4:   # clear of the 4G antenna
        vy0 = g.ant4_y1 + 2
    if g.gps_pod:
        vy1 = min(vy1, g.pod_y0 - 2)
    if g.gps_in:
        vy1 = min(vy1, g.gps_y0 - 2)
    g.vent_y = (vy0, vy1)
    for dx in (-36, -31, -26, -21, -16, 16, 21, 26, 31, 36):
        cuts.append(slot_xy(nx + dx, (vy0 + vy1) / 2, z - 1, s, vy1 - vy0, p["lid_t"] + 2))
    if g.gps_in:   # bracket screw pilots; shallow relief for the solder joints on the board's back
        for (ex, ey), zb in [(e, g.gps_brd_z) for e in g.gps_brd_ears] + [(e, g.gps_ant_z) for e in g.gps_ant_ears]:
            cuts.append(cyl(ex, ey, zb - 1, p["gps_br_pilot"], min(z - zb + 1 + 1.5, 9.0)))
        bx0, by0, bx1, by1 = g.gps_brd_cav
        cuts.append(box(bx0 + p["gps_fit"] + 0.5, (by0 + by1) / 2 - 7, z - 0.1, 5.0, 14, 1.1))
    if g.gps_in and p["gps_window"] > 0:   # sky window over the antenna's ceramic face
        x0, y0, x1, y1 = g.gps_ant_cav
        wn = p["gps_window"]
        cuts.append(rbox((x0 + x1 - wn) / 2, (y0 + y1 - wn) / 2, z - 1, wn, wn, p["lid_t"] + 2, 3.0))
    if g.gps_pod:
        zt = z + p["lid_t"]
        cy = g.pod_cy0 + g.pod_cw / 2
        # wire slot under the module's pad row (board header end is on the left, toward GPIO pin 1)
        sx, sy = p["gps_wire_slot"]
        wx = g.pod_cx0 + p["gps_fit"] + p["gps_pad_x"]
        cuts.append(box(wx - sx / 2, cy - sy / 2, z - 1, sx, sy, p["lid_t"] + 2))
        # antenna cable groove: antenna centre -> under the board
        cw_, cd_ = p["gps_channel"]
        ax = g.pod_rib_x + p["gps_rib"] + p["gps_fit"] + p["gps_ant"][0] / 2
        cuts.append(box(g.pod_rib_x - 10, cy - cw_ / 2, zt - cd_, ax - (g.pod_rib_x - 10), cw_, cd_ + 1))
        bd, bh = p["gps_lid_boss"]
        for ex, ey in g.pod_ears:
            cuts.append(cyl(ex, ey, z - bh - 1, p["gps_lid_pilot"], bh + p["lid_t"] + 2))
    return cut(lid, *cuts)


# ----------------------------------------------------------------------------
# GPS BRACKETS (gps="inside"): clamp the antenna and the board up against the lid
# ----------------------------------------------------------------------------
def _ears(plate_z, t, cav, ears):
    p = P
    x0, y0, x1, y1 = cav
    out = []
    for ex, ey in ears:
        # tab from the ear back into the plate, then a round end
        tx0, tx1 = (ex, (x0 + x1) / 2) if ex < x0 else (((x0 + x1) / 2, ex) if ex > x1 else (ex - p["gps_ear"] / 2, ex + p["gps_ear"] / 2))
        ty0, ty1 = ey - p["gps_ear"] / 2, ey + p["gps_ear"] / 2
        if x0 <= ex <= x1:   # ear in the gap between the pockets: run the tab sideways instead
            tx0, tx1 = min(ex, (x0 + x1) / 2), max(ex, (x0 + x1) / 2)
        out.append(box(tx0, ty0, plate_z, tx1 - tx0, ty1 - ty0, t))
        out.append(cyl(ex, ey, plate_z, p["gps_ear"], t))
    return out


def _ear_holes(plate_z, t, ears):
    return [cyl(ex, ey, plate_z - 1, P["gps_br_clear"], t + 2) for ex, ey in ears]


def make_gps_brackets(g):
    p = P
    t, rw, f = p["gps_br_t"], p["gps_br_ring"], p["gps_fit"]
    # antenna: ring under the back's edges, open middle for the cable, notch toward the board
    x0, y0, x1, y1 = g.gps_ant_cav
    zp = g.gps_ant_z - t
    ring = box(x0 + 0.3, y0 + 0.3, zp, x1 - x0 - 0.6, y1 - y0 - 0.6, t)
    ant = fuse(ring, *_ears(zp, t, g.gps_ant_cav, g.gps_ant_ears))
    cy = (y0 + y1) / 2
    ant = cut(ant, box(x0 + f + rw, y0 + f + rw, zp - 1, x1 - x0 - 2 * (f + rw), y1 - y0 - 2 * (f + rw), t + 2),
              box(x0 - 0.5, cy - 4.5, zp - 1, rw + f + 1, 9, t + 2), *_ear_holes(zp, t, g.gps_ant_ears))
    # board: ring below its parts, square posts up to the PCB's 4 corners, notch under the wire pads
    x0, y0, x1, y1 = g.gps_brd_cav
    zp = g.gps_brd_z - t
    bl, bw, bh = p["gps_board"]
    ring = box(x0 + 0.3, y0 + 0.3, zp, x1 - x0 - 0.6, y1 - y0 - 0.6, t)
    pc = p["gps_br_post"]
    ph = (g.ftop + g.ih - 1.6) - g.gps_brd_z
    posts = [box(px, py, g.gps_brd_z - 0.1, pc, pc, ph + 0.1)
             for px in (x0 + f, x0 + f + bl - pc) for py in (y0 + f, y0 + f + bw - pc)]
    brd = fuse(ring, *posts, *_ears(zp, t, g.gps_brd_cav, g.gps_brd_ears))
    cy = (y0 + y1) / 2
    brd = cut(brd, box(x0 + f + rw, y0 + f + rw, zp - 1, x1 - x0 - 2 * (f + rw), y1 - y0 - 2 * (f + rw), t + 2),
              box(x0 - 0.5, cy - 7, zp - 1, rw + f + 1, 14, t + 2), *_ear_holes(zp, t, g.gps_brd_ears))
    return brd, ant


# ----------------------------------------------------------------------------
# GPS SHIELD CUPS (gps="inside"): the two brackets with solid floors and walls, to cover in
# copper tape and ground. They go in place of the brackets, on the same screws and bosses.
# ----------------------------------------------------------------------------
def _grow(c, d):
    return (c[0] - d, c[1] - d, c[2] + d, c[3] + d)


def _rect(c, z0, h):
    return box(c[0], c[1], z0, c[2] - c[0], c[3] - c[1], h)


def shield_keepouts(g, tub):
    """Everything the cup walls/floors must stay clear of, other than the GPS bosses."""
    p = P
    gap, z = p["gps_sh_gap"], g.ztop
    f = p["fit"]
    out = [tub]
    # the lid's locating lip (a band just inside the tub walls)
    band = box(-5, -5, z - p["lip_h"] - gap, g.ix + 10, g.iy + 10, p["lip_h"] + gap + 2).cut(
        box(f + p["lip_t"] + gap, f + p["lip_t"] + gap, z - p["lip_h"] - 5,
            g.ix - 2 * (f + p["lip_t"] + gap), g.iy - 2 * (f + p["lip_t"] + gap), p["lip_h"] + 10))
    out.append(band)
    # the 1/4"-20 nut boss under the lid
    nx, ny = g.nut_pos
    boss_h = p["nut_h"] - p["lid_t"] + p["nut_ceiling"]
    out.append(cyl(nx, ny, z - boss_h - gap, p["nut_boss_d"] + 2 * gap, boss_h + gap + 2))
    # the tub's lid screw columns (tapered undersides reach about one radius lower)
    br, bh = p["lid_boss_r"], p["lid_boss_h"]
    for bx, by in g.lid_bosses:
        out.append(boss_footprint(g, bx, by, br, gap, z - bh - br - gap, bh + br + gap + 2))
    # stand-ins of everything below: camera parts by gps_cam_gap, the rest by gps_clear
    for n, s in make_ghosts(g).items():
        if n.startswith("gps_") or n in ("nut_1_4_20", "lid_screws") or (g.hat4 and n in ("lte_antenna", "lte_coax")):
            continue
        c = p["gps_cam_gap"] if n.startswith("cam_") else p["gps_clear"]
        bb = s.BoundingBox()
        out.append(box(bb.xmin - c, bb.ymin - c, bb.zmin - c, bb.xlen + 2 * c, bb.ylen + 2 * c, bb.zlen + 2 * c))
    return out


def make_gps_shields(g, tub):
    """Board cup + antenna cup. Each is a bracket (same ears, ring/plate and posts) plus a
    floor and four walls that wrap its pocket up to just under the lid. Trimmed clear of the lid,
    the tub and every stand-in; the ears, rings and posts are never trimmed."""
    p = P
    t, rw, f = p["gps_br_t"], p["gps_br_ring"], p["gps_fit"]
    pt = p["gps_pocket"][0]
    gap, wt = p["gps_sh_gap"], p["gps_sh_wall"]
    ztop = g.ztop
    wall_top = ztop - p["gps_sh_top"]
    keep = shield_keepouts(g, tub)
    rb = max(p["gps_ear"], p["gps_boss_d"]) / 2 + gap
    ears = {"brd": [(e, g.gps_brd_z - t) for e in g.gps_brd_ears],
            "ant": [(e, g.gps_ant_z - p["gps_sh_cable"] - p["gps_sh_floor"]) for e in g.gps_ant_ears]}

    def cup(name, cav, zf, floor_t, core):
        inner = _grow(cav, pt + gap)
        outer = _grow(inner, wt)
        ext = fuse(_rect(outer, zf, floor_t), _rect(outer, zf, wall_top - zf).cut(_rect(inner, zf - 1, wall_top - zf + 2)))
        cuts = list(keep)
        for k, lst in ears.items():
            for (ex, ey), ze in lst:
                if k == name:   # own boss: clear it above the ear
                    zb = g.gps_brd_z if k == "brd" else g.gps_ant_z
                    cuts.append(cyl(ex, ey, zb, p["gps_boss_d"] + 2 * gap, ztop - zb + 1))
                else:           # the other cup's ear + boss
                    cuts.append(cyl(ex, ey, ze - gap, 2 * rb, ztop - ze + gap + 1))
        ext = cut(ext, *cuts)
        return fuse(ext, *core), inner, outer

    # board cup: the board bracket with its plate filled in
    x0, y0, x1, y1 = cav = g.gps_brd_cav
    zp = g.gps_brd_z - t
    bl, bw, bh = p["gps_board"]
    pc = p["gps_br_post"]
    ph = (ztop - 1.6) - g.gps_brd_z
    posts = [box(px, py, g.gps_brd_z - 0.1, pc, pc, ph + 0.1)
             for px in (x0 + f, x0 + f + bl - pc) for py in (y0 + f, y0 + f + bw - pc)]
    core = [box(x0 + 0.3, y0 + 0.3, zp, x1 - x0 - 0.6, y1 - y0 - 0.6, t), *posts, *_ears(zp, t, cav, g.gps_brd_ears)]
    brd, bi, bo = cup("brd", cav, zp, t, core)
    cy = (y0 + y1) / 2
    lo, lw, lh = p["gps_sh_lug"]
    ly = bi[1] + lw / 2 + 0.5      # ground lug: rear end of the left wall, clear of the wire slot
    lug = fuse(box(bo[0] - lo + lw / 2, ly - lw / 2, zp, lo - lw / 2 + 0.5, lw, t), cyl(bo[0] - lo + lw / 2, ly, zp, lw, t))
    brd = fuse(brd, lug)
    brd = cut(brd,
              # wire slot under the module's pads (left end), as wide as the cup's inside
              box(bi[0] - 0.1, cy - 7, zp - 1, (x0 + f + rw + 0.5) - bi[0] + 0.1, 14, t + 2),
              # u.FL cable from the antenna: notch in the right wall, above the plate
              box(bi[2] - 0.1, cy - 4.5, g.gps_brd_z, wt + 0.3, 9, ztop),
              cyl(bo[0] - lo + lw / 2, ly, zp - 1, lh, t + 2),
              *_ear_holes(zp, t, g.gps_brd_ears))

    # antenna cup: ring the height of the cable room on a solid floor; ears down to the floor
    x0, y0, x1, y1 = cav = g.gps_ant_cav
    zr = g.gps_ant_z - p["gps_sh_cable"]
    zf = zr - p["gps_sh_floor"]
    ring = box(x0 + 0.3, y0 + 0.3, zr - 0.1, x1 - x0 - 0.6, y1 - y0 - 0.6, p["gps_sh_cable"] + 0.1)
    cy = (y0 + y1) / 2
    ring = cut(ring, box(x0 + f + rw, y0 + f + rw, zr - 1, x1 - x0 - 2 * (f + rw), y1 - y0 - 2 * (f + rw), 10),
               box(x0 - 0.5, cy - 4.5, zr, rw + f + 1, 9, 10))
    core = [ring, *_ears(zf, g.gps_ant_z - zf, cav, g.gps_ant_ears)]
    ant, ai, ao = cup("ant", cav, zf, p["gps_sh_floor"], core)
    ant = cut(ant, box(ao[0] - 0.1, cy - 4.5, zr, wt + 0.3, 9, ztop),   # cable notch toward the board
              # keep the cable room open: the ears' tabs stop at the ring
              box(x0 + f + rw, y0 + f + rw, zr, x1 - x0 - 2 * (f + rw), y1 - y0 - 2 * (f + rw), ztop - zr),
              box(x0 - 0.5, cy - 4.5, zr, rw + f + 1, 9, ztop - zr),
              *_ear_holes(zf, g.gps_ant_z - zf, g.gps_ant_ears))
    return brd, ant


# ----------------------------------------------------------------------------
# GPS POD (cover for the GY-GPS6MV2 board + patch antenna, on top of the lid)
# ----------------------------------------------------------------------------
def make_gps_pod(g):
    """Open-bottomed cover, built in place on the lid top. Prints roof-down without support:
    the screw columns run the full height and the cable notch is at the open end."""
    p = P
    zt = g.ztop + p["lid_t"]
    gw = p["gps_wall"]
    ox0, oy0 = g.pod_cx0 - gw, g.pod_y0
    ol, ow = g.pod_cl + 2 * gw, g.pod_y1 - g.pod_y0
    body = rbox(ox0, oy0, zt, ol, ow, g.pod_h, 3.0)
    cols = [cyl(ex, ey, zt, p["gps_ear_d"], g.pod_h) for ex, ey in g.pod_ears]
    # divider between board and antenna: locates both; notch at the bottom for the u.FL cable
    rib = box(g.pod_rib_x, g.pod_cy0, zt, p["gps_rib"], g.pod_cw, g.pod_ch + 0.1)
    pod = fuse(body, *cols).cut(box(g.pod_cx0, g.pod_cy0, zt - 1, g.pod_cl, g.pod_cw, g.pod_ch + 1))
    pod = fuse(pod, rib)
    cy = g.pod_cy0 + g.pod_cw / 2
    cuts = [box(g.pod_rib_x - 1, cy - 4, zt - 1, p["gps_rib"] + 2, 8, 4)]
    cb_d, cb_h = p["gps_cbore"]
    for ex, ey in g.pod_ears:
        cuts.append(cyl(ex, ey, zt - 1, p["gps_screw_clear"], g.pod_h + 2))
        cuts.append(cyl(ex, ey, zt + g.pod_h - cb_h, cb_d, cb_h + 1))
    return cut(pod, *cuts)


# ----------------------------------------------------------------------------
# HOOD (anti-glare)
# ----------------------------------------------------------------------------
def make_hood(g):
    """Built in tub coordinates, mounted on the outside of the front wall."""
    p = P
    if p["hood_kind"] == "tube":
        return make_tube_hood(g)
    y0 = g.iy + g.w                     # outer face of the front wall
    ft = p["hood_flange_t"]
    fw, fh = p["hood_flange"]
    cw = p["cam_window"]
    L = p["hood_len"]
    th = math.tan(math.radians(p["cam_hfov"] / 2 + p["fov_margin"]))
    tv = math.tan(math.radians(p["cam_vfov"] / 2 + p["fov_margin"]))
    a = p["lens_aperture"]
    wi, hi = max(a + 2 * L * th, cw), max(a + 2 * L * tv, cw)   # inner opening at the mouth
    hw = p["hood_wall"]

    def frustum(w0, h0, w1, h1, l, yb):
        wp = (cq.Workplane("XZ", origin=(g.lens_x, yb, g.lens_z)).rect(w0, h0)
              .workplane(offset=-l).rect(w1, h1).loft(combine=True))
        return wp.val()

    flange = (cq.Workplane("XZ", origin=(g.lens_x, y0, g.lens_z)).rect(fw, fh)
              .extrude(-ft).edges("|Y").fillet(4).val())
    outer = frustum(cw + 2 * hw, cw + 2 * hw, wi + 2 * hw, hi + 2 * hw, L, y0 + ft - 0.01)
    inner = frustum(cw, cw, wi, hi, L + 0.02, y0 + ft - 0.01)
    hood = fuse(flange, outer).cut(inner)
    if p["cam_window_round"]:
        hood = hood.cut(cyl(g.lens_x, y0 - 1, g.lens_z, cw, ft + 2, axis=(0, 1, 0)))
    else:
        hood = hood.cut(box(g.lens_x - cw / 2, y0 - 1, g.lens_z - cw / 2, cw, ft + 2, cw))
    for sx in (-1, 1):
        hood = hood.cut(cyl(g.lens_x + sx * p["hood_screw_dx"], y0 - 1, g.lens_z, p["hood_screw_clear"], ft + 2, axis=(0, 1, 0)))
    return hood.clean(), (wi, hi)


def make_tube_hood(g):
    """Slip-on round hood for a C-mount lens: grips the lens barrel, a small inner
    lip stops it at the lens front, then flares out past the field of view."""
    p = P
    od, hw = p["hq_lens_od"], p["hood_wall"]
    yf = g.cam_front_y + p["hq_mount"][1] + p["hq_lens_len"]   # lens front
    gi = od + p["tube_fit"]
    ax = (0, 1, 0)
    lip_t, lip_r = 1.2, od / 2 - 1.5
    diag = math.degrees(math.atan(math.hypot(math.tan(math.radians(p["cam_hfov"] / 2)),
                                             math.tan(math.radians(p["cam_vfov"] / 2)))))
    t = math.tan(math.radians(diag + p["fov_margin"]))
    L = p["tube_len"]
    r_mouth = max(lip_r + L * t, gi / 2)
    c = V(g.lens_x, 0, g.lens_z)
    grip = cq.Solid.makeCylinder(gi / 2 + hw, p["tube_grip"] + lip_t, c + V(0, yf - p["tube_grip"], 0), V(*ax))
    flare_o = cq.Solid.makeCone(gi / 2 + hw, r_mouth + hw, L, c + V(0, yf + lip_t - 0.01, 0), V(*ax))
    body = fuse(grip, flare_o)
    body = body.cut(cq.Solid.makeCylinder(gi / 2, p["tube_grip"] + 0.01, c + V(0, yf - p["tube_grip"] - 0.01, 0), V(*ax)))
    body = body.cut(cq.Solid.makeCylinder(lip_r, lip_t + 0.2, c + V(0, yf - 0.1, 0), V(*ax)))
    body = body.cut(cq.Solid.makeCone(lip_r, r_mouth, L + 0.02, c + V(0, yf + lip_t - 0.02, 0), V(*ax)))
    return body.clean(), (2 * r_mouth, 2 * r_mouth)


# ----------------------------------------------------------------------------
# stand-in models of the electronics, for the fit check and renders
# ----------------------------------------------------------------------------
def make_ghosts(g):
    p = P
    x0, y0, z = g.pi_x0, g.pi_y0, g.pcb_z
    t = g.pcb_top
    gh = {}
    gh["pi_pcb"] = box(x0, y0, z, p["pi_l"], p["pi_w"], p["pi_t"])
    gh["usb_c"] = box(x0 + p["usbc_x"] - 4.5, y0 - 1.0, t, 9.0, 7.5, 3.2)
    if g.pi4:
        gh["hdmi"] = fuse(box(x0 + 26.0 - 3.5, y0 - 0.5, t, 7, 7.5, 3.5), box(x0 + 39.5 - 3.5, y0 - 0.5, t, 7, 7.5, 3.5))
        gh["audio_jack"] = fuse(box(x0 + p["audio_x"] - 3.5, y0 + 0.5, t, 7, 12, 6),
                                cyl(x0 + p["audio_x"], y0 - 2.5, t + 3.0, 6.0, 3.1, axis=(0, 1, 0)))
        gh["ethernet"] = box(x0 + 85 - 21 + 2.5, y0 + 10.25 - 8, t, 21, 16, 13.5)
        gh["usb_stack_rear"] = box(x0 + 85 - 17 + 2.2, y0 + 29 - 7.35, t, 17, 14.7, 16)
        gh["usb_stack_front"] = box(x0 + 85 - 17 + 2.2, y0 + 47 - 7.35, t, 17, 14.7, 16)
        gh["csi_connector"] = box(x0 + 45 - 11, y0 + 10, t, 22, 3.5, 5.5)
        cx, cy, cw, cd = p["cooler_xy"]
        if p["cooler_h"] > 0:
            gh["fan_cooler"] = box(x0 + cx, y0 + cy, t, cw, cd, p["cooler_h"])
        else:
            gh["cpu"] = box(x0 + 22, y0 + 25, t, 15, 15, 2.4)
    else:
        gh["hdmi"] = fuse(box(x0 + 25.8 - 3.5, y0 - 0.5, t, 7, 7.5, 3.5), box(x0 + 39.2 - 3.5, y0 - 0.5, t, 7, 7.5, 3.5))
        gh["usb_stack_rear"] = box(x0 + 85 - 17 + 2.2, y0 + 9 - 7.35, t, 17, 14.7, 16)
        gh["usb_stack_front"] = box(x0 + 85 - 17 + 2.2, y0 + 27 - 7.35, t, 17, 14.7, 16)
        gh["ethernet"] = box(x0 + 85 - 21 + 2.2, y0 + 45.75 - 8, t, 21, 16, 13.5)
        gh["active_cooler"] = box(x0 + 8, y0 + 8, t, 50, 40, 9.0)
    gh["gpio_header"] = box(x0 + 7, y0 + 50, t, 51, 5, 8.5)
    gh["microsd"] = box(x0 - 2.5, y0 + p["sd_y"] - 6, z - 1.5, 15, 12, 1.5)
    if p["modem"]:
        al, ah, at = p["lte_ant"]
        ax = g.ix / 2 - al / 2
        gh["lte_antenna"] = (box(ax, g.ant4_y0, g.ztop - at, al, ah, at) if g.hat4 else
                             box(ax, g.iy - at, g.ftop + p["lte_ant_z"], al, at, ah))

        def tube(pts, d):
            path = cq.Workplane("XY").spline([V(*q) for q in pts])
            a, b = V(*pts[0]), V(*pts[1])
            return cq.Workplane(cq.Plane(a, normal=(b - a))).circle(d / 2).sweep(path).val()
    if g.lte:
        (bx, by), (bl, bw, bh) = p["lte_xy"], p["lte_body"]
        z0 = g.ftop + p["lte_foot"]
        cy, cz = by + bw / 2, z0 + bh / 2
        gh["lte_dongle"] = rbox(bx, by, z0, bl, bw, bh, 7.0)
        ul, uw, uh = p["lte_usb"]
        gh["lte_usb_plug"] = box(bx + bl, cy - uw / 2, cz - uh / 2, ul, uw, uh)
        gh["lte_usb_socket"] = box(bx + bl + 2.5, cy - 8, cz - 5, p["lte_usb_room"] - 2.5, 16, 10).cut(gh["lte_usb_plug"])
        zt = g.ftop + g.bay     # tray screws (M2.5 x 8): metal, so they count for the antenna's clearance
        gh["tray_screws"] = fuse(*[q for tx, ty in p["tray_posts"]
                                   for q in (cyl(tx, ty, zt - 8, 2.0, 8), cyl(tx, ty, zt, 4.5, 2.0))])
        sl, sd = p["lte_sma"]
        gh["lte_sma"] = cyl(bx - sl, cy, cz, sd, sl, axis=(1, 0, 0))
        gh["lte_sma_adapter"] = cyl(bx - p["lte_sma_room"], cy, cz, 9.0, p["lte_sma_room"] - 1.5, axis=(1, 0, 0)).cut(gh["lte_sma"])
        # right-angle plug in the Pi's lower USB 2.0 port, cable looping down to the dongle's socket
        px, pz = x0 + 85 + 2.3, t + 4.5
        gh["usb_link_plug"] = box(px, y0 + 29 - 8, pz - 4, 14, 16, 8)
        ex = bx + bl + p["lte_usb_room"]
        gh["usb_link_cable"] = tube([(px + 14, y0 + 29, pz), (px + 22, y0 + 29, pz), (ex - 5, y0 + 29, pz - 4),
                                     (ex - 6, y0 + 29, cz + 5)], 3.6)
        gh["lte_coax"] = tube([(ax + 2, g.iy - 1.2, g.ftop + 11), (ax - 8, g.iy - 3.0, g.ftop + 10),
                               (6.0, g.iy - 14, g.ftop + 9), (3.0, cy + 14, cz),
                               (2.2, cy + 5, cz)], 1.4)
    if g.hatb:
        (bx, by), (bl, bw, bt) = p["hatb_xy"], p["hatb"]
        zb = g.ftop + p["hatb_lift"]
        zt = zb + bt
        gh["lte_hat_pcb"] = rbox(bx, by, zb, bl, bw, bt, 3.0)
        gh["lte_hat_modem"] = box(bx + 9, by + 1.5, zt, 30, 30, 3.0)
        gh["lte_hat_regulator"] = box(bx + 46, by + 11, zt, 15, 11, p["hatb_above"])
        gh["lte_hat_below"] = box(bx + 9, by + 0.5, zb - p["hatb_below"] + 0.3, bl - 18, bw - 1, p["hatb_below"] - 0.3)
        gh["lte_hat_screws"] = fuse(*[cyl(bx + hx, by + hy, zt, 4.5, 2.0) for hx, hy in
                                      ((3.5, 4.5), (bl - 3.5, 4.5), (3.5, bw - 4.5), (bl - 3.5, bw - 4.5))])
        mx = bx + 49.5                                   # micro USB socket, on the board's front edge
        gh["lte_hat_usb"] = box(mx - 4, by + bw - 5, zt, 8, 6, 2.6)
        gh["usb_link_micro"] = box(mx - 5, by + bw + 1, zt - 2.2, 10, 10, 7)
        px, pz = x0 + 85 + 2.3, t + 4.5
        gh["usb_link_plug"] = box(px, y0 + 29 - 8, pz - 4, 14, 16, 8)
        gh["usb_link_cable"] = tube([(px + 9, y0 + 29, pz - 4), (px + 9, y0 + 33, 17.0), (px + 4, by + bw + 6, 14.5),
                                     (mx + 5, by + bw + 6, zt + 1.3)], 3.6)
        gh["lte_coax"] = tube([(ax + 2, g.iy - 1.2, g.ftop + 11), (ax + 6, g.iy - 6.0, g.ftop + 11),
                               (ax + 11, by + bw + 8, zt + 1.5), (bx - 4, by + bw - 9, zt + 2.0),
                               (bx + 3.0, by + bw - 14, zt + 1.5)], 1.4)
    if g.hat4:
        zb, zt = g.hat4_z, g.hat4_top
        gh["gpio_header"] = box(x0 + 7, y0 + 50, t, 51, 5, p["hat4_gap"])        # Pi pins + the HAT's socket
        holes = [(3.5, 3.5), (61.5, 3.5), (3.5, 52.5), (61.5, 52.5)]
        pcb = rbox(x0, y0, zb, 65, 56, 1.6, 3.0)
        gh["lte_hat_pcb"] = pcb
        gh["lte_hat_posts"] = fuse(*[cyl(x0 + a, y0 + b, t, 5.0, p["hat4_gap"]) for a, b in holes])
        gh["lte_hat_screws"] = fuse(*[cyl(x0 + a, y0 + b, zt, 4.5, 2.0) for a, b in holes])
        gh["lte_hat_modem"] = box(x0 + 16, y0 + 13, zt, 30, 30, p["hat4_modem_h"])
        gh["lte_hat_cap"] = cyl(x0 + 10.5, y0 + 43, zt, 6.6, p["hat4_cap_h"])
        gh["lte_hat_pins"] = box(x0 + 62.4, y0 + 7.5, zt, 2.6, 41, p["hat4_pins_h"])
        gh["lte_hat_jumper"] = box(x0 + 51, y0 + 13, zt, 5, 10, p["hat4_pins_h"])
        gh["lte_hat_audio"] = box(x0 + 50, y0 - 2, zt, 6.5, 14, 5.0)
        gh["lte_hat_solder"] = box(x0 + 7, y0 + 50, zt, 51, 5, 2.0)             # header pin stubs: wires go here
        gh["lte_hat_sockets"] = fuse(box(x0 + 23, y0 + 3, zt, 3, 3, 1.3), box(x0 + 36, y0 + 3, zt, 3, 3, 1.3),
                                     box(x0 + 53, y0 + 38, zt, 3, 3, 1.3))
        gh["lte_hat_button"] = box(x0 - 0.5, y0 + 28, zt, 4, 8, 3.0)
        gh["lte_hat_usb_uart"] = box(x0 - 0.7, y0 + 7, zt, 6, 8, 2.8)
        # underneath: SIM holder and regulator, hanging down toward the Pi
        gh["lte_hat_below"] = fuse(box(x0 + 34, y0 + 31, zb - 2.8, 25, 17, 2.8), box(x0 + 2, y0 + 37, zb - 4.6, 15, 10, 4.6))
        mx = x0 + 11.8                                   # micro USB socket ("USB"), rear edge
        gh["lte_hat_usb"] = box(mx - 4, y0 - 1, zt, 8, 6, 2.8)
        pl = p["hat4_plug"]
        gh["usb_link_micro"] = box(mx - 5.5, y0 - 1 - pl, zt - 2.2, 11, pl, 7)
        # right-angle USB-A plug in the Pi's lower USB 2.0 port; cable along the rear wall to the HAT
        px, pz = x0 + 85 + 2.3, t + 4.5
        gh["usb_link_plug"] = box(px, y0 + 29 - 8, pz - 4, 14, 16, 8)
        gh["usb_link_cable"] = tube([(px + 9, y0 + 21, pz), (px + 9, y0 + 12, pz + 9), (px + 2, 5.0, zt + 2.5),
                                     (px - 20, 3.0, zt + 2.0), (mx + 30, 3.0, zt + 1.3), (mx + 5.5, 4.5, zt + 1.3)], 3.4)
        # camera ribbon: the GPIO header blocks the straight way forward, so it leaves the connector
        # toward the rear, turns up behind the HAT and comes forward over the modem
        ry, rz = y0 - 3.5, zt + p["hat4_modem_h"] + 1.0
        ra, rb = x0 + 45 - 8, x0 + 42 - 8                # ribbon's left edge below / above the HAT
        yf = y0 + 59
        xc = g.lens_x - 8
        gh["ribbon"] = fuse(box(ra, ry, t + 6.4, 16, 15.5, 0.3), box(rb, ry, t + 6.4, 19, 0.3, rz - t - 6.1),
                            box(rb, ry, rz, 16, yf - ry, 0.3), box(rb, yf, g.cam_z0 + 3, xc + 16 - rb, 0.3, rz - g.cam_z0 - 2.7))
        gh["lte_coax"] = tube([(ax + 2, g.ant4_y0 + 10, g.ztop - 1.2), (ax + 8, g.ant4_y0 + 10, g.ztop - 4),
                               (x0 + 17, y0 + 6, zt + 7), (x0 + 24.5, y0 + 4.5, zt + 2.2)], 1.3)
        gh["lid_screws"] = fuse(*[q for bx, by in g.lid_bosses for q in
                                  (cyl(bx, by, g.ztop - 7, 2.4, 7.5), cyl(bx, by, g.ztop + 0.5, 3.2, 1.9))])
    if g.hat:
        hz = t + 16
        gh["hat_pcb"] = box(x0, y0, hz, 65, 56.5, 1.6)
        gh["hat_chip"] = box(x0 + 20, y0 + 15, hz + 1.6, 25, 25, 3.0)
    bw, bh = p["cam_board"]
    cy = g.cam_front_y
    gh["cam_board"] = box(g.cam_x0, cy - 1.0, g.cam_z0, bw, 1.0, bh)
    gh["cam_back_parts"] = box(g.cam_x0 + 3, cy - 3.5, g.cam_z0, bw - 6, 2.5, 6)
    k = p["cam_kind"]
    if k == "cm3":
        gh["cam_lens"] = box(g.lens_x - 5.75, cy, g.lens_z - 5.75, 11.5, 8.0, 11.5)
    elif k == "m12":
        hs, hh = p["m12_holder"]
        gh["cam_holder"] = box(g.lens_x - hs / 2, cy, g.lens_z - hs / 2, hs, hh, hs)
        d, l = p["m12_barrel"]   # barrel + focus ring start where the holder block ends
        gh["cam_lens"] = cyl(g.lens_x, cy + hh, g.lens_z, d, l - hh, axis=(0, 1, 0))
    elif k == "hq":
        d, l = p["hq_mount"]
        gh["cam_mount"] = cyl(g.lens_x, cy, g.lens_z, d, l, axis=(0, 1, 0))
        gh["cam_lens"] = cyl(g.lens_x, cy + l, g.lens_z, p["hq_lens_od"], p["hq_lens_len"], axis=(0, 1, 0))
    if g.gps_in:   # board: plain back taped to the lid, parts facing down; antenna face up
        f = p["gps_fit"]
        bl, bw, bh = p["gps_board"]
        al, aw, ah = p["gps_ant"]
        x0, y0, x1, y1 = g.gps_brd_cav
        gh["gps_board"] = box(x0 + f, y0 + f, g.ztop - 1.6, bl, bw, 1.6)
        # parts (chip, battery, u.FL) keep clear of the corner mounting holes, where the bracket posts press
        gh["gps_parts"] = box(x0 + f + 5, y0 + f + 2, g.ztop - bh, bl - 10, bw - 4, bh - 1.6)
        x0, y0, x1, y1 = g.gps_ant_cav
        gh["gps_antenna"] = box(x0 + f, y0 + f, g.ztop - ah, al, aw, ah)
        cr = min(p["gps_cable_room"], p["gps_sh_cable"]) if p["gps_shield"] else p["gps_cable_room"]
        gh["gps_cable"] = box(x0 + f + al / 2 - 2, y0 + f + aw / 2 - 2, g.ztop - ah - cr, 4, 4, cr)
    if g.gps_pod:
        zt = g.ztop + p["lid_t"]
        f = p["gps_fit"]
        bl, bw, bh = p["gps_board"]
        al, aw, ah = p["gps_ant"]
        cy = g.pod_cy0 + g.pod_cw / 2
        gh["gps_board"] = box(g.pod_cx0 + f, cy - bw / 2, zt, bl, bw, 1.6)
        gh["gps_parts"] = box(g.pod_cx0 + f + 6, cy - bw / 2 + 2, zt + 1.6, bl - 8, bw - 4, bh - 1.6)
        gh["gps_antenna"] = box(g.pod_rib_x + p["gps_rib"] + f, cy - aw / 2, zt, al, aw, ah)
    if p["led_hole"] > 0:   # 5 mm LED from inside: body in the hole, rim on the wall, legs + resistors behind
        lx, lz = g.led_x, g.led_z
        gh["status_led"] = fuse(cyl(lx, -g.w, lz, 4.9, g.w + 1.0, axis=(0, 1, 0)),
                                cyl(lx, 0.05, lz, 5.8, 1.0, axis=(0, 1, 0)),
                                box(lx - 2.5, 1.05, lz - 1.5, 5.0, 14.0, 3.0))
    nx, ny = g.nut_pos
    gh["nut_1_4_20"] = hexprism(nx, ny, g.ztop + P["lid_t"] - P["nut_ceiling"] - 5.56 - 0.05, 11.11, 5.56)
    return gh


# ----------------------------------------------------------------------------
def build(variant, outdir):
    base = dict(P)
    P.update(VARIANTS[variant])
    try:
        return _build(variant, outdir)
    finally:
        P.clear(); P.update(base)


def fit_height(g):
    """GPS inside: raise the box until the board and antenna (hanging under the lid) clear
    every stand-in below them by gps_clear. Returns the inner height needed."""
    p = P
    gh = make_ghosts(g)
    al, aw, ah = p["gps_ant"]
    r = p["gps_ear"] / 2

    def span(cav, ears):
        xs = [cav[0], cav[2]] + [e[0] - r for e in ears] + [e[0] + r for e in ears]
        return (min(xs), cav[1], max(xs), cav[3])
    ant_drop = max(ah + p["gps_cable_room"], ah + p["gps_br_t"])
    if p["gps_shield"]:   # the antenna shield cup's floor
        ant_drop = max(ant_drop, ah + p["gps_sh_cable"] + p["gps_sh_floor"])
    items = [(span(g.gps_ant_cav, g.gps_ant_ears), ant_drop),
             (span(g.gps_brd_cav, g.gps_brd_ears), p["gps_board"][2] + p["gps_br_comp"] + p["gps_br_t"])]
    need = g.ih
    skip = ("nut_1_4_20", "lid_screws", "lte_antenna", "lte_coax", "gps_board", "gps_parts", "gps_antenna", "gps_cable")
    for (x0, y0, x1, y1), drop in items:
        drop = max(drop, p["gps_pocket"][1])
        top = g.ftop
        for n, s in gh.items():
            if n in skip:
                continue
            bb = s.BoundingBox()
            if bb.xmin < x1 + 1.6 and bb.xmax > x0 - 1.6 and bb.ymin < y1 + 1.6 and bb.ymax > y0 - 1.6:
                top = max(top, bb.zmax)
        need = max(need, top + p["gps_clear"] + drop - g.ftop)
    return math.ceil(need * 2) / 2


def make_visor_clip(g, visor_t):
    """U-shaped clip, built in place on the lid: the lower arm (plate) is screwed to the lid
    through the 1/4"-20 nut; the U bend sits at the visor's front edge, just behind the GPS
    window; the upper arm runs back over the visor's top face. Profile in the YZ plane,
    extruded along x, so it prints on its side (layers along the arms, which flex)."""
    p = P
    nx, ny = g.nut_pos
    zl = g.ztop + p["lid_t"]                       # lid top
    w = p["clip_w"]
    x0 = nx - w / 2
    pt, at, wt = p["clip_plate_t"], p["clip_arm_t"], p["clip_wall_t"]
    # front of the U: keep clear of the GPS window (or of the lid's front edge)
    y_front = g.iy - 6.0
    if g.gps_in:
        x_a0, y_a0, x_a1, y_a1 = g.gps_ant_cav
        y_front = min(y_front, (y_a0 + y_a1) / 2 - p["gps_window"] / 2 - 1.0)
    y_rear = -g.w + 3.0
    zt = zl + pt                                    # plate top = visor underside
    zv = zt + visor_t                               # visor top at the U
    L = p["clip_arm_len"]
    ya_end = y_front - wt - L                       # upper arm tip (toward the driver)
    gr = p["clip_grip"]
    # profile (y, z), counter-clockwise: plate, U wall, upper arm with a grip bend and lead-in
    pts = [(y_rear, zl), (y_front, zl), (y_front, zv + at), (ya_end + 12, zv + at - gr),
           (ya_end, zv + at - gr + 4.0), (ya_end, zv - gr + 4.0 - 0.0),
           (ya_end + 12, zv - gr), (y_front - wt, zv), (y_front - wt, zt), (y_rear, zt)]
    prof = cq.Workplane("YZ", origin=(x0, 0, 0)).polyline(pts).close().extrude(w).val()
    clip = prof
    # anti-twist keys into the vent slots at nut x +/- 16
    kw, kl, kd = p["clip_key"]
    vy0, vy1 = g.vent_y
    ky = min(max(ny, vy0 + kl / 2 + 1), vy1 - kl / 2 - 1)
    keys = [box(nx + sx * 16 - kw / 2, ky - kl / 2, zl - kd, kw, kl, kd + 0.1) for sx in (-1, 1)]
    clip = fuse(clip, *keys)
    # 1/4"-20 flat-head screw: through hole + 82 deg countersink from the plate top
    hd, th = p["clip_csk"]
    depth = (hd - th) / 2 / math.tan(math.radians(41))
    clip = cut(clip, cyl(nx, ny, zl - 1, th, pt + 2),
               cq.Solid.makeCone(th / 2, hd / 2 + 0.3, depth + 0.3, V(nx, ny, zt - depth), V(0, 0, 1)))
    return clip


def cam_gap(g):
    """Smallest distance from the camera stand-ins to the GPS parts, brackets and their bosses."""
    p = P
    gh = make_ghosts(g)
    brd, ant = make_gps_brackets(g)
    zt = g.ftop + g.ih
    gps = [brd, ant] + [gh[k] for k in ("gps_board", "gps_parts", "gps_antenna", "gps_cable")]
    gps += [cyl(x, y, zb, p["gps_boss_d"], zt - zb) for (x, y), zb in
            [(q, g.gps_brd_z) for q in g.gps_brd_ears] + [(q, g.gps_ant_z) for q in g.gps_ant_ears]]
    return min(c.distance(s) for k, c in gh.items() if k.startswith("cam_") for s in gps)


def _build(variant, outdir):
    g = G()
    if g.gps_in:
        backs = [P["gps_back"]] if P["gps_back"] is not None else [1.0 * i for i in range(26)]
        hs = [(fit_height(G(gps_back=b)), b) for b in backs]
        low = min(h for h, _ in hs)
        # lowest box; among those, the frontmost spot that keeps gps_cam_gap from the camera
        cands = [b for h, b in hs if h == low]
        pick = cands[0]
        for b in cands:
            if cam_gap(G(ih=low, gps_back=b)) >= P["gps_cam_gap"] - 0.05:
                pick = b
                break
        g = G(ih=low, gps_back=pick)
    tub = make_tub(g)
    lid = make_lid(g)
    hood, mouth = make_hood(g)
    pod = make_gps_pod(g) if g.gps_pod else None
    brackets = make_gps_brackets(g) if g.gps_in else None
    shields = make_gps_shields(g, tub) if g.gps_in and P["gps_shield"] else None
    ghosts = make_ghosts(g)
    parts = [("tub", tub), ("lid", lid), ("hood", hood)] + ([("gps_pod", pod)] if pod else [])
    tray = make_tray(g) if g.lte else None
    if tray:
        parts.append(("pi_tray", tray))
    if brackets:
        parts += [("gps_board_bracket", brackets[0]), ("gps_antenna_bracket", brackets[1])]
    if shields:   # alternatives to the brackets (never fitted together with them)
        parts += [("gps_board_shield", shields[0]), ("gps_antenna_shield", shields[1])]
    clips = {t: make_visor_clip(g, t) for t in P["visor_sizes"]}

    # fit check: every stand-in vs every printed part
    report = []
    for gn, gs in ghosts.items():
        for pn, ps in parts:
            if gn == "nut_1_4_20" and pn == "lid":
                continue
            try:
                v = gs.intersect(ps).Volume()
            except Exception:
                v = 0.0
            if v > 0.5:
                report.append(f"  CLASH {gn} x {pn}: {v:.1f} mm3")
    # printed parts that go together must not overlap (e.g. the lid's lip vs the tub's screw columns)
    pairs = [(("lid", lid), ("tub", tub))] + [(("lid", lid), x) for x in parts if x[0].startswith("gps_")]
    if shields:
        pairs += [(x, ("tub", tub)) for x in parts if x[0].endswith("_shield")]
        pairs += [(("gps_board_shield", shields[0]), ("gps_antenna_shield", shields[1]))]
    for (an, a_), (bn, b_) in pairs:
        v = a_.intersect(b_).Volume()
        if v > 0.05:
            report.append(f"  CLASH {an} x {bn}: {v:.1f} mm3")
    if tray:
        for bn, b_ in (("tub", tub), ("lid", lid)):
            v = tray.intersect(b_).Volume()
            if v > 0.05:
                report.append(f"  CLASH pi_tray x {bn}: {v:.1f} mm3")
    if P["modem"]:
        # the modem's parts against everything else inside (joined pairs touch on purpose)
        mates = {frozenset(q) for q in (("lte_dongle", "lte_usb_plug"), ("lte_dongle", "lte_sma"),
                 ("lte_usb_plug", "lte_usb_socket"), ("lte_sma", "lte_sma_adapter"),
                 ("lte_usb_socket", "usb_link_cable"), ("usb_link_plug", "usb_link_cable"),
                 ("lte_sma_adapter", "lte_coax"), ("lte_antenna", "lte_coax"), ("lte_hat_usb", "lte_hat_pcb"),
                 ("usb_link_micro", "usb_link_cable"), ("usb_link_micro", "lte_hat_usb"), ("lte_hat_pcb", "lte_coax"),
                 ("lte_hat_sockets", "lte_coax"))}
        for an in [n for n in ghosts if n.startswith(("lte_", "usb_link"))]:
            for bn in ghosts:
                if an != bn and frozenset((an, bn)) not in mates and ghosts[an].intersect(ghosts[bn]).Volume() > 0.5:
                    report.append(f"  CLASH {an} x {bn}")
        # the 4G antenna's distance to metal and to the GPS antenna
        soft = ("lte_antenna", "lte_coax", "gps_")
        near = sorted((ghosts["lte_antenna"].distance(s), n) for n, s in ghosts.items() if not n.startswith(soft))
        if near[0][0] < P["lte_ant_gap"] - 0.05:
            report.append(f"  4G ANTENNA only {near[0][0]:.1f} mm from {near[0][1]}")
        print("   4G antenna to nearest parts: " + ", ".join(f"{n} {d:.1f}" for d, n in near[:5])
              + f"; to the GPS antenna {ghosts['lte_antenna'].distance(ghosts['gps_antenna']):.1f} mm")
    # visor clip sits on the lid: only its keys may enter the lid (into vent slots, so no overlap)
    for t, c in clips.items():
        v = c.intersect(lid).Volume()
        if v > 0.05:
            report.append(f"  CLASH visor_clip_{t:g} x lid: {v:.1f} mm3")
    # nut must sit inside its pocket (tiny overlap allowed from the fit tolerance)
    v = ghosts["nut_1_4_20"].intersect(lid).Volume()
    if v > 0.5:
        report.append(f"  CLASH nut x lid: {v:.1f} mm3")

    os.makedirs(os.path.join(outdir, "stl", variant), exist_ok=True)
    os.makedirs(os.path.join(outdir, "step"), exist_ok=True)
    os.makedirs(os.path.join(outdir, "build", variant), exist_ok=True)

    # print orientation: tub as-is (opening up), lid flipped (top face on the bed),
    # hood flange down
    def to_bed(s, rot=None):
        if rot:
            s = s.rotate(V(0, 0, 0), V(*rot[0]), rot[1])
        bb = s.BoundingBox()
        return s.translate(V(-bb.xmin, -bb.ymin, -bb.zmin))

    sd = os.path.join(outdir, "stl", variant)
    cq.exporters.export(cq.Workplane(obj=to_bed(tub)), os.path.join(sd, f"tub_{variant}.stl"), tolerance=0.02, angularTolerance=0.1)
    cq.exporters.export(cq.Workplane(obj=to_bed(lid, ((1, 0, 0), 180))), os.path.join(sd, f"lid_{variant}.stl"), tolerance=0.02, angularTolerance=0.1)
    # the Camera Module 3 hood is shared by mvp/hat; other cameras get their own
    hood_path = (os.path.join(outdir, "stl", "hood.stl") if P["cam_kind"] == "cm3"
                 else os.path.join(sd, f"hood_{variant}.stl"))
    cq.exporters.export(cq.Workplane(obj=to_bed(hood, ((1, 0, 0), 90))), hood_path, tolerance=0.02, angularTolerance=0.1)
    if tray:
        cq.exporters.export(cq.Workplane(obj=to_bed(tray)), os.path.join(sd, f"pi_tray_{variant}.stl"), tolerance=0.02, angularTolerance=0.1)
    for t, c in clips.items():   # on its side: the U profile flat on the bed
        cq.exporters.export(cq.Workplane(obj=to_bed(c, ((0, 1, 0), 90))), os.path.join(sd, f"visor_clip_{t:g}mm.stl"),
                            tolerance=0.02, angularTolerance=0.1)
    if brackets:   # print flat, as installed (posts up); same parts for every variant
        for n, s_ in (("gps_board_bracket", brackets[0]), ("gps_antenna_bracket", brackets[1])):
            cq.exporters.export(cq.Workplane(obj=to_bed(s_)), os.path.join(outdir, "stl", f"{n}.stl"),
                                tolerance=0.02, angularTolerance=0.1)
    if shields:   # print as installed: floor on the bed, walls up (trimmed per variant, so one pair each)
        for n, s_ in (("gps_board_shield", shields[0]), ("gps_antenna_shield", shields[1])):
            cq.exporters.export(cq.Workplane(obj=to_bed(s_)), os.path.join(sd, f"{n}_{variant}.stl"),
                                tolerance=0.02, angularTolerance=0.1)
    if pod:   # one pod fits every variant (same lid footprint); roof on the bed
        cq.exporters.export(cq.Workplane(obj=to_bed(pod, ((1, 0, 0), 180))), os.path.join(outdir, "stl", "gps_pod.stl"),
                            tolerance=0.02, angularTolerance=0.1)

    # assembled (in place) meshes for renders
    bd = os.path.join(outdir, "build", variant)
    for n, s in parts:
        cq.exporters.export(cq.Workplane(obj=s), os.path.join(bd, f"{n}.stl"), tolerance=0.05, angularTolerance=0.2)
    for n, s in ghosts.items():
        cq.exporters.export(cq.Workplane(obj=s), os.path.join(bd, f"ghost_{n}.stl"), tolerance=0.1, angularTolerance=0.3)
    # visor clip (middle size) + a stand-in visor, for the "hanging under the visor" renders
    tm = sorted(clips)[len(clips) // 2]
    cq.exporters.export(cq.Workplane(obj=clips[tm]), os.path.join(bd, "visor_clip.stl"), tolerance=0.05, angularTolerance=0.2)
    zt = g.ztop + P["lid_t"] + P["clip_plate_t"]
    yf = clips[tm].BoundingBox().ymax - P["clip_wall_t"]
    cq.exporters.export(cq.Workplane(obj=rbox(-40, yf - 140, zt, g.ox + 80, 140, tm, 8)), os.path.join(bd, "visor.stl"),
                        tolerance=0.1, angularTolerance=0.3)

    asm = cq.Assembly(name=f"alpr_enclosure_{variant}")
    asm.add(tub, name="tub", color=cq.Color(0.85, 0.85, 0.82))
    asm.add(lid, name="lid", color=cq.Color(0.85, 0.85, 0.82))
    asm.add(hood, name="hood", color=cq.Color(0.1, 0.1, 0.1))
    if pod:
        asm.add(pod, name="gps_pod", color=cq.Color(0.85, 0.85, 0.82))
    if brackets:
        asm.add(brackets[0], name="gps_board_bracket", color=cq.Color(0.3, 0.3, 0.3))
        asm.add(brackets[1], name="gps_antenna_bracket", color=cq.Color(0.3, 0.3, 0.3))
    if P["modem"]:   # mockup: include the parts inside, coloured
        if tray:
            asm.add(tray, name="pi_tray", color=cq.Color(0.55, 0.68, 0.78))
        black, orange, blue, gold, silver = ((0.13, 0.14, 0.17), (0.93, 0.45, 0.1), (0.2, 0.35, 0.75),
                                             (0.85, 0.68, 0.2), (0.75, 0.75, 0.78))
        pick = {"pi_pcb": (0.12, 0.5, 0.22), "cam_board": (0.1, 0.42, 0.2), "cam_back_parts": (0.1, 0.42, 0.2),
                "lte_dongle": black, "gpio_header": black, "fan_cooler": (0.3, 0.3, 0.33), "cam_lens": black,
                "csi_connector": black, "audio_jack": black, "lte_antenna": orange, "lte_coax": orange,
                "usb_link_plug": blue, "usb_link_cable": blue, "usb_link_micro": blue, "lte_hat_pcb": (0.1, 0.3, 0.65), "lte_hat_below": black, "ribbon": (0.93, 0.93, 0.9), "lte_hat_pins": gold, "lte_hat_jumper": gold,
                "lte_hat_audio": black, "cpu": black,
                "lte_hat_regulator": black, "lte_usb_socket": blue, "gps_board": (0.15, 0.35, 0.7),
                "gps_antenna": gold, "nut_1_4_20": gold, "lte_sma": gold, "lte_sma_adapter": gold}
        for n, s in ghosts.items():
            asm.add(s, name=n, color=cq.Color(*pick.get(n, silver)))
    asm.export(os.path.join(outdir, "step", f"alpr_enclosure_{variant}.step"))

    bb = fuse(*[s for _, s in parts]).BoundingBox()
    return dict(variant=variant, outer=(g.ox, g.oy, g.ztop + P["lid_t"]), nut=g.nut_pos,
                gps_back=getattr(g, "gps_back", None), cam_gap=cam_gap(g) if g.gps_in else None,
                shield_gap=(min(c.distance(s) for k, c in ghosts.items() if k.startswith("cam_") for s in shields)
                            if shields else None),
                overall=(bb.xlen, bb.ylen, bb.zlen), inner=(g.ix, g.iy, g.ih),
                hood_mouth=mouth, clashes=report,
                vol={n: s.Volume() for n, s in parts})


if __name__ == "__main__":
    apply_overrides(sys.argv[1:])
    here = os.path.dirname(os.path.abspath(__file__))
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else here
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else list(VARIANTS)
    for variant in only:
        r = build(variant, out)
        print(f"[{variant}] box {r['outer'][0]:.1f} x {r['outer'][1]:.1f} x {r['outer'][2]:.1f} mm, "
              f"with hood {r['overall'][0]:.1f} x {r['overall'][1]:.1f} x {r['overall'][2]:.1f} mm, "
              f"inside {r['inner'][0]:.1f} x {r['inner'][1]:.1f} x {r['inner'][2]:.1f}, nut at {r['nut'][0]:.1f}, {r['nut'][1]:.1f}"
              + (f", GPS {r['gps_back']:.1f} mm back from the front, {r['cam_gap']:.1f} mm from the camera"
                 if r["gps_back"] is not None else "")
              + (f", shield cups {r['shield_gap']:.1f} mm from the camera" if r["shield_gap"] is not None else ""))
        print(f"   hood mouth {r['hood_mouth'][0]:.1f} x {r['hood_mouth'][1]:.1f} mm; volumes (cm3): "
              + ", ".join(f"{k} {v/1000:.1f}" for k, v in r["vol"].items()))
        print("   fit check: " + ("OK, no clashes" if not r["clashes"] else "\n" + "\n".join(r["clashes"])))
