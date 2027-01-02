#!/usr/bin/env python3
"""Preview renders of the enclosure with VTK (off-screen; needs libosmesa6 on headless Linux).
Usage: python3 render.py <build_dir/variant> <out_dir>   (build_dir = output of enclosure.py)
       python3 render.py --montages <out_dir>             (overview sheets; needs Pillow)"""
import math
import os
import sys

import vtk

SHELL = (0.88, 0.88, 0.85)
HOOD = (0.16, 0.16, 0.18)
COL = {"pi": (0.12, 0.5, 0.22), "hat": (0.15, 0.35, 0.7), "metal": (0.78, 0.78, 0.82),
       "cooler": (0.3, 0.3, 0.33), "cam": (0.1, 0.42, 0.2), "dark": (0.08, 0.08, 0.08),
       "nut": (0.85, 0.68, 0.2), "led": (0.92, 0.95, 1.0),
       "modem": (0.13, 0.14, 0.17), "lte": (0.93, 0.45, 0.1), "cable": (0.2, 0.35, 0.75), "ribbon": (0.95, 0.95, 0.92)}
GCOL = {"pi_pcb": "pi", "hat_pcb": "hat", "hat_chip": "cooler", "active_cooler": "cooler",
        "gpio_header": "dark", "microsd": "dark", "cam_board": "cam", "cam_back_parts": "cam",
        "cam_lens": "dark", "cam_holder": "dark", "cam_mount": "cooler", "nut_1_4_20": "nut",
        "fan_cooler": "cooler", "audio_jack": "dark", "csi_connector": "dark",
        "gps_board": "hat", "gps_parts": "metal", "gps_antenna": "nut", "gps_cable": "dark",
        "status_led": "led", "lte_dongle": "modem", "lte_usb_plug": "metal", "lte_usb_socket": "cable",
        "lte_sma": "nut", "lte_sma_adapter": "nut", "lte_antenna": "lte", "lte_coax": "lte",
        "usb_link_plug": "cable", "usb_link_micro": "cable", "lte_hat_pcb": "hat", "lte_hat_below": "dark",
        "lte_hat_regulator": "dark", "usb_link_cable": "cable",
        "lte_hat_audio": "dark", "lte_hat_pins": "nut", "lte_hat_jumper": "nut", "cpu": "dark", "ribbon": "ribbon"}
GPS = ("gps_board", "gps_parts", "gps_antenna", "gps_cable")


CAMNAME = {"mvp": "cooler + Camera Module 3", "hat": "AI HAT+ + Camera Module 3",
           "m12": "AI HAT+ room + Arducam IMX477 M12", "hq": "AI HAT+ room + HQ Camera, C-mount lens",
           "pi4_lte": "fan + Camera Module 3, above the 4G dongle",
           "pi4_hatb": "fan + Camera Module 3, above the 4G HAT (B)",
           "pi4_4ghat": "4G HAT (SIM7600NA-H) + Camera Module 3, no fan",
           "pi4": "heatsink/fan + Camera Module 3", "pi4_m12": "heatsink/fan + Arducam IMX477 M12",
           "pi4_hq": "heatsink/fan + HQ Camera, C-mount lens"}


def actor(path, color, offset=(0, 0, 0), edges=True):
    r = vtk.vtkSTLReader(); r.SetFileName(path); r.Update()
    t = vtk.vtkTransform(); t.Translate(*offset)
    a = vtk.vtkActor()
    m = vtk.vtkPolyDataMapper(); m.SetInputConnection(r.GetOutputPort())
    a.SetMapper(m); a.SetUserTransform(t)
    pr = a.GetProperty(); pr.SetColor(*color); pr.SetInterpolationToFlat()
    pr.SetAmbient(0.25); pr.SetDiffuse(0.75); pr.SetSpecular(0.08)
    out = [a]
    if edges:
        fe = vtk.vtkFeatureEdges(); fe.SetInputConnection(r.GetOutputPort())
        fe.BoundaryEdgesOff(); fe.ManifoldEdgesOff(); fe.NonManifoldEdgesOff(); fe.FeatureEdgesOn()
        fe.SetFeatureAngle(35)
        em = vtk.vtkPolyDataMapper(); em.SetInputConnection(fe.GetOutputPort()); em.ScalarVisibilityOff()
        ea = vtk.vtkActor(); ea.SetMapper(em); ea.SetUserTransform(t)
        ea.GetProperty().SetColor(0.25, 0.25, 0.25); ea.GetProperty().SetLineWidth(1.2)
        out.append(ea)
    return out


def translucent(acts, opacity):
    for a in acts:
        a.GetProperty().SetOpacity(opacity)
    return acts


