"""Command line.

    python -m device register --backend URL --email you@example.com
    python -m device run --source demo/clip.mp4 --sim-gps demo/route.csv
    python -m device run --source 0 --sim-gps demo/route.csv     # webcam
    python -m device run --source picam --gps gpsd               # Raspberry Pi
    python -m device gps-check --gps uart                        # test a GPIO-wired GPS (GY-GPS6MV2)
    python -m device led-test                                    # blink the status LED (GPIO17, pin 11)
    python -m device sync | status | purge
    sudo python -m device update [--check | --force | --rollback]   # signed updates from GitHub
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config


def _store(cfg):
    from .store import Store
    return Store(cfg.db_path, retention_days=cfg.retention_days, server_max_age_days=cfg.server_max_age_days,
                 dedupe_window_s=cfg.dedupe_window_s, dedupe_radius_m=cfg.dedupe_radius_m)


def _transports(cfg, relay=None):
    from .sync import HttpTransport, PhoneRelayTransport
    ts = [HttpTransport(cfg.backend_url, cfg.read_api_key(), cfg.http_timeout_s)]
    if relay is not None:
        ts.append(PhoneRelayTransport(relay))
    return ts


def cmd_register(cfg, a):
    cfg.backend_url = a.backend or cfg.backend_url
    cfg.device_id = cfg.device_id or f"dash-{uuid.uuid4().hex[:12]}"
    if a.api_key:
        key = a.api_key  # link this device to an existing contributor account
    else:
        req = urllib.request.Request(cfg.backend_url.rstrip("/") + "/v1/contributors", method="POST",
                                     data=json.dumps({"email": a.email, "device_id": cfg.device_id}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            key = json.loads(r.read())["api_key"]
    cfg.write_api_key(key)
    print(f"registered {cfg.device_id}; config at {cfg.save()}; key stored at {cfg.key_path} (0600)")


def cmd_status(cfg, a):
    print(json.dumps({"device_id": cfg.device_id, "backend": cfg.backend_url,
                      "registered": cfg.read_api_key() is not None, "queue": _store(cfg).stats()}, indent=2))


def cmd_purge(cfg, a):
    print(f"purged {_store(cfg).purge()} sightings")


def cmd_fieldreport(cfg, a):
    from .fieldlog import report
    print(json.dumps(report(a.log), indent=2))


def cmd_sync(cfg, a):
    from .sync import RelayServer, Syncer
    relay = None
    if cfg.ble_relay_port:
        relay = RelayServer(port=cfg.ble_relay_port, device_id=cfg.device_id)
        deadline = time.monotonic() + a.wait_phone
        while not relay.connected and time.monotonic() < deadline:
            time.sleep(0.2)
    print(json.dumps(Syncer(_store(cfg), _transports(cfg, relay), cfg.batch_size).sync_once()))
    if relay:
        relay.close()


def cmd_gps_check(cfg, a):
    """Watch the receiver for a while and say what's wrong, if anything."""
    from .gps import GpsdGps, NmeaSerialGps, diagnose, resolve_port
    gpsd = a.gps == "gpsd"
    try:
        src = GpsdGps() if gpsd else NmeaSerialGps(a.gps, a.gps_baud)
    except Exception as e:  # missing port, permission, busy
        print(f"{resolve_port(a.gps)}: {e}")
        print(diagnose(opened=False, gpsd=gpsd))
        return 1
    name = "gpsd" if gpsd else src.port
    t0 = time.monotonic()
    state = {}
    try:
        while True:
            time.sleep(a.every)
            fix = src.latest()
            p = None if gpsd else src.parser
            state = dict(opened=True, gpsd=gpsd, fix=fix, waited_s=time.monotonic() - t0,
                         sats_in_view=(src if gpsd else p).sats_in_view, sats_used=(src if gpsd else p).sats_used)
            if gpsd:
                state["devices"] = src.devices
            else:
                state.update(bytes_seen=src.bytes, lines=p.lines, valid=p.valid)
            line = {"t": round(state["waited_s"]), "source": name,
                    "sats_in_view": state["sats_in_view"], "sats_used": state["sats_used"],
                    "fix": fix is not None, "hdop": fix.hdop if fix else None,
                    "fix_age_s": round(fix.age(), 1) if fix else None,
                    "utc": fix.utc.isoformat() if fix and fix.utc else None}
            if not gpsd:
                line.update(bytes=src.bytes, nmea_ok=p.valid)
            if a.show_position and fix:
                line.update(lat=round(fix.lat, 5), lon=round(fix.lon, 5))
            print(json.dumps(line))
            if fix is not None and fix.utc is not None and not a.keep_going:
                break
            if state["waited_s"] >= a.seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        src.close()
    print(diagnose(**state) if state else "stopped before the first reading")
    return 0 if state.get("fix") is not None else 1


