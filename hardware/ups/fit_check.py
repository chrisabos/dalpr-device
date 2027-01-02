"""Fit check: internal supercap UPS in the Pi 4 enclosure (Ethernet + USB jacks removed).

Builds the `pi4` enclosure from ../../enclosure/enclosure.py, drops the Ethernet and both USB
stand-ins (the jacks are desoldered), adds stand-ins for the UPS board, its two caps, the
electronics on it, the USB-C input and the rear fixing screw, and checks each one against the
tub, lid, GPS shield cups and every other stand-in.

    pip install cadquery
    python3 hardware/ups/fit_check.py

Coordinates are the enclosure's: origin at the tub's inner rear-left corner, floor top at z=3,
x to the right (USB side), y forward (camera side), z up.
"""
import pathlib
import sys

sys.argv = sys.argv[:1]
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "enclosure"))
import enclosure as E  # noqa: E402

# --- UPS geometry (keep in step with README.md) ---
BOARD = (62.0, 90.0, 1.0, 65.5)    # x0, x1, y0, y1 of the PCB
SPACER = 2.0                       # nylon spacer / foam: Pi PCB top -> UPS PCB bottom
PCB_T = 1.6
CAP_D, CAP_L = 12.5, 47.0          # Kyocera AVX SCCT47B406SRB, 40 F
CAP_Y0 = 19.0                      # cap bodies start here; leads bend down just behind
PARTS_H = 4.0                      # tallest part in the electronics zone (inductor, USB-C)
USBC = (70.0, 8.94, 7.3, 3.26)     # x0, width, depth, height of the top-mount receptacle
PI_HOLE = (64.5, 4.5)              # the Pi's rear-right mounting hole (UPS screw goes through it)


def build_enclosure():
    P = E.P
    P.update(E.VARIANTS["pi4"])
    hs = [(E.fit_height(E.G(gps_back=b)), b) for b in [1.0 * i for i in range(26)]]
    low = min(h for h, _ in hs)
    pick = [b for h, b in hs if h == low][0]
    for b in [b for h, b in hs if h == low]:
        if E.cam_gap(E.G(ih=low, gps_back=b)) >= P["gps_cam_gap"] - 0.05:
            pick = b
            break
    g = E.G(ih=low, gps_back=pick)
    tub = E.make_tub(g)
    parts = [("tub", tub), ("lid", E.make_lid(g))]
    if g.gps_in:
        brd, ant = E.make_gps_shields(g, tub)
        parts += [("gps_board_shield", brd), ("gps_antenna_shield", ant)]
    gh = E.make_ghosts(g)
    for k in ("ethernet", "usb_stack_rear", "usb_stack_front"):
        gh.pop(k)
    return g, parts + list(gh.items())


def ups_parts(g):
    x0, x1, y0, y1 = BOARD
    bz = g.pcb_top + SPACER
    top = bz + PCB_T
    c1 = x0 + 1.0 + CAP_D / 2
    c2 = x1 - 0.8 - CAP_D / 2
    ux, uw, ud, uh = USBC
    hx, hy = PI_HOLE
    return {
        "ups_pcb": E.box(x0, y0, bz, x1 - x0, y1 - y0, PCB_T),
        "cap_1": E.cyl(c1, CAP_Y0, top + CAP_D / 2, CAP_D, CAP_L, axis=(0, 1, 0)),
        "cap_2": E.cyl(c2, CAP_Y0, top + CAP_D / 2, CAP_D, CAP_L, axis=(0, 1, 0)),
        "cap_leads": E.box(x0 + 1, CAP_Y0 - 3.5, top, x1 - x0 - 2, 3.5, CAP_D - 2),
        "electronics": E.box(x0 + 0.5, y0 + 0.5, top, x1 - x0 - 1, CAP_Y0 - 4 - y0 - 0.5, PARTS_H),
        "usbc_in": E.box(ux, -g.w, top, uw, ud + g.w - y0 + 0.4, uh),   # pokes into a new rear-wall hole
        "rear_spacer": E.cyl(hx, hy, g.pcb_top, 5.0, SPACER),
        "rear_screw_head": E.cyl(hx, hy, top, 4.5, 2.0),
        "front_foam_pad": E.box(80, 50, g.pcb_top, 8, 8, SPACER),
    }


def main():
    g, parts = build_enclosure()
    ups = ups_parts(g)
    skip = {("usbc_in", "tub"), ("rear_spacer", "pi_pcb"), ("front_foam_pad", "pi_pcb")}
    clashes = 0
    print(f"box inside {g.ix:.1f} x {g.iy:.1f} x {g.ih:.1f}; Pi PCB top z={g.pcb_top:.1f}")
    for un, us in ups.items():
        gaps = []
        for pn, ps in parts:
            if (un, pn) in skip:
                continue
            v = us.intersect(ps).Volume()
            if v > 1e-3:
                print(f"  CLASH {un} x {pn}: {v:.2f} mm3")
                clashes += 1
            gaps.append((us.distance(ps), pn))
        d, pn = min(gaps)
        print(f"{un:16s} nearest {pn:20s} {d:5.2f} mm")
    print("OK, no clashes" if clashes == 0 else f"{clashes} clashes")
    return clashes


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
