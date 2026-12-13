"""Offline US-state lookup and collection geofence.

Uses a bundled, simplified US state boundary file (``data/us-states.json``, derived from
US Census boundaries). Because the outlines are simplified, the fence is conservative:
any point within ``border_buffer_m`` of a blocked state counts as inside it, and a
point that falls in no state (offshore, Canada, Mexico, bad fix) is not recorded.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

DATA = Path(__file__).parent / "data" / "us-states.json"

STATE_CODES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO",
    "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA",
    "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA",
    "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT",
    "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM",
    "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD",
    "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY", "Puerto Rico": "PR",
}


@dataclass(frozen=True)
class FenceDecision:
    allowed: bool
    state: str | None
    reason: str | None = None


@lru_cache(maxsize=1)
def _states():
    feats = json.loads(DATA.read_text())["features"]
    codes, geoms = [], []
    for f in feats:
        code = STATE_CODES.get(f["properties"]["name"])
        if code:
            codes.append(code)
            geoms.append(shape(f["geometry"]))
    return codes, geoms, STRtree(geoms)


def _deg_buffer(lat: float, metres: float) -> float:
    # Degrees of longitude shrink with latitude; use the larger (longitude) span so the
    # buffer is never smaller than requested.
    return metres / (111_320 * max(math.cos(math.radians(lat)), 0.2))


def state_at(lat: float, lon: float) -> str | None:
    codes, geoms, tree = _states()
    pt = Point(lon, lat)
    for i in tree.query(pt):
        if geoms[i].covers(pt):
            return codes[i]
    return None


class Geofence:
    def __init__(self, blocked_states: list[str], border_buffer_m: float = 2000.0):
        self.blocked = {s.upper() for s in blocked_states}
        self.buffer_m = border_buffer_m

    def check(self, lat: float, lon: float) -> FenceDecision:
        state = state_at(lat, lon)
        if state is None:
            return FenceDecision(False, None, "location is not inside a known US state")
        if state in self.blocked:
            return FenceDecision(False, state, f"collection disabled in {state}")
        if self.buffer_m > 0 and self.blocked:
            codes, geoms, tree = _states()
            pt = Point(lon, lat)
            near = pt.buffer(_deg_buffer(lat, self.buffer_m))
            for i in tree.query(near):
                if codes[i] in self.blocked and geoms[i].intersects(near):
                    return FenceDecision(False, state, f"within {self.buffer_m:.0f} m of {codes[i]} border")
        return FenceDecision(True, state)
