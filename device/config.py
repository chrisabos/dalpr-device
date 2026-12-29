"""Device configuration.

Loaded from a JSON file (``--config``, default ``~/.alpr-device/config.json``) with
``ALPR_*`` environment variables taking precedence. Secrets (the contributor API key)
live in a separate 0600 file, never in the config.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

DEFAULT_HOME = Path(os.environ.get("ALPR_HOME", Path.home() / ".alpr-device"))
# Where an installed Pi keeps its key, queue and settings (alpr-device.service sets ALPR_HOME to it).
SERVICE_HOME = Path("/var/lib/alpr-device")


def stray_home(home: str | os.PathLike) -> str | None:
    """Why saving a key in ``home`` would go unseen by the service, or None if it's fine.

    On an installed Pi the service reads only SERVICE_HOME. Pairing from a shell without
    ALPR_HOME (e.g. plain ``python -m device pair`` instead of ``dalpr pair``) would save the key in
    ~/.alpr-device, the portal would say paired, and the camera would keep blinking "not paired".
    Setting ALPR_HOME on purpose (a laptop, a test) is always allowed."""
    if "ALPR_HOME" in os.environ or not SERVICE_HOME.is_dir():
        return None
    try:
        if Path(home).resolve() == SERVICE_HOME.resolve():
            return None
    except OSError:
        pass
    return (f"this camera is installed as a service, which keeps its key in {SERVICE_HOME}, but this "
            f"command would save it in {home}, where the service never looks.\n"
            f"Run it with the dalpr command instead (e.g. `dalpr pair`), which runs as the alpr user "
            f"with the right folder. To save it in {home} anyway, set ALPR_HOME={home}.")

# States where this product does not collect at all. The device refuses to record
# there; the backend should carry the same list in its jurisdiction rules file.
DEFAULT_BLOCKED_STATES = ["ME", "NH", "AR"]

# Before 0.13.0, pairing saved every setting to config.json, defaults included, so a camera kept the
# defaults of the version it was paired with after an update. In such a file, a value equal to one of
# these former defaults (a tuple where there were several) is taken as "never changed" and today's default is used.
FORMER_DEFAULTS = {
    "roi": [0.2, 0.3, 0.6, 0.45],       # until 0.13.0
    "zoom_anchor": [0.5, 0.4],          # until 0.13.0
    "center_width": 0.6,                # until 0.15.0
    "focus_mode": "speed",              # until 0.15.0
    "lens_position": 0.15,              # until 0.15.0
    "min_frames": 3,                    # until 0.11.0
    "min_confidence": (0.80, 0.50),     # until 0.11.0, until 0.23.0
}
# Nobody writes all of these by hand; a file that has them was written by the old ``save``.
_FULL_DUMP_KEYS = {"ocr_model", "track_timeout_s", "server_max_age_days", "dedupe_radius_m", "ble_relay_port"}


def _drop_former_defaults(data: dict) -> dict:
    if not _FULL_DUMP_KEYS <= data.keys():
        return data  # written by hand, or by today's ``save``: every value in it is on purpose
    stale = [k for k, v in FORMER_DEFAULTS.items() if k in data and data[k] in (v if isinstance(v, tuple) else (v,))]
    if stale:
        logging.getLogger("alpr.config").info("using the current defaults for %s, not the older ones in config.json",
                                              ", ".join(stale))
    return {k: v for k, v in data.items() if k not in stale}


@dataclass
class Config:
    home: str = str(DEFAULT_HOME)
    backend_url: str = "http://localhost:8000"
    device_id: str = ""

    # --- recognition ---
    # Public models by name, or our own trained ones by file: "finder.onnx" (see trainer/README.md).
    detector_model: str = "yolo-v9-t-384-license-plate-end2end"
    ocr_model: str = "cct-xs-v2-global-model"
    ocr_large_model: bool = False       # larger OCR model: more accurate, several times slower per plate; downloaded on first use
    ocr_red_channel: bool = True        # also read each plate through the red channel (mutes Georgia's peach); surer read wins
    ocr_pad: float = 0.0                # read each plate with this much picture around it (fraction of its size)
    detector_conf: float = 0.4
    process_fps: float = 0.0            # cap on frames/s run through the model; 0 = as fast as the CPU allows
    min_frames: int = 1                 # agreeing reads needed to confirm a plate (1 = a single frame; 2-3 = fewer OCR errors)
    min_confidence: float = 0.70        # mean OCR confidence of the agreeing reads
    vote_frames: int = 3                # wait for this many reads of a car and save the winning text; 1 = save the first read
    vote_wait_s: float = 1.0            # ... but never longer than this after its first read, so one-frame plates still count
    track_timeout_s: float = 2.0        # a plate unseen this long is finalised

    # --- camera, tuned for driving (see docs/FIELD_TEST.md) ---
    capture_size: list[int] = field(default_factory=lambda: [4608, 2592])  # full 12 MP sensor (Camera Module 3)
    # The camera sits upside down in the enclosure, so its picture is turned 180 degrees before plates
    # are read. 0 = the camera is mounted upright. Pi camera only; webcams and video files are left as is.
    camera_rotation: int = 180
    # Region of interest as fractions of the upright frame [x, y, w, h]. Plates are detected only here, at full
    # sensor resolution, so a distant plate keeps its pixels instead of being shrunk with the whole frame.
    # Default: the camera's whole width, and all but the top and bottom tenth. It is read in parts, one per
    # frame (see ``views`` in device/optics.py), so a wide area doesn't make distant plates too small to find.
    roi: list[float] = field(default_factory=lambda: [0.0, 0.1, 1.0, 0.8])
    center_width: float = 0.4           # width of the middle view as a fraction of the roi, before zoom
    side_views: bool = True             # every other frame, read the left or the right part of the roi instead
    # Where brightness is measured [x, y, w, h], as fractions of the upright frame: the road, not the sky.
    meter_area: list[float] = field(default_factory=lambda: [0.2, 0.3, 0.6, 0.45])
    shutter_us: int = 1000              # fixed 1/1000 s: sharp plates on parked cars at ~30 mph
    night_shutter_us: int = 4000        # too dark even at max_gain: the shutter slows to this at most; 0 = never
    max_gain: float = 16.0              # gain rises (up to this) before the shutter slows down
    target_luma: float = 110.0          # mean brightness the gain loop aims for (0-255)
    # Focus in dioptres (1 / meters) when focus_mode is "fixed". 0.11 (9 m) keeps everything from 5 to 50 m within
    # about one pixel of sharp on Camera Module 3. None for fixed-focus lenses.
    lens_position: float | None = 0.11
    lens_offset: float = 0.0            # dioptres added for this camera's own lens; `dalpr focus-check --save` measures it

    # --- focus and zoom ---
    # "fixed": focus stays at lens_position and the views never zoom, so every frame is searched the same way.
    # "speed": both follow GPS speed, and sweep when stopped (see device/optics.py).
    focus_mode: str = "fixed"
    focus_lookahead_s: float = 1.0      # moving: aim at the point the car reaches in this many seconds (30 mph -> 13 m)
    focus_near_m: float = 4.0           # closest aim distance (and zoom 1x)
    focus_far_m: float = 15.0           # furthest aim distance (and max_zoom). The stock camera's pixels run out past ~15 m
    max_zoom: float = 1.5               # software zoom of the middle view at focus_far_m; 1.0 = never zoom
    zoom_anchor: list[float] = field(default_factory=lambda: [0.5, 0.5])  # centre of the middle view within the ROI [x, y]: the road ahead
    stopped_speed_mps: float = 1.0      # slower than this (about 2 mph) counts as stopped: sweep
    sweep_distances_m: list[float] = field(default_factory=lambda: [4.0, 8.0, 15.0])  # stopped: rotate through these
    sweep_dwell_s: float = 1.5          # time at each sweep step; enough frames for multi-frame consensus

    # --- tuning (see device/tuning.py) ---
    # Take bundles of settings from the server, switch between them every few minutes and count how each does.
    server_tuning: bool = True

    # --- plate photos (see device/photo.py) ---
    save_photos: bool = True            # keep one small picture of the vehicle per saved plate, for buyer review
    photo_max_width: int = 640          # px; the crop is shrunk to this, never enlarged
    photo_lossless: bool = True         # PNG, 60-400 KB each; False = JPEG, 5-40 KB, which blurs dark plates
    photo_jpeg_quality: int = 70        # only with photo_lossless off
    photo_context: float = 4.0          # crop width as a multiple of the plate's width (about a car's rear)
    photo_headroom: float = 0.1         # also capture this much of the picture's height above the roi, for photos only
    photos_per_sync: int = 50           # photo uploads per sync cycle, after the sightings themselves
    # Full photos for police (see device/scene.py): the whole picture, with faces and every other plate blurred.
    scene_photos: bool = True           # needs save_photos
    scene_max_width: int = 1600         # px; about 200 KB per photo
    scene_jpeg_quality: int = 70

    # --- training photos (see device/training.py): the whole picture, not plate reads. Off by default ---
    training_photo_every_s: float = 0.0     # seconds between photos while driving (60 = one a minute); 0 = off
    training_photo_max_width: int = 4608    # px: all the camera has, as a plate 50 m away is only about 20 px wide
    training_photo_jpeg_quality: int = 85
    training_photo_max_bytes: int = 4_400_000   # a noisy night picture gets a lower quality to fit; the server takes 4.8 MB
    training_photos_max_queued: int = 300   # waiting for upload; the oldest is dropped when full (about 5 h of driving, 1 GB)
    training_photos_per_sync: int = 20      # uploads per sync cycle, after everything else

    # --- GPS ---
    max_fix_age_s: float = 3.0          # older fix => no GPS lock
    max_hdop: float = 5.0               # worse precision => no GPS lock
    # Without a fresh, precise fix, still save plates at the last known coordinate, flagged
    # gps_locked=false with the coordinate's age. The geofence uses that coordinate too. False =
    # don't read plates at all without a lock (the behaviour before 0.10.0).
    upload_without_gps_lock: bool = True

    # --- status light (see device/led.py) ---
    led_type: str = "rgb"               # "rgb": one RGB LED (colours); "single": one plain LED on led_pin; "none"
    led_rgb_pins: list[int] = field(default_factory=lambda: [22, 17, 23])  # BCM red, green, blue = pins 15, 11, 16
    led_common_anode: bool = False      # True for a common-anode RGB LED (common leg to 3.3 V, pin 1)
    led_brightness: float = 1.0         # 0.05-1: dims every colour (PWM), for night driving
    led_pin: int = 17                   # led_type "single": BCM GPIO number (17 = physical pin 11); -1 = no LED at all
    led_heartbeat_s: float = 60.0       # one short "all good" blink this often while plates are being read; 0 = off

    # --- parked uploads (see device/power.py and docs/HARDWARE.md "Uploading after you park") ---
    power_sense: str = "none"           # how the device knows the car is on: "lifepo4wered" (UPS HAT), "gpio", "none"
    power_sense_pin: int = -1           # power_sense "gpio": BCM pin (X728: 6; optocoupler: 27 = physical pin 13)
    power_sense_on_level: str = "low"   # power_sense "gpio": pin level while the car is on
    park_grace_s: float = 20.0          # car off this long counts as parked (cranking, quick stops don't)
    park_upload_max_s: float = 900.0    # keep uploading at most this long after parking; set the timer relay longer
    park_poweroff: bool = True          # then power the Pi off cleanly (needs deploy/50-alpr-poweroff.rules)

    # --- policy ---
    blocked_states: list[str] = field(default_factory=lambda: list(DEFAULT_BLOCKED_STATES))
    border_buffer_m: float = 2000.0     # treat this close to a blocked state as inside it
    retention_days: int = 21            # purge everything older, sent or not
    server_max_age_days: int = 3        # backend rejects older sightings; stop retrying them
    dedupe_window_s: int = 600          # same plate within 10 min ...
    dedupe_radius_m: float = 200.0      # ... and 200 m is a repeat read (matches backend)

    # --- sync ---
    batch_size: int = 200               # backend accepts up to 500
    sync_interval_s: float = 30.0
    http_timeout_s: float = 15.0
    ble_relay_port: int = 0             # >0: also offer batches to a phone relay on this TCP port (dev)

    @property
    def db_path(self) -> Path:
        return Path(self.home) / "queue.sqlite3"

    @property
    def key_path(self) -> Path:
        return Path(self.home) / "api_key"

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "Config":
        data: dict = {}
        p = Path(path) if path else DEFAULT_HOME / "config.json"
        if p.exists():
            data = _drop_former_defaults(json.loads(p.read_text()))
        cfg = cls(**{k: v for k, v in data.items() if k in {f.name for f in fields(cls)}})
        for f in fields(cls):
            env = os.environ.get("ALPR_" + f.name.upper())
            if env is None:
                continue
            if f.name == "blocked_states":
                setattr(cfg, f.name, [s.strip().upper() for s in env.split(",") if s.strip()])
            elif isinstance(getattr(cfg, f.name), list):
                cur = getattr(cfg, f.name)
                conv = type(cur[0]) if cur else str
                setattr(cfg, f.name, [conv(s.strip()) for s in env.strip("[]").split(",") if s.strip()])
            else:
                cur = getattr(cfg, f.name)
                setattr(cfg, f.name, type(cur)(env) if not isinstance(cur, bool) else env.lower() in ("1", "true"))
        cfg.blocked_states = [s.upper() for s in cfg.blocked_states]
        return cfg

    def save(self, path: str | os.PathLike | None = None) -> Path:
        """Write only the settings that differ from the defaults, so updates can improve the rest."""
        p = Path(path) if path else Path(self.home) / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        defaults = asdict(type(self)())
        p.write_text(json.dumps({k: v for k, v in asdict(self).items() if v != defaults[k]}, indent=2))
        return p

    def set_saved(self, **values) -> Path:
        """Change only these settings in config.json and leave the rest of the file as it is."""
        p = Path(self.home) / "config.json"
        data = json.loads(p.read_text()) if p.exists() else {}
        data.update(values)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, p)
        return p

    # --- API key: stored separately, owner-read-only ---
    def read_api_key(self) -> str | None:
        env = os.environ.get("ALPR_API_KEY")
        if env:
            return env
        return self.key_path.read_text().strip() if self.key_path.exists() else None

    def write_api_key(self, key: str) -> None:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