def shot(actors, elev, azim, title, path, size=(1100, 900)):
    ren = vtk.vtkRenderer(); ren.SetBackground(1, 1, 1)
    for a in actors:
        ren.AddActor(a)
    win = vtk.vtkRenderWindow(); win.SetOffScreenRendering(1); win.AddRenderer(ren)
    win.SetSize(*size); win.SetMultiSamples(8)
    cam = ren.GetActiveCamera()
    ren.ResetCamera()
    fp = cam.GetFocalPoint()
    d = 400
    e, a = math.radians(elev), math.radians(azim)
    cam.SetPosition(fp[0] + d * math.cos(e) * math.sin(a), fp[1] + d * math.cos(e) * math.cos(a), fp[2] + d * math.sin(e))
    cam.SetViewUp(0, 0, 1)
    ren.ResetCamera(); cam.Zoom(1.25)
    txt = vtk.vtkTextActor(); txt.SetInput(title)
    tp = txt.GetTextProperty(); tp.SetFontSize(26); tp.SetColor(0.1, 0.1, 0.1)
    txt.SetDisplayPosition(20, size[1] - 45); ren.AddViewProp(txt)
    win.Render()
    w2i = vtk.vtkWindowToImageFilter(); w2i.SetInput(win); w2i.Update()
    wr = vtk.vtkPNGWriter(); wr.SetFileName(path); wr.SetInputConnection(w2i.GetOutputPort()); wr.Write()
    print("wrote", path)


