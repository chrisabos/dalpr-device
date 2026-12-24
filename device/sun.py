"""Is it day or night where the camera is? Worked out from the date, time and position, with no internet.

Settings are compared by day and by night apart (``tuning.py``), as what helps in daylight can hurt in the dark.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

DAY_ABOVE = 3.0      # degrees: from about 15 to 20 minutes after sunrise until as long before sunset
NIGHT_BELOW = -6.0   # degrees: the end of civil twilight, about half an hour after sunset


def elevation(utc: datetime, lat: float, lon: float) -> float:
    """The sun's height above the horizon in degrees, good to a fraction of a degree (low-precision
    formulas of the Astronomical Almanac, without refraction)."""
    d = (utc - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    g = math.radians(357.529 + 0.98560028 * d)                                       # mean anomaly
    ecl = math.radians(280.459 + 0.98564736 * d + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    tilt = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(tilt) * math.sin(ecl), math.cos(ecl))
    dec = math.asin(math.sin(tilt) * math.sin(ecl))
    hour = math.radians((280.46061837 + 360.98564736629 * d + lon) % 360) - ra       # how far past noon
    phi = math.radians(lat)
    return math.degrees(math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(hour)))


def light(utc: datetime, lat: float, lon: float) -> str | None:
    """"day", "night", or None around sunrise and sunset."""
    e = elevation(utc, lat, lon)
    return "day" if e >= DAY_ABOVE else "night" if e <= NIGHT_BELOW else None
