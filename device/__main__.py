"""Command line.

    python -m device register --backend URL --email you@example.com
    python -m device run --source demo/clip.mp4 --sim-gps demo/route.csv
    python -m device run --source 0 --sim-gps demo/route.csv     # webcam
    python -m device run --source picam --gps gpsd               # Raspberry Pi (add --no-photos for text only)
    python -m device gps-check --gps uart                        # test a GPIO-wired GPS (GY-GPS6MV2)
    python -m device led-test                                    # blink the status light (RGB LED, or led_type single)
    python -m device led-test --colors                           # RGB LED: red, green, blue, white in turn
    python -m device led-test --heartbeat                        # show the once-a-minute "all good" blink
    python -m device power-check                                 # is the car on? (uploading after you park)
    python -m device drives                                      # what the last drives saved, and why not
    python -m device setup-server                                # pair and set the hotspot from a phone (alpr-setup.service)
    python -m device pair                                        # pair from the command line: prints a code for the portal
    python -m device sync | status | purge
    sudo python -m device update [--check | --force | --rollback]   # signed updates from GitHub
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import threading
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
    ts = [HttpTransport(cfg.backend_url, cfg.read_api_key, cfg.http_timeout_s)]
    if relay is not None:
        ts.append(PhoneRelayTransport(relay))
    return ts


def _check_home(cfg) -> bool:
    from .config import stray_home
    why = stray_home(cfg.home)
    if why:
        print(f"STOP: {why}", file=sys.stderr)
    return why is None


def cmd_register(cfg, a):
    if not _check_home(cfg):
        return 1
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


def cmd_setup_server(cfg, a):
    from .setup import serve
    serve(cfg, port=a.port)


def cmd_pair(cfg, a):
    """Pair from the command line: the camera asks for a code, the driver types it in the portal."""
    from . import __version__
    from .setup import Backend, SetupError, hardware_id
    if not _check_home(cfg):
        return 1
    if cfg.read_api_key() and not a.force:
        print("already paired (use --force to pair again, e.g. to another account)")
        return 1
    b = Backend(a.backend or cfg.backend_url, cfg.http_timeout_s)
    try:
        start = b.post("/v1/pairing", {"hardware_id": hardware_id(), "software_version": __version__})
    except SetupError as e:
        print(f"couldn't start pairing: {e.message}")
        return 1
    print(f"\n  Pairing code: {start['code']}\n\n  In the driver portal: Cameras > Pairing from the command line.\n"
          f"  The code works for 15 minutes. Waiting...")
    deadline = time.monotonic() + 15 * 60
    while time.monotonic() < deadline:
        time.sleep(start.get("poll_seconds", 5))
        try:
            r = b.post("/v1/pairing/poll", {"poll_token": start["poll_token"]})
        except SetupError as e:
            if e.status == 0:
                continue
            print(f"pairing failed: {e.message}")
            return 1
        if r["status"] == "paired":
            if a.backend:
                cfg.backend_url = a.backend
            cfg.device_id = r.get("device_id") or cfg.device_id
            cfg.write_api_key(r["api_key"])
            cfg.save()
            print(f"paired as {r.get('device_name')}; key stored at {cfg.key_path} (0600)")
            return 0
        if r["status"] == "expired":
            break
    print("the code expired; run `dalpr pair` again")
    return 1


def cmd_status(cfg, a):
    from .drivelog import latest
    out = {"device_id": cfg.device_id, "backend": cfg.backend_url, "home": cfg.home,
           "registered": cfg.read_api_key() is not None}
    if not cfg.db_path.exists():
        # Don't create an empty queue somewhere else and report it as the device's.
        out["queue"] = f"no queue at {cfg.db_path}: is ALPR_HOME set? The service uses /var/lib/alpr-device"
    else:
        out["queue"] = _store(cfg).stats()
    last = latest(Path(cfg.home) / "drives", 1)
    from .metrics import read_totals
    out["miles_and_hours"] = read_totals(Path(cfg.home) / "metrics.json")
    out["last_run"] = ({k: last[0].get(k) for k in ("started", "updated", "ended", "verdict")} if last else None)
    print(json.dumps(out, indent=2))


def cmd_drives(cfg, a):
    from .drivelog import latest
    runs = latest(Path(cfg.home) / "drives", a.n)
    if not runs:
        print(f"no drive summaries in {Path(cfg.home) / 'drives'} (is ALPR_HOME set? the service uses "
              "/var/lib/alpr-device; summaries start with version 0.2.1)")
        return 1
    if a.json:
        print(json.dumps(runs, indent=2))
        return 0
    for d in runs:
        g = d.get("gps", {})
        print(f"{d['started']} -> {d.get('ended') or d['updated'] + ' (power cut or still running)'}  v{d['version']}")
        print(f"  {d['verdict']}")
        print(f"  frames read {d['frames_read']}, not read {d['frames_not_read'] or 0}; states {d['frames_by_state'] or '-'}")
        print(f"  GPS: fresh {g.get('frames_fresh_fix', 0)}, none {g.get('frames_no_fix', 0)}, stale "
              f"{g.get('frames_stale_fix', 0)}, poor HDOP {g.get('frames_poor_hdop', 0)}; first fix after "
              f"{g.get('first_fix_after_s')} s; max HDOP {g.get('hdop_max')}; max satellites {g.get('sats_used_max')}")
    return 0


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
    print(json.dumps(Syncer(_store(cfg), _transports(cfg, relay), cfg.batch_size,
                            photos_per_sync=cfg.photos_per_sync,
                            training_per_sync=cfg.training_photos_per_sync).sync_once()))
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
    from .led import GREEN, NullLed, describe, open_from_config
    led = open_from_config(cfg)
    what = describe(cfg)
    if isinstance(led, NullLed):
        print(f"no LED: {what}. Is python3-gpiozero installed and the user in the gpio group? "
              "The warning above says why the pins couldn't be opened.")
        return 1
    try:
        if a.colors:
            if not led.rgb:
                print(f"{what}: --colors needs led_type rgb")
                return 1
            print(f"{what}: red, green, blue, then white, 2 s each. Each colour should light on its own;")
            print("a missing one is a loose leg or a wrong pin, and red/blue swapped means the legs are swapped.")
            for name, c in (("red", (1, 0, 0)), ("green", (0, 1, 0)), ("blue", (0, 0, 1)), ("white", (1, 1, 1))):
                print(f"  {name}")
                led._blink(c, 2.0, 0.0, 1)
                time.sleep(2.3)
            return 0
        if a.upload:
            print(f"{what}: fast {'cyan ' if led.rgb else ''}flashing for 5 s, as while uploading")
            led.uploading(True)
            time.sleep(5)
            led.uploading(False)
            return 0
        if a.heartbeat:
            print(f"{what}: {a.times} single short {'green ' if led.rgb else ''}blinks, 3 s apart, as once a minute when all is well")
            for _ in range(a.times):
                led._once(led.HEARTBEAT_ON_S, 0.0, 1, GREEN)
                time.sleep(3.0)
            return 0
        print(f"{what}: {'green ' if led.rgb else ''}double flash {a.times} times, as on a confirmed plate")
        for _ in range(a.times):
            led.confirmed()
            time.sleep(1.0)
    finally:
        led.close()
    return 0


def cmd_training_photos(cfg, a):
    """Turn whole-picture training photos on or off (device/training.py), or say which it is."""
    if a.state is None:
        s = cfg.training_photo_every_s
        print(f"training photos are on: one every {s:.0f} s while driving" if s > 0 else "training photos are off")
        return 0
    if not _check_home(cfg):
        return 1
    if a.state == "on" and a.every < 10:
        print("--every must be at least 10 seconds")
        return 1
    p = cfg.set_saved(training_photo_every_s=float(a.every) if a.state == "on" else 0.0)
    print(f"training photos {a.state}" + (f": one every {a.every:.0f} s while driving" if a.state == "on" else "")
          + f" (saved in {p}).\nRestart the camera to use it: sudo systemctl restart alpr-device")
    return 0


def cmd_power_check(cfg, a):
    from .power import NullSense, open_sense
    sense = open_sense(cfg.power_sense, cfg.power_sense_pin, cfg.power_sense_on_level, cfg.home)
    if isinstance(sense, NullSense):
        print(f"no car-power sense (power_sense={cfg.power_sense!r}). For the LiFePO4wered/Pi+ set "
              "ALPR_POWER_SENSE=lifepo4wered and check `lifepo4wered-cli get VIN` works for this user (i2c group).")
        return 1
    print(f"watching car power ({cfg.power_sense}) for {a.seconds:.0f} s; turn the car on and off. Ctrl-C to stop.")
    last, end = None, time.monotonic() + a.seconds
    try:
        while time.monotonic() < end:
            on = sense.car_on()
            if on != last:
                print(time.strftime("%H:%M:%S"), "car ON" if on else "car OFF (parked after "
                      f"{cfg.park_grace_s:.0f} s)")
                last = on
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        sense.close()
    return 0


def _count_finds(tuner, agent, counted: dict, bundle: str | None) -> dict:
    """Give ``bundle`` the plates found and read since ``counted``. Returns the new ``counted``."""
    now = agent.finds.totals()
    new = {k: n - counted.get(k, 0) for k, n in now.items() if n != counted.get(k, 0)}
    tuner.add(bundle, new.pop("found", 0), new.pop("read", 0), new)
    return now


def cmd_run(cfg, a):
    from .agent import Agent, Background
    from .capture import open_source
    from .gps import GpsClock, GpsdGps, NmeaSerialGps, SimulatedGps
    from .recognizer import FastAlprRecognizer
    from .sync import RelayServer, Syncer

    store = _store(cfg)
    if a.full_frame:
        cfg.roi, cfg.side_views = None, False
        cfg.focus_mode = "fixed"  # bench tests: whole frame, focus at lens_position, no zoom
    if a.fixed_focus:
        cfg.focus_mode = "fixed"
    if a.no_photos:
        cfg.save_photos = False
    if a.no_scene_photos:
        cfg.scene_photos = False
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
    from .led import open_from_config
    led = open_from_config(cfg)
    led.hello()
    # Not paired yet: blink slowly until the setup page (alpr-setup.service) saves a key, then show
    # "paired". Plates are still read and queued meanwhile; they upload once the key is there.
    pairing = {"waiting": cfg.read_api_key() is None, "checked": time.monotonic()}
    if pairing["waiting"]:
        led.waiting_to_pair(True)
    # Miles driven and hours online, per day; sent to the server after the sightings.
    from .metrics import Metrics
    metrics = Metrics(Path(cfg.home) / "metrics.json", cfg.max_fix_age_s, cfg.max_hdop, clock=clock.now)
    recognizer = FastAlprRecognizer(cfg.detector_model, cfg.ocr_model, cfg.detector_conf, cfg.ocr_red_channel,
                                    cfg.ocr_large_model, cfg.ocr_pad)
    # Settings bundles from the server, compared while driving. Not for video files or without uploads.
    tuner = None
    if cfg.server_tuning and not is_file and not a.no_sync:
        from .tuning import Tuner
        tuner = Tuner(cfg, Path(cfg.home) / "tuning.json",
                      prepare=lambda s: not s.get("ocr_large_model") or recognizer.prepare_large())
        threading.Thread(target=tuner.prepare, daemon=True).start()  # bundles kept from last time
    syncer = None if a.no_sync else Syncer(store, _transports(cfg, relay), cfg.batch_size, clock, cfg.photos_per_sync,
                                           led=led, metrics=metrics, tuner=tuner,
                                           training_per_sync=cfg.training_photos_per_sync)
    from .power import ParkWatch, open_sense
    sense = open_sense(cfg.power_sense, cfg.power_sense_pin, cfg.power_sense_on_level, cfg.home)
    park = ParkWatch(sense, cfg.park_grace_s)
    parked = False
    scenes = None  # full photos for police, with every other plate blurred
    if cfg.save_photos and cfg.scene_photos:
        from .scene import PlateFinder, SceneMaker
        scenes = SceneMaker(store, PlateFinder(cfg.detector_model), cfg.scene_jpeg_quality)
    agent = Agent(cfg, recognizer, gps, store, led=led, scenes=scenes,
                  last_fix_path=None if a.sim_gps else Path(cfg.home) / "last_fix.json",
                  utc_clock=lambda: datetime.fromtimestamp(clock.now(), timezone.utc))
    # Heartbeat for the updater: idle or not, and proof a new version came up. No plates, no position.
    from . import __version__
    from .activity import ActivityFile
    from .drivelog import DriveLog
    beat = ActivityFile(Path(cfg.home) / "activity.json", __version__)
    beat.beat(force=True)
    # Per-run summary (counts only) that survives power cuts: `python -m device drives`.
    drive = DriveLog(Path(cfg.home) / "drives", __version__, agent.counters, scenes=scenes)
    drive.write(force=True)
    bg = Background(syncer, store, cfg.sync_interval_s, clock=clock, on_sync=drive.add_sync).start()

    flog = None
    if a.field_log:
        from .fieldlog import FieldLog
        flog = FieldLog(a.field_log)
    from .capture import cut, mean_luma
    from .optics import FocusPlanner, views
    from .sun import light
    from .training import TrainingPhotos
    training = TrainingPhotos(cfg, store, recognizer, clock=clock.now)
    planner, applied = FocusPlanner(cfg), {"o": None}
    light_next, light_now = 0.0, None  # when to look again whether it is day or night, and which it is
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(flag=True))
    start_utc = datetime.now(timezone.utc)
    logging.info("running; source=%s gps=%s relay=%s", a.source, "sim" if a.sim_gps else a.gps,
                 getattr(relay, "port", "ble" if a.ble else None))
    fps_t0 = time.monotonic()
    gps_warned = 0.0
    read_at = None              # when the last frame was read, for time per settings bundle
    counted = {}                # plates found, read and lost on the way, as last given to the tuner
    try:
        for t, picture, look in source.frames():
            if stop["flag"]:
                break
            if park.parked():
                parked = True
                logging.info("parked: stopped reading plates; uploading for up to %.0f s", cfg.park_upload_max_s)
                break
            vclock["t"] = t
            if pairing["waiting"] and time.monotonic() - pairing["checked"] > 5:
                pairing["checked"] = time.monotonic()
                if cfg.read_api_key() is not None:
                    pairing["waiting"] = False
                    logging.info("paired; uploads start with the next sync")
                    led.paired()
            fix = gps.latest()
            if time.monotonic() >= light_next:
                light_next, where = time.monotonic() + 30, agent.position()
                light_now = where and light(datetime.fromtimestamp(clock.now(), timezone.utc), where.lat, where.lon)
            if tuner:
                now = time.monotonic()
                tuner.light = light_now
                was = tuner.current
                if tuner.tick(min(now - read_at, 5.0) if read_at else 0.0):
                    agent.start_over()          # still credited to the bundle it was read with
                    counted = _count_finds(tuner, agent, counted, was)
                    agent.tune()
                    source.tune(cfg)
                elif tuner.current != was:      # settled: cars in view count from here
                    agent.start_over()
                    counted = agent.finds.totals()
                read_at, agent.bundle = now, tuner.current
            # Focus and zoom follow speed; sweep near/mid/far while stopped (device/optics.py).
            optics = planner.update(fix.speed_mps if fix else None, t)
            if optics is not applied["o"]:
                if optics.lens_position is not None:
                    source.set_lens(optics.lens_position)
                applied["o"] = optics
                logging.debug("optics: %s %.1f m, zoom %.2f", optics.mode, optics.distance_m, optics.zoom)
            beat.beat(fix.speed_mps if fix else None)
            drive.gps_tick(fix, cfg.max_fix_age_s, cfg.max_hdop, getattr(gps, "sats_used", None))
            why = agent.gate()
            if why and agent.flush():  # reading pauses here: save cars still being voted on
                beat.plate()
            # Odometer and online/moving/reading time (counts in blocked states too); totals only.
            metrics.tick(fix, reading=not why, confirmed=agent.counters.confirmed, saved=agent.counters.queued)
            metrics.write()
            if why:
                read_at = None
                # No usable GPS fix, or inside (or near) a blocked state: don't run recognition at all.
                agent.counters.skip(why)
                led.unhealthy()  # no heartbeat while plates aren't being read (blocked state stays dark)
                if why != "frames_in_blocked_state":
                    led.no_gps()
                    if time.monotonic() - gps_warned > 60:
                        gps_warned = time.monotonic()
                        logging.warning("not reading plates: %s (run `python -m device gps-check`)", why)
                else:
                    drive.state_tick(agent.state_now())
                drive.write()
                if not is_file:
                    time.sleep(1)
                continue
            drive.state_tick(agent.state_now())
            # A whole picture now and then, if turned on.
            g = getattr(source, "gain", None)
            training.tick(picture, look, fix, agent.state_now(), light=light_now,
                          gain=g.gain if g else None, shutter_us=g.shutter_us if g else None,
                          focus_m=optics.distance_m if optics.lens_position is not None else None)
            if agent.gps_locked():
                led.healthy()  # camera, GPS and geofence all OK: one short blink a minute
            else:
                # Reading, but plates are saved at the last known coordinate, flagged "no GPS lock".
                led.no_gps()
                if time.monotonic() - gps_warned > 60:
                    gps_warned = time.monotonic()
                    logging.warning("no GPS lock: plates are saved at the last known coordinate, flagged")
            utc = start_utc + timedelta(seconds=t) if is_file else None
            confirmed_before = agent.counters.confirmed
            # Each frame reads one part of the ROI: the middle, or one side. Photos use the whole picture.
            parts = views(cfg, look, optics.zoom)
            view_name, view = parts[agent.counters.frames % len(parts)]
            agent.process(picture, t, utc, view=view, area=look)
            if tuner:
                counted = _count_finds(tuner, agent, counted, tuner.current)
                tuner.write(time.monotonic())
            if agent.counters.confirmed > confirmed_before:
                beat.plate()
                drive.write(force=True)
            else:
                drive.write()
            if flog:
                lf, g = agent.last_frame, getattr(source, "gain", None)
                flog.write(fix=gps.latest(), infer_ms=lf["infer_ms"], detections=lf["detections"],
                           reads=lf["reads"], confirmed=lf["confirmed"], gain=g.gain if g else None,
                           luma=mean_luma(cut(picture, view)), utc=utc, view=view_name,
                           focus_m=optics.distance_m if optics.lens_position is not None else None, zoom=optics.zoom)
            if agent.counters.frames % 300 == 0:
                logging.info("%.1f frames/s processed", 300 / max(time.monotonic() - fps_t0, 1e-9))
                fps_t0 = time.monotonic()
    except KeyboardInterrupt:
        pass
    finally:
        source.close()
        agent.flush()  # cars still being voted on when the run ended
        if flog:
            flog.close()
        if scenes:
            # Finish the pictures still in memory. Longer once parked: nothing else needs the processor.
            scenes.finish(60 if parked or is_file else 10)
            scenes.close()
        training.wait()
        bg.stop()
        if tuner:
            agent.finds.reset()  # judge the plates still in view too
            _count_finds(tuner, agent, counted, tuner.current)
            tuner.write(force=True)
        metrics.tick(None, confirmed=agent.counters.confirmed, saved=agent.counters.queued)  # the last frame's plates
        metrics.write(force=True)
        park_result = None
        if parked:
            from .power import drain
            park_result = drain(syncer, store, sense, cfg.park_upload_max_s, on_sync=drive.add_sync)
            logging.info("parked upload finished: %s, queue %s", park_result, store.stats())
        elif syncer:
            syncer.sync_once()
        sense.close()
        led.close()
        metrics.write(force=True)
        drive.close(store.stats())
        c = agent.counters
        print(json.dumps({"frames": c.frames, "confirmed": c.confirmed, "queued": c.queued,
                          "duplicate": c.duplicate, "skipped": c.skipped, "reads_cut_off": c.cut_off,
                          "faces_blurred": c.faces_blurred, "photos_no_face_check": c.photos_no_face_check,
                          "training_photos": training.saved, "queue": store.stats()}, indent=2))
    if park_result == "car_on":
        return 0  # car back on before the upload finished: systemd restarts the service and reading resumes
    if parked and cfg.park_poweroff and not a.no_poweroff:
        from .power import poweroff
        logging.info("powering off")
        poweroff()


def cmd_gps_noise(cfg, a):
    """Is the camera jamming the GPS? Satellite signal with the camera off, on, then off again."""
    from .capture import PiCameraSource
    from .gps import GpsdGps
    gps = GpsdGps()
    cam = None
    rows = []

    def phase(name, seconds):
        r0, t0, snrs, used = gps.reports, time.monotonic(), [], []
        while time.monotonic() - t0 < seconds:
            time.sleep(a.every)
            fix = gps.latest()
            line = {"phase": name, "t": round(time.monotonic() - t0), "sats_in_view": gps.sats_in_view,
                    "sats_used": gps.sats_used, "snr_top4": gps.snr_top4,
                    "fix_age_s": round(fix.age(), 1) if fix else None}
            print(json.dumps(line))
            if gps.snr_top4 is not None:
                snrs.append(gps.snr_top4)
            used.append(gps.sats_used or 0)
        rows.append(dict(phase=name, snr=round(sum(snrs) / len(snrs), 1) if snrs else None,
                         used=max(used) if used else 0, reports=gps.reports - r0))

    try:
        phase("camera off", a.seconds)
        try:
            cam = PiCameraSource(cfg)  # streams on start; frames are captured but nothing else runs
        except Exception as e:
            print(f"cannot open the camera: {e} (stop the service first: sudo systemctl stop alpr-device)")
            return 1
        stream = {"on": True}

        def pump():
            while stream["on"]:
                cam.cam.capture_array("main")
        import threading
        th = threading.Thread(target=pump, daemon=True)
        th.start()
        phase("camera on", a.seconds)
        stream["on"] = False
        th.join(timeout=3)
        cam.close()
        cam = None
        phase("camera off again", a.seconds)
    except KeyboardInterrupt:
        pass
    finally:
        if cam is not None:
            cam.close()
        gps.close()
    print()
    for r in rows:
        print(f"{r['phase']:>17}: signal (4 strongest) {r['snr']} dB-Hz, most satellites used {r['used']}, "
              f"gpsd reports {r['reports']}")
    print(gps_noise_verdict(rows))
    return 0


def gps_noise_verdict(rows) -> str:
    by = {r["phase"]: r for r in rows}
    off, on = by.get("camera off"), by.get("camera on")
    if not off or not on:
        return "stopped early: run it again for the full three phases"
    if off["reports"] == 0:
        return "gpsd sent nothing at all: check gpsd and the wiring first (`python -m device gps-check`)"
    if on["reports"] < off["reports"] / 2:
        return ("gpsd went quiet with the camera on: the serial data is being lost, not the satellites. "
                "Move the GPS to the main UART (add dtoverlay=miniuart-bt to /boot/firmware/config.txt, reboot).")
    if off["snr"] is None or on["snr"] is None:
        return "no satellites reported: take it outside with a clear view of the sky and run it again"
    drop = off["snr"] - on["snr"]
    if drop >= 6:
        return (f"the camera costs the GPS about {drop:.0f} dB of signal: radio noise from the camera or its "
                "ribbon cable. See 'GPS and camera noise' in docs/HARDWARE.md.")
    return (f"the camera alone costs the GPS only {max(drop, 0):.0f} dB. If the GPS still fails while the service "
            "runs, the noise comes from the Pi working hard (plate reading), not the camera: see 'GPS and camera "
            "noise' in docs/HARDWARE.md.")


def cmd_focus_check(cfg, a):
    from .capture import PiCameraSource
    from .focus import check, save_offset
    try:
        source = PiCameraSource(cfg)
    except Exception as e:
        print(f"cannot open the camera: {e} (stop the service first: sudo systemctl stop alpr-device)")
        return 1
    try:
        if not source.has_focus:
            print("this camera's focus is set by hand on the lens")
            return 1
        r = check(source, a.distance, show=print)
    finally:
        source.close()
    print(r.text)
    if a.save and r.offset is not None:
        path = Path(a.config) if a.config else Path(cfg.home) / "config.json"
        save_offset(path, r.offset)
        print(f"saved lens_offset {r.offset} in {path}")
    return 0 if r.offset is not None else 1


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
    run.add_argument("--fixed-focus", action="store_true",
                     help="keep focus at lens_position and don't zoom (default: follow speed)")
    run.add_argument("--no-scene-photos", action="store_true",
                     help="don't keep the full photo of each plate's surroundings, only the vehicle")
    run.add_argument("--no-photos", action="store_true", help="don't keep plate photos (text sightings only)")
    run.add_argument("--field-log", help="CSV of per-frame read stats for field tests (no plate text)")
    run.add_argument("--no-poweroff", action="store_true", help="after a parked upload, exit instead of powering off")
    tp = sub.add_parser("training-photos", help="turn whole-picture training photos on or off (off by default)")
    tp.add_argument("state", nargs="?", choices=["on", "off"], help="leave out to see the current setting")
    tp.add_argument("--every", type=float, default=60.0, help="seconds between photos (default 60)")
    pc = sub.add_parser("power-check", help="show when the device sees the car switch on and off (uploading after you park)")
    pc.add_argument("--seconds", type=float, default=120)
    gc = sub.add_parser("gps-check", help="test the GPS: wiring, satellites, fix, satellite time")
    gc.add_argument("--gps", default="gpsd", help=gps_help)
    gc.add_argument("--gps-baud", type=int, default=9600)
    gc.add_argument("--seconds", type=float, default=900, help="give up after this long (cold start: up to 15 min)")
    gc.add_argument("--every", type=float, default=5, help="seconds between status lines")
    gc.add_argument("--keep-going", action="store_true", help="keep printing after the first fix")
    gc.add_argument("--show-position", action="store_true", help="also print lat/lon")
    gn = sub.add_parser("gps-noise", help="is the camera jamming the GPS? signal with the camera off, on, off "
                        "(stop the service first)")
    gn.add_argument("--seconds", type=float, default=60, help="length of each phase")
    gn.add_argument("--every", type=float, default=5, help="seconds between status lines")
    fo = sub.add_parser("focus-check", help="does the lens focus where it is told to? Keeps no pictures")
    fo.add_argument("--distance", type=float, default=10.0, help="metres to what the camera is pointed at")
    fo.add_argument("--save", action="store_true", help="correct for this camera's lens from now on")
    lt = sub.add_parser("led-test", help="blink the status light to check its wiring")
    lt.add_argument("--colors", action="store_true", help="RGB LED: light red, green, blue and white in turn")
    lt.add_argument("--times", type=int, default=5)
    lt.add_argument("--upload", action="store_true", help="show the uploading pattern instead")
    lt.add_argument("--heartbeat", action="store_true", help="show the once-a-minute 'all good' blink instead")
    fr = sub.add_parser("fieldreport", help="summarise a --field-log CSV")
    fr.add_argument("log")
    sy = sub.add_parser("sync")
    sy.add_argument("--wait-phone", type=float, default=10, help="seconds to wait for the phone relay")
    dr = sub.add_parser("drives", help="what the last runs read, saved and dropped, and why")
    dr.add_argument("-n", type=int, default=5, help="how many runs to show")
    dr.add_argument("--json", action="store_true")
    ss = sub.add_parser("setup-server", help="the phone setup page on home Wi-Fi (run by alpr-setup.service)")
    ss.add_argument("--port", type=int, default=80)
    pa = sub.add_parser("pair", help="pair from the command line: prints a code to type in the driver portal")
    pa.add_argument("--backend", help="server URL, if not the configured one")
    pa.add_argument("--force", action="store_true", help="pair again even if this camera has a key")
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
            "purge": cmd_purge, "fieldreport": cmd_fieldreport, "gps-check": cmd_gps_check, "gps-noise": cmd_gps_noise,
            "led-test": cmd_led_test, "focus-check": cmd_focus_check, "setup-server": cmd_setup_server, "pair": cmd_pair, "power-check": cmd_power_check, "training-photos": cmd_training_photos, "drives": cmd_drives, "update": lambda c, _a: __import__("device.updater", fromlist=["main"]).main([])}[a.cmd](cfg, a)


if __name__ == "__main__":
    sys.exit(main())