def main(bd, out):
    os.makedirs(out, exist_ok=True)
    v = os.path.basename(os.path.normpath(bd))
    f = lambda n: os.path.join(bd, n + ".stl")
    ghosts = [n[:-4] for n in sorted(os.listdir(bd)) if n.startswith("ghost_")]

    def gh(offset_nut=(0, 0, 0), skip=()):
        acts = []
        for n in ghosts:
            k = n[6:]
            if k in skip:
                continue
            acts += actor(f(n), COL[GCOL.get(k, "metal")], offset_nut if k == "nut_1_4_20" else (0, 0, 0), edges=False)
        return acts

    has_pod = os.path.exists(f("gps_pod"))
    has_gps = os.path.exists(f("ghost_gps_antenna"))
    BR = (0.32, 0.32, 0.34)

    def brackets(dz=0.0):
        return sum((actor(f(n), BR, (0, 0, dz)) for n in ("gps_board_bracket", "gps_antenna_bracket")
                    if os.path.exists(f(n))), [])
    pod = actor(f("gps_pod"), SHELL) if has_pod else []
    asm = actor(f("tub"), SHELL) + actor(f("lid"), SHELL) + actor(f("hood"), HOOD) + pod
    shot(asm, 25, 40, f"{v.upper()}: front (road side) with anti-glare hood", os.path.join(out, f"{v}_front.png"))
    shot(asm, 25, -145, f"{v.upper()}: rear (faces the driver) - status LED, USB-C power, " + ("audio-jack relief, " if v.startswith("pi4") else "") + "zip-tie lugs", os.path.join(out, f"{v}_rear.png"))
    shot(asm, 20, 95, f"{v.upper()}: right side - " + ("closed, GPS is in the lid pod" if has_pod else "USB-A for the GPS puck"),
         os.path.join(out, f"{v}_right.png"))
    shot(asm + gh(skip=("nut_1_4_20",) + GPS), -12, -85, f"{v.upper()}: left side, from below - microSD slot with finger notch",
         os.path.join(out, f"{v}_left.png"))
    shot(actor(f("tub"), SHELL) + actor(f("hood"), HOOD) + gh(skip=("nut_1_4_20",) + GPS), 55, -145,
         f"{v.upper()}: inside, lid off - " + ("Pi 4 + " if v.startswith("pi4") else "Pi 5 + ") + CAMNAME.get(v, "camera"), os.path.join(out, f"{v}_inside.png"))
    def gps_gh(dz):
        return sum((actor(f("ghost_" + k), COL[GCOL[k]], (0, 0, dz), edges=False) for k in GPS
                    if os.path.exists(f("ghost_" + k))), [])
    shot(actor(f("tub"), SHELL) + actor(f("lid"), SHELL, (0, 0, 45)) + actor(f("hood"), HOOD, (0, 35, 0))
         + (actor(f("gps_pod"), SHELL, (0, 0, 80)) if has_pod else []) + (gps_gh(45) + brackets(45) if has_gps else [])
         + gh(offset_nut=(0, 0, 25), skip=GPS), 22, 35, f"{v.upper()}: exploded", os.path.join(out, f"{v}_exploded.png"))
    shot(actor(f("lid"), SHELL) + brackets() + gh(skip=[g[6:] for g in ghosts if g != "ghost_nut_1_4_20" and g[6:] not in GPS]), -55, 25,
         "Lid underside - captive 1/4\"-20 nut pocket" + (", GPS pod screw bosses, wire slot" if has_pod else "")
         + (", GPS board + antenna clamped by brackets" if has_gps and not has_pod else ""),
         os.path.join(out, f"{v}_lid_underside.png"))
    if os.path.exists(f("visor_clip")):
        CLIP = (0.22, 0.22, 0.24)
        visor = translucent(actor(f("visor"), (0.55, 0.5, 0.45), edges=False), 0.35)
        shot(asm + actor(f("visor_clip"), CLIP) + visor, 8, 75,
             f"{v.upper()}: visor clip - box hangs under the sun visor (right side; road is to the right)",
             os.path.join(out, f"{v}_visor_side.png"))
        shot(asm + actor(f("visor_clip"), CLIP) + visor, -12, 30,
             f"{v.upper()}: visor clip - from the front, below the visor",
             os.path.join(out, f"{v}_visor_front.png"))
        shot(asm + actor(f("visor_clip"), CLIP, (0, 0, 25)), 30, -130,
             f"{v.upper()}: visor clip lifted - 1/4\"-20 flat-head screw, 2 keys into the lid vents",
             os.path.join(out, f"{v}_visor_clip.png"))
    if has_gps and not has_pod and os.path.exists(f("gps_board_bracket")):
        shot(actor(f("lid"), SHELL) + gps_gh(-12) + brackets(-30), -40, 30,
             f"{v.upper()}: GPS brackets (lowered): 4 x M2.5 x 8 into the lid",
             os.path.join(out, f"{v}_gps_brackets.png"))
    if has_gps and not has_pod and os.path.exists(f("gps_board_shield")):
        CU = (0.80, 0.45, 0.25)   # copper, as they look once taped
        def shields(dz=0.0):
            return sum((actor(f(n), CU, (0, 0, dz)) for n in ("gps_board_shield", "gps_antenna_shield")), [])
        below = gh(skip=[g[6:] for g in ghosts if g[6:] in GPS or g[6:] == "nut_1_4_20"])
        shot(actor(f("lid"), SHELL) + gps_gh(0) + shields(), -50, 25,
             f"{v.upper()}: GPS shield cups fitted (instead of the brackets), lid upside down",
             os.path.join(out, f"{v}_gps_shield.png"))
        shot(actor(f("lid"), SHELL) + gps_gh(-14) + shields(-34), -38, 30,
             f"{v.upper()}: GPS shield cups lowered: same 4 x M2.5 screws into the lid",
             os.path.join(out, f"{v}_gps_shield_exploded.png"))
        shot(translucent(actor(f("tub"), SHELL, edges=False), 0.25) + below + shields() + gps_gh(0)
             + translucent(actor(f("lid"), SHELL, edges=False), 0.25), 12, 30,
             f"{v.upper()}: shield cups between the GPS and the Pi/camera (lid + tub see-through)",
             os.path.join(out, f"{v}_gps_shield_xray.png"))
        shot(shields(), 50, 210, f"{v.upper()}: shield cups from above - open to the sky window, wire slot, ground lug",
             os.path.join(out, f"{v}_gps_shield_cups.png"))
    if os.path.exists(f("ghost_lte_antenna")):   # 4G modem bay
        TRAY = (0.62, 0.72, 0.80)
        tray = lambda dz=0: actor(f("pi_tray"), TRAY, (0, 0, dz)) if os.path.exists(f("pi_tray")) else []
        top = os.path.exists(f("ghost_lte_hat_cap"))      # full-size HAT on top of the Pi
        modem = "dongle" if os.path.exists(f("pi_tray")) else "4G HAT"
        LTE = [g[6:] for g in ghosts if g.startswith(("ghost_lte_", "ghost_usb_link"))]
        rest = [g[6:] for g in ghosts if g[6:] not in LTE]
        lower = gh(skip=rest)
        shell = lambda o: translucent(actor(f("tub"), SHELL, edges=False), o)
        big = (1600, 1100)
        off = lambda names, dz: sum((actor(f("ghost_" + k), COL[GCOL.get(k, "metal")], (0, 0, dz), edges=False) for k in names), [])
        shot(shell(0.22) + translucent(actor(f("lid"), SHELL, edges=False), 0.22) + actor(f("hood"), HOOD)
             + tray() + gh(skip=GPS) + gps_gh(0) + brackets(), 18, 32,
             f"See-through, from the road side: orange = 4G antenna, {modem} {'on' if top else 'under'} the Pi, gold = GPS antenna",
             os.path.join(out, f"{v}_xray.png"), big)
        shot(shell(0.22) + translucent(actor(f("lid"), SHELL, edges=False), 0.22)
             + tray() + gh(skip=GPS) + gps_gh(0) + brackets(), 16, 125,
             f"See-through, from the right rear: USB link (blue) from the Pi {'up' if top else 'down'} to the {modem}",
             os.path.join(out, f"{v}_xray_rear.png"), big)
        if top:
            LID = ("lid_screws", "nut_1_4_20", "lte_antenna", "lte_coax")
            shot(actor(f("tub"), SHELL) + actor(f("hood"), HOOD) + gh(skip=GPS + LID), 62, -155,
                 "Lid off, from the driver's side: 4G HAT on the Pi, camera ribbon looped over it", os.path.join(out, f"{v}_lid_off.png"), big)
            shot(actor(f("lid"), SHELL) + gps_gh(0) + brackets() + gh(skip=[g[6:] for g in ghosts if g[6:] not in ("lte_antenna", "nut_1_4_20")]),
                 -58, 200, "Underside of the lid: 4G antenna (orange) at the rear, GPS at the front, tongues that hook the rear wall",
                 os.path.join(out, f"{v}_lid_inside.png"), big)
            hat = [k for k in LTE if k.startswith("lte_hat")]
            pi = [k for k in rest if k not in GPS + LID + ("ribbon", "status_led") and not k.startswith("cam_")]
            shot(actor(f("tub"), SHELL) + actor(f("hood"), HOOD, (0, 30, 0)) + off([k for k in rest if k.startswith("cam_")], 0)
                 + off(pi, 50) + off(hat, 85) + off(["lte_antenna"], 135) + off(GPS, 125) + brackets(112) + actor(f("lid"), SHELL, (0, 0, 155)),
                 14, 32, "Order from the bottom: box, Pi, 4G HAT, GPS clamps, lid with the 4G antenna under it", os.path.join(out, f"{v}_stack.png"), (1300, 1500))
            return
        shot(actor(f("tub"), SHELL) + lower, 58, -150,
             f"Lower deck: {modem} on the floor, 4G antenna flat on the front wall", os.path.join(out, f"{v}_lower_deck.png"), big)
        up = [k for k in rest if k not in GPS and not k.startswith("cam_") and k not in ("nut_1_4_20", "status_led")]
        cam = [k for k in rest if k.startswith("cam_")]
        shot(actor(f("tub"), SHELL) + actor(f("hood"), HOOD, (0, 30, 0)) + off(["lte_antenna"], 0)
             + off([k for k in LTE if k.startswith("lte_") and k not in ("lte_antenna", "lte_coax")], 62)
             + tray(85) + off(up, 105) + off(cam, 0)
             + off(GPS, 150) + brackets(135) + actor(f("lid"), SHELL, (0, 0, 165)), 14, 32,
             f"Order from the bottom: box, {modem}, Pi, GPS clamps, lid", os.path.join(out, f"{v}_stack.png"), (1300, 1500))
    if has_gps and not has_pod:
        shot(actor(f("lid"), SHELL), 70, 20, f"{v.upper()}: lid top - sky window over the GPS antenna",
             os.path.join(out, f"{v}_lid_top.png"))
    if has_pod:
        shot(actor(f("lid"), SHELL) + actor(f("gps_pod"), SHELL, (0, 0, 30)) + gps_gh(0), 50, 20,
             f"{v.upper()}: GPS pod lifted - GY-GPS6MV2 board (blue) + patch antenna (gold) on the lid",
             os.path.join(out, f"{v}_gps_pod.png"))