def cmd_led_test(cfg, a):
    from .led import NullLed, open_led
    led = open_led(cfg.led_pin, cfg.home)
    if isinstance(led, NullLed):
        print(f"no LED: led_pin={cfg.led_pin}. Is python3-gpiozero installed and the user in the gpio group?")
        return 1
    print(f"blinking GPIO{cfg.led_pin} (physical pin 11 for GPIO17) {a.times} times, as on a confirmed plate")
    try:
        for _ in range(a.times):
            led.confirmed()
            time.sleep(1.0)
    finally:
        led.close()
    return 0


def cmd_run(cfg, a):
    from .agent import Agent, Background
    from .capture import open_source
    from .gps import GpsClock, GpsdGps, NmeaSerialGps, SimulatedGps
    from .recognizer import FastAlprRecognizer
    from .sync import RelayServer, Syncer

    store = _store(cfg)
    if a.full_frame:
        cfg.roi = None
    source = open_source(a.source, cfg)
    is_file = not (a.source == "picam" or a.source.isdigit())
    # Video files run on their own timeline; drive the simulated GPS from it.
    vclock = {"t": 0.0}
    if a.sim_gps:
        gps = SimulatedGps.from_csv(a.sim_gps, a.sim_speed, clock=(lambda: vclock["t"]) if is_file else time.monotonic)
    elif a.gps == "gpsd":
        gps = GpsdGps()
    else:
        gps = NmeaSerialGps(a.gps, a.gps_baud)
    clock = GpsClock(gps)
    relay = RelayServer(port=cfg.ble_relay_port, device_id=cfg.device_id) if cfg.ble_relay_port else None
    if a.ble:
        from .ble_peripheral import BlePeripheral
        relay = BlePeripheral()
    syncer = None if a.no_sync else Syncer(store, _transports(cfg, relay), cfg.batch_size, clock)
    bg = Background(syncer, store, cfg.sync_interval_s, clock=clock).start()
    from .led import open_led
    led = open_led(cfg.led_pin, cfg.home)
    led.hello()
    agent = Agent(cfg, FastAlprRecognizer(cfg.detector_model, cfg.ocr_model, cfg.detector_conf), gps, store, led=led)
    # Heartbeat for the updater: idle or not, and proof a new version came up. No plates, no position.
    from . import __version__
    from .activity import ActivityFile
    beat = ActivityFile(Path(cfg.home) / "activity.json", __version__)
    beat.beat(force=True)

    flog = None
    if a.field_log:
        from .fieldlog import FieldLog
        flog = FieldLog(a.field_log)
    from .capture import mean_luma
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    start_utc = datetime.now(timezone.utc)
    logging.info("running; source=%s gps=%s relay=%s", a.source, "sim" if a.sim_gps else a.gps,
                 getattr(relay, "port", "ble" if a.ble else None))
    fps_t0 = time.monotonic()
    try:
        for t, frame in source.frames():
            if stop["flag"]:
                break
            vclock["t"] = t
            fix = gps.latest()
            beat.beat(fix.speed_mps if fix else None)
            if not agent.fence_ok():
                # Inside (or near) a blocked state: don't run recognition at all.
                agent.counters.skip("frames_in_blocked_state")
                if not is_file:
                    time.sleep(1)
                continue
            utc = start_utc + timedelta(seconds=t) if is_file else None
            confirmed_before = agent.counters.confirmed
            agent.process(frame, t, utc)
            if agent.counters.confirmed > confirmed_before:
                beat.plate()
            if flog:
                lf, g = agent.last_frame, getattr(source, "gain", None)
                flog.write(fix=gps.latest(), infer_ms=lf["infer_ms"], detections=lf["detections"],
                           reads=lf["reads"], confirmed=lf["confirmed"], gain=g.gain if g else None,
                           luma=mean_luma(frame), utc=utc)
            if agent.counters.frames % 300 == 0:
                logging.info("%.1f frames/s processed", 300 / max(time.monotonic() - fps_t0, 1e-9))
                fps_t0 = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        source.close()
        led.close()
        if flog:
            flog.close()
        if syncer:
            syncer.sync_once()
        bg.stop()
        c = agent.counters
        print(json.dumps({"frames": c.frames, "confirmed": c.confirmed, "queued": c.queued,
                          "duplicate": c.duplicate, "skipped": c.skipped, "queue": store.stats()}, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m device")
    ap.add_argument("--config")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    r.add_argument("--backend")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--email")
    g.add_argument("--api-key", help="use an existing contributor key instead of signing up")
    run = sub.add_parser("run")
    run.add_argument("--source", default="picam", help="picam | webcam index | video file")
    gps_help = ("gpsd (default), uart (GPIO-wired module such as the GY-GPS6MV2: /dev/ttyAMA0 on a Pi 5, "
                "/dev/serial0 on a Pi 4), usb (/dev/ttyACM0) or any serial port")
    run.add_argument("--gps", default="gpsd", help=gps_help)
    run.add_argument("--gps-baud", type=int, default=9600)
    run.add_argument("--sim-gps", help="CSV route lat,lon to simulate GPS")
    run.add_argument("--sim-speed", type=float, default=13.4, help="m/s along the simulated route")
    run.add_argument("--ble", action="store_true", help="offer the BLE phone relay (Pi only)")
    run.add_argument("--no-sync", action="store_true")
    run.add_argument("--full-frame", action="store_true", help="detect on the whole frame instead of the ROI")
    run.add_argument("--field-log", help="CSV of per-frame read stats for field tests (no plate text)")
    gc = sub.add_parser("gps-check", help="test the GPS: wiring, satellites, fix, satellite time")
    gc.add_argument("--gps", default="gpsd", help=gps_help)
    gc.add_argument("--gps-baud", type=int, default=9600)
    gc.add_argument("--seconds", type=float, default=900, help="give up after this long (cold start: up to 15 min)")
    gc.add_argument("--every", type=float, default=5, help="seconds between status lines")
    gc.add_argument("--keep-going", action="store_true", help="keep printing after the first fix")
    gc.add_argument("--show-position", action="store_true", help="also print lat/lon")
    lt = sub.add_parser("led-test", help="blink the status LED to check its wiring")
    lt.add_argument("--times", type=int, default=5)
    fr = sub.add_parser("fieldreport", help="summarise a --field-log CSV")
    fr.add_argument("log")
    sy = sub.add_parser("sync")
    sy.add_argument("--wait-phone", type=float, default=10, help="seconds to wait for the phone relay")
    for name in ("status", "purge"):
        sub.add_parser(name)
    sub.add_parser("update", add_help=False, help="install a signed update from GitHub (root; see docs/UPDATES.md)")
    argv = sys.argv[1:] if argv is None else argv
    if "update" in argv:
        i = argv.index("update")
        if all(x.startswith("-") for x in argv[:i]):
            # The updater runs as root and must not read the device's own writable config.
            from .updater import main as update_main
            return update_main(argv[i + 1:])
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = Config.load(a.config)
    return {"register": cmd_register, "run": cmd_run, "status": cmd_status, "sync": cmd_sync,
            "purge": cmd_purge, "fieldreport": cmd_fieldreport, "gps-check": cmd_gps_check,
            "led-test": cmd_led_test, "update": lambda c, _a: __import__("device.updater", fromlist=["main"]).main([])}[a.cmd](cfg, a)


if __name__ == "__main__":
    sys.exit(main())