def montages(rd):
    """2 x 2 overview sheets from the per-variant renders (needs Pillow)."""
    from PIL import Image
    sheets = {"overview": ["mvp_front", "mvp_rear", "mvp_inside", "mvp_exploded"],
              "pi4_overview": ["pi4_front", "pi4_rear", "pi4_inside", "pi4_exploded"],
              "camera_upgrades": ["m12_front", "m12_inside", "hq_front", "hq_inside"],
              "gps_inside": ["mvp_front", "mvp_lid_underside", "mvp_gps_brackets", "mvp_exploded"],
              "visor_mount": ["pi4_visor_side", "pi4_visor_front", "pi4_visor_clip", "pi4_front"],
              "gps_shield": ["pi4_gps_shield", "pi4_gps_shield_exploded", "pi4_gps_shield_xray", "pi4_gps_shield_cups"]}
    for name, tiles in sheets.items():
        out = Image.new("RGB", (1100, 900), "white")
        for i, t in enumerate(tiles):
            im = Image.open(os.path.join(rd, t + ".png")).convert("RGB").resize((550, 450), Image.LANCZOS)
            out.paste(im, ((i % 2) * 550, (i // 2) * 450))
        out.save(os.path.join(rd, name + ".png"))
        print("wrote", os.path.join(rd, name + ".png"))


if __name__ == "__main__":
    if sys.argv[1] == "--montages":
        montages(sys.argv[2])
    else:
        main(sys.argv[1], sys.argv[2])
