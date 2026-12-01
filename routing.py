"""Geodesy, route planning, multi-profile OSRM road snapping, GPX I/O, and realistic movement physics."""

from __future__ import annotations

import json
import math
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

EARTH_RADIUS_M = 6_371_000.0
OSRM_FALLBACK_BASE = "https://router.project-osrm.org/route/v1"
OSRM_PROFILE_URLS = {
    "foot": "https://routing.openstreetmap.de/routed-foot/route/v1/foot",
    "bike": "https://routing.openstreetmap.de/routed-bike/route/v1/bike",
    "car": "https://routing.openstreetmap.de/routed-car/route/v1/driving",
    "driving": "https://routing.openstreetmap.de/routed-car/route/v1/driving",
}
USER_AGENT = "XingtuLocationDesktop/4.1"

TRANSPORT_MODES: dict[str, dict[str, Any]] = {
    "run": {
        "label": "步行/跑步",
        "osrm_profile": "foot",
        "min_speed": 3.0,
        "max_speed": 20.0,
        "default_speed": 11.0,
        "presets": [("步行", 5.0), ("慢跑", 8.5), ("配速", 11.0), ("冲刺", 15.0)],
        "loops": [
            ("400m操场", 400.0, "oval"),
            ("1 km", 1000.0, "road"),
            ("3 km", 3000.0, "road"),
            ("5 km", 5000.0, "road"),
            ("10 km", 10000.0, "road"),
        ],
    },
    "bike": {
        "label": "骑行",
        "osrm_profile": "bike",
        "min_speed": 8.0,
        "max_speed": 40.0,
        "default_speed": 20.0,
        "presets": [("休闲", 14.0), ("通勤", 20.0), ("公路", 28.0), ("冲刺", 36.0)],
        "loops": [
            ("3 km", 3000.0, "road"),
            ("5 km", 5000.0, "road"),
            ("10 km", 10000.0, "road"),
            ("20 km", 20000.0, "road"),
        ],
    },
    "drive": {
        "label": "驾车",
        "osrm_profile": "car",
        "min_speed": 15.0,
        "max_speed": 120.0,
        "default_speed": 50.0,
        "presets": [("城区", 30.0), ("主干", 50.0), ("快速", 80.0), ("高速", 110.0)],
        "loops": [
            ("5 km", 5000.0, "road"),
            ("10 km", 10000.0, "road"),
            ("20 km", 20000.0, "road"),
            ("30 km", 30000.0, "road"),
        ],
    },
}

_ENTITY_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def transport_osrm_profile(transport_mode: str) -> str:
    return str(TRANSPORT_MODES.get(transport_mode, TRANSPORT_MODES["run"])["osrm_profile"])


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in meters between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return initial bearing in degrees [0, 360) from point 1 to point 2."""
    if abs(lat1 - lat2) < 1e-10 and abs(lon1 - lon2) < 1e-10:
        return 0.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_lam = math.radians(lon2 - lon1)
    y = math.sin(d_lam) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(d_lam)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def destination_point(lat: float, lon: float, bearing_deg: float, distance_m: float) -> tuple[float, float]:
    """Project a point forward by distance_m along bearing_deg."""
    if distance_m == 0:
        return lat, lon
    ang = distance_m / EARTH_RADIUS_M
    brng = math.radians(bearing_deg)
    phi1 = math.radians(lat)
    lam1 = math.radians(lon)
    phi2 = math.asin(
        clamp(math.sin(phi1) * math.cos(ang) + math.cos(phi1) * math.sin(ang) * math.cos(brng), -1.0, 1.0)
    )
    lam2 = lam1 + math.atan2(
        math.sin(brng) * math.sin(ang) * math.cos(phi1),
        math.cos(ang) - math.sin(phi1) * math.sin(phi2),
    )
    lon_deg = (math.degrees(lam2) + 540.0) % 360.0 - 180.0
    return clamp(math.degrees(phi2), -85.0511, 85.0511), lon_deg


def offset_lat_lon(lat: float, lon: float, east_m: float, north_m: float) -> tuple[float, float]:
    """Offset a coordinate by small local East/North distances in meters."""
    d_lat = (north_m / EARTH_RADIUS_M) * (180.0 / math.pi)
    cos_lat = max(0.05, math.cos(math.radians(lat)))
    d_lon = (east_m / (EARTH_RADIUS_M * cos_lat)) * (180.0 / math.pi)
    return clamp(lat + d_lat, -85.0511, 85.0511), (lon + d_lon + 540.0) % 360.0 - 180.0


def format_pace(speed_kmh: float) -> str:
    """Format speed in km/h as running pace e.g. 5'27\"/km."""
    speed = max(0.5, speed_kmh)
    sec_per_km = round(3600.0 / speed)
    minutes, seconds = divmod(sec_per_km, 60)
    return f"{minutes}'{seconds:02d}\"/km"


def format_speed_metric(speed_kmh: float, transport_mode: str = "run") -> str:
    """Format primary speed display: pace for running, km/h for cycling/driving."""
    if transport_mode == "run":
        return format_pace(speed_kmh)
    return f"{speed_kmh:.1f} km/h"


def format_duration(seconds: float) -> str:
    """Format elapsed/estimated seconds as MM:SS or H:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_distance(meters: float) -> str:
    """Format meters cleanly for UI display."""
    if meters < 1000:
        return f"{meters:.0f} m"
    return f"{meters / 1000:.2f} km"


class RouteTrack:
    """Precomputed polyline metrics for fast distance interpolation and split rendering."""

    def __init__(self, points: list[tuple[float, float]]):
        cleaned: list[tuple[float, float]] = []
        for lat, lon in points:
            pt = (float(lat), float(lon))
            if not cleaned or haversine_distance(*cleaned[-1], *pt) >= 0.25:
                cleaned.append(pt)
        self.points = cleaned
        self.cum_distances: list[float] = [0.0]
        for i in range(1, len(cleaned)):
            seg = haversine_distance(*cleaned[i - 1], *cleaned[i])
            self.cum_distances.append(self.cum_distances[-1] + seg)
        self.total_distance_m = self.cum_distances[-1] if self.cum_distances else 0.0

    @property
    def valid_for_run(self) -> bool:
        return len(self.points) >= 2 and self.total_distance_m >= 5.0

    def sample_at(self, distance_m: float, reverse: bool = False) -> tuple[float, float, float, int]:
        """Return (lat, lon, bearing_deg, segment_index) at distance_m along track."""
        if not self.points:
            return 0.0, 0.0, 0.0, 0
        if len(self.points) == 1 or self.total_distance_m <= 0.0:
            return self.points[0][0], self.points[0][1], 0.0, 0

        d = clamp(distance_m, 0.0, self.total_distance_m)
        if reverse:
            d = self.total_distance_m - d

        lo, hi = 0, len(self.cum_distances) - 2
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.cum_distances[mid] <= d <= self.cum_distances[mid + 1]:
                lo = mid
                break
            if d < self.cum_distances[mid]:
                hi = mid - 1
            else:
                lo = mid + 1
        idx = int(clamp(lo, 0, len(self.points) - 2))
        d0 = self.cum_distances[idx]
        d1 = self.cum_distances[idx + 1]
        span = max(1e-6, d1 - d0)
        frac = clamp((d - d0) / span, 0.0, 1.0)
        lat1, lon1 = self.points[idx]
        lat2, lon2 = self.points[idx + 1]
        lat = lat1 + (lat2 - lat1) * frac
        lon = lon1 + (lon2 - lon1) * frac
        bearing = initial_bearing(lat2, lon2, lat1, lon1) if reverse else initial_bearing(lat1, lon1, lat2, lon2)
        return lat, lon, bearing, idx

    def split_at(self, distance_m: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
        """Split polyline into (completed_points, remaining_points) at distance_m."""
        if len(self.points) < 2:
            return list(self.points), []
        d = clamp(distance_m, 0.0, self.total_distance_m)
        if d <= 0.0:
            return [], list(self.points)
        if d >= self.total_distance_m:
            return list(self.points), []
        lat, lon, _, idx = self.sample_at(d)
        split_pt = (lat, lon)
        completed = self.points[: idx + 1] + [split_pt]
        remaining = [split_pt] + self.points[idx + 1 :]
        return completed, remaining

    def milestone_markers(self, interval_m: float = 1000.0) -> list[tuple[float, float, str]]:
        """Return distance milestone labels (e.g. '1km', '2km') along the route."""
        if self.total_distance_m < interval_m * 1.05:
            return []
        markers: list[tuple[float, float, str]] = []
        d = interval_m
        while d < self.total_distance_m - 60.0 and len(markers) < 50:
            lat, lon, _, _ = self.sample_at(d)
            label = f"{int(round(d / 1000))}km" if d >= 1000 else f"{int(round(d))}m"
            markers.append((lat, lon, label))
            d += interval_m
        return markers


class RoadRouter:
    """Caches and queries OSRM foot / bike / car routing to snap waypoints to real road networks."""

    def __init__(self):
        self._cache: dict[tuple[str, tuple[tuple[float, float], ...]], list[tuple[float, float]]] = {}

    def _query_chunk(self, profile: str, chunk: tuple[tuple[float, float], ...]) -> list[tuple[float, float]]:
        coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in chunk)
        primary = OSRM_PROFILE_URLS.get(profile, OSRM_PROFILE_URLS["foot"])
        fallback_prof = "driving" if profile in ("car", "driving") else profile
        urls = [
            f"{primary}/{coord_str}?overview=full&geometries=geojson&steps=false",
            f"{OSRM_FALLBACK_BASE}/{quote(fallback_prof)}/{coord_str}?overview=full&geometries=geojson&steps=false",
        ]
        last_exc: Exception | None = None
        for url in urls:
            try:
                req = Request(url, headers={"User-Agent": USER_AGENT})
                with urlopen(req, timeout=8) as resp:
                    payload = json.load(resp)
                if payload.get("code") == "Ok" and payload.get("routes"):
                    geom = payload["routes"][0]["geometry"]["coordinates"]
                    return [(float(lat), float(lon)) for lon, lat in geom]
            except Exception as exc:
                last_exc = exc
                continue
        raise RuntimeError(f"道路规划服务未返回有效路线（{last_exc or '无结果'}）")

    def snap(self, waypoints: list[tuple[float, float]], profile: str = "foot") -> list[tuple[float, float]]:
        if len(waypoints) < 2:
            return list(waypoints)
        prof = profile if profile in ("foot", "bike", "car", "driving") else "foot"
        rounded = tuple((round(lat, 6), round(lon, 6)) for lat, lon in waypoints)
        key = (prof, rounded)
        if key in self._cache:
            return list(self._cache[key])

        coords: list[tuple[float, float]] = []
        step = 19
        for start in range(0, len(rounded) - 1, step):
            chunk = rounded[start : start + step + 1]
            seg_pts = self._query_chunk(prof, chunk)
            if coords and seg_pts:
                coords.extend(seg_pts[1:])
            else:
                coords.extend(seg_pts)

        if len(coords) < 2:
            raise RuntimeError("未生成有效道路轨迹")
        self._cache[key] = coords
        return list(coords)


def generate_oval_track(
    center_lat: float,
    center_lon: float,
    target_distance_m: float = 400.0,
    rotation_deg: float = 12.0,
    points_per_curve: int = 16,
) -> list[tuple[float, float]]:
    """Generate a smooth closed stadium oval track around center_lat, center_lon."""
    target = clamp(target_distance_m, 100.0, 50_000.0)
    ratio = 2.31
    radius = target / (2.0 * ratio + 2.0 * math.pi)
    half_straight = (ratio * radius) / 2.0
    theta = math.radians(rotation_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)

    def to_geo(local_x: float, local_y: float) -> tuple[float, float]:
        east = local_x * cos_t - local_y * sin_t
        north = local_x * sin_t + local_y * cos_t
        return offset_lat_lon(center_lat, center_lon, east, north)

    pts: list[tuple[float, float]] = []
    for i in range(points_per_curve + 1):
        a = -math.pi / 2 + (math.pi * i / points_per_curve)
        pts.append(to_geo(half_straight + radius * math.cos(a), radius * math.sin(a)))
    for i in range(points_per_curve + 1):
        a = math.pi / 2 + (math.pi * i / points_per_curve)
        pts.append(to_geo(-half_straight + radius * math.cos(a), radius * math.sin(a)))
    pts.append(pts[0])
    return pts


def generate_road_loop(
    start_lat: float,
    start_lon: float,
    target_distance_m: float,
    router: RoadRouter,
    heading_deg: float = 0.0,
    profile: str = "foot",
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], bool]:
    """Generate a closed loop around start_lat/start_lon and try to snap to real roads."""
    target = clamp(target_distance_m, 300.0, 100_000.0)
    base_radius = target / (5.66 * 1.35)

    def make_anchors(radius_m: float, hdg: float) -> list[tuple[float, float]]:
        center_lat, center_lon = destination_point(start_lat, start_lon, hdg, radius_m)
        p0 = (start_lat, start_lon)
        p1 = destination_point(center_lat, center_lon, (hdg + 85.0) % 360.0, radius_m * 0.92)
        p2 = destination_point(center_lat, center_lon, hdg % 360.0, radius_m * 1.04)
        p3 = destination_point(center_lat, center_lon, (hdg - 85.0) % 360.0, radius_m * 0.92)
        return [p0, p1, p2, p3, p0]

    best_pair = None
    best_err = float("inf")
    radius = base_radius
    for attempt in range(3):
        if attempt > 0:
            time.sleep(0.25)
        cur_hdg = (heading_deg + attempt * 90.0) % 360.0 if attempt > 0 and best_err > 0.35 else heading_deg
        cur_anchors = make_anchors(radius, cur_hdg)
        try:
            cur_path = router.snap(cur_anchors, profile=profile)
        except Exception:
            continue
        actual = RouteTrack(cur_path).total_distance_m
        err = abs(actual - target) / target if target > 0 else 0.0
        if err < best_err and len(cur_path) >= 2:
            best_err = err
            best_pair = (cur_anchors, cur_path)
        if err <= 0.14 or actual <= 50.0:
            break
        radius = clamp(radius * (target / actual), 40.0, 25_000.0)

    if best_pair is not None:
        return best_pair[0], best_pair[1], True

    poly = generate_oval_track(start_lat, start_lon, target_distance_m=target, rotation_deg=heading_deg)
    dlat = start_lat - poly[0][0]
    dlon = start_lon - poly[0][1]
    shifted = [(lat + dlat, lon + dlon) for lat, lon in poly]
    return shifted[::4] + [shifted[0]], shifted, False


def parse_gpx_text(raw: str) -> list[tuple[float, float]]:
    """Parse track/route/way points from GPX XML text safely."""
    if _ENTITY_RE.search(raw):
        raise ValueError("不支持包含 DTD/ENTITY 声明的 GPX 文件")
    root = ET.fromstring(raw)

    def local_name(elem: ET.Element) -> str:
        return elem.tag.rpartition("}")[2]

    points: list[tuple[float, float]] = []
    for tag in ("trkpt", "rtept", "wpt"):
        found: list[tuple[float, float]] = []
        for elem in root.iter():
            if local_name(elem) == tag:
                try:
                    lat = float(elem.attrib["lat"])
                    lon = float(elem.attrib["lon"])
                except (KeyError, ValueError):
                    continue
                if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                    found.append((lat, lon))
        if found:
            points = found
            break
    if len(points) < 2:
        raise ValueError("GPX 文件中至少需要 2 个有效坐标点")
    return points


def parse_gpx(path: str | Path) -> list[tuple[float, float]]:
    return parse_gpx_text(Path(path).read_text(encoding="utf-8"))


def export_gpx_text(
    points: list[tuple[float, float]],
    speed_kmh: float = 10.0,
    name: str = "星图模拟运动路线",
) -> str:
    if len(points) < 2:
        raise ValueError("至少需要 2 个坐标点才能导出 GPX")
    speed_mps = max(0.5, speed_kmh / 3.6)
    current = datetime.now(timezone.utc).replace(microsecond=0)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="XingtuLocationDesktop/4.1" xmlns="http://www.topografix.com/GPX/1/1">',
        f"  <trk><name>{_xml_escape(name)}</name><trkseg>",
    ]
    prev = None
    for lat, lon in points:
        if prev is not None:
            dt = haversine_distance(prev[0], prev[1], lat, lon) / speed_mps
            current = current + timedelta(seconds=max(0.5, dt))
        prev = (lat, lon)
        stamp = current.isoformat().replace("+00:00", "Z")
        lines.append(f'    <trkpt lat="{lat:.7f}" lon="{lon:.7f}"><time>{stamp}</time></trkpt>')
    lines.extend(["  </trkseg></trk>", "</gpx>"])
    return "\n".join(lines) + "\n"


def export_gpx(
    path: str | Path,
    points: list[tuple[float, float]],
    speed_kmh: float = 10.0,
    name: str = "星图模拟运动路线",
) -> None:
    xml_text = export_gpx_text(points, speed_kmh=speed_kmh, name=name)
    target = Path(path)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(xml_text, encoding="utf-8")
    tmp.replace(target)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


@dataclass
class RunSnapshot:
    state: str  # "idle" | "running" | "paused" | "finished"
    lat: float
    lon: float
    raw_lat: float
    raw_lon: float
    bearing_deg: float
    speed_kmh: float
    target_speed_kmh: float
    pace_text: str
    lap_distance_m: float
    total_distance_m: float
    covered_distance_m: float
    progress: float
    lap: int
    elapsed_s: float
    eta_s: float
    reverse: bool
    transport_mode: str = "run"
    target_distance_m: float = 0.0
    target_duration_s: float = 0.0
    target_progress: float = 0.0
    finish_reason: str = ""
    micro_pause: bool = False


class RunnerPhysics:
    """Realistic movement simulator supporting run/bike/drive, warm-up ramp, anti-overlap lap lane drift,
    optional simulated traffic pauses, and auto-stop distance/duration targets."""

    def __init__(
        self,
        track: RouteTrack,
        speed_kmh: float = 10.0,
        loop_mode: str = "loop",
        natural_variation: bool = True,
        transport_mode: str = "run",
        target_distance_m: float = 0.0,
        target_duration_s: float = 0.0,
        lap_lane_offset: bool = True,
        occasional_pause: bool = False,
    ):
        self.track = track
        self.transport_mode = transport_mode if transport_mode in TRANSPORT_MODES else "run"
        self.target_speed_kmh = clamp(speed_kmh, 2.0, 130.0)
        self.loop_mode = loop_mode if loop_mode in ("once", "loop", "pingpong") else "loop"
        self.natural_variation = bool(natural_variation)
        self.target_distance_m = max(0.0, float(target_distance_m or 0.0))
        self.target_duration_s = max(0.0, float(target_duration_s or 0.0))
        self.lap_lane_offset = bool(lap_lane_offset)
        self.occasional_pause = bool(occasional_pause)

        self.state = "running"
        self.finish_reason = ""
        self.lap = 1
        self.lap_distance_m = 0.0
        self.covered_distance_m = 0.0
        self.elapsed_s = 0.0
        self.reverse = False

        self._phase = random.uniform(0.0, math.tau)
        self._speed_ar = 0.0
        self._east_drift_m = 0.0
        self._north_drift_m = 0.0
        # Per-lap lateral offset (meters) to avoid pixel-identical overlap on multi-lap runs
        self._lap_lateral_m = 0.0
        self._lap_phase = random.uniform(0.0, math.tau)
        # Simulated traffic light / brief breather pause state
        self._next_pause_at = random.uniform(110.0, 210.0)
        self._pause_remaining_s = 0.0

        lat, lon, bearing, _ = self.track.sample_at(0.0, reverse=False)
        self._last_snapshot = RunSnapshot(
            state=self.state,
            lat=lat,
            lon=lon,
            raw_lat=lat,
            raw_lon=lon,
            bearing_deg=bearing,
            speed_kmh=self.target_speed_kmh,
            target_speed_kmh=self.target_speed_kmh,
            pace_text=format_speed_metric(self.target_speed_kmh, self.transport_mode),
            lap_distance_m=0.0,
            total_distance_m=self.track.total_distance_m,
            covered_distance_m=0.0,
            progress=0.0,
            lap=1,
            elapsed_s=0.0,
            eta_s=self._compute_eta(0.0, 0.0, 0.0),
            reverse=False,
            transport_mode=self.transport_mode,
            target_distance_m=self.target_distance_m,
            target_duration_s=self.target_duration_s,
            target_progress=0.0,
            finish_reason="",
            micro_pause=False,
        )

    @property
    def current(self) -> RunSnapshot:
        return self._last_snapshot

    def _compute_eta(self, lap_dist: float, covered: float, elapsed: float) -> float:
        mps = max(0.5, self.target_speed_kmh / 3.6)
        etas: list[float] = []
        if self.target_distance_m > 0:
            etas.append(max(0.0, self.target_distance_m - covered) / mps)
        if self.target_duration_s > 0:
            etas.append(max(0.0, self.target_duration_s - elapsed))
        if etas:
            return min(etas)
        return max(0.0, self.track.total_distance_m - lap_dist) / mps

    def set_speed(self, speed_kmh: float) -> None:
        self.target_speed_kmh = clamp(speed_kmh, 2.0, 130.0)

    def set_loop_mode(self, loop_mode: str) -> None:
        if loop_mode in ("once", "loop", "pingpong"):
            self.loop_mode = loop_mode

    def set_natural_variation(self, enabled: bool) -> None:
        self.natural_variation = bool(enabled)
        if not self.natural_variation:
            self._speed_ar = 0.0
            self._east_drift_m = 0.0
            self._north_drift_m = 0.0

    def set_lap_lane_offset(self, enabled: bool) -> None:
        self.lap_lane_offset = bool(enabled)
        if not self.lap_lane_offset:
            self._lap_lateral_m = 0.0

    def set_occasional_pause(self, enabled: bool) -> None:
        self.occasional_pause = bool(enabled)
        if not self.occasional_pause:
            self._pause_remaining_s = 0.0

    def set_targets(self, target_distance_m: float | None = None, target_duration_s: float | None = None) -> None:
        if target_distance_m is not None:
            self.target_distance_m = max(0.0, float(target_distance_m))
        if target_duration_s is not None:
            self.target_duration_s = max(0.0, float(target_duration_s))

    def pause(self) -> RunSnapshot:
        if self.state == "running":
            self.state = "paused"
            self._last_snapshot.state = "paused"
            self._last_snapshot.speed_kmh = 0.0
        return self._last_snapshot

    def resume(self) -> RunSnapshot:
        if self.state == "paused":
            self.state = "running"
            self._last_snapshot.state = "running"
        return self._last_snapshot

    def _roll_new_lap_lane(self) -> None:
        if self.lap_lane_offset and self.lap > 1:
            # Pick a realistic track lane offset in [-1.8m, +1.8m] distinct from previous lap
            self._lap_lateral_m = random.uniform(-1.8, 1.8)
            self._lap_phase = random.uniform(0.0, math.tau)
        else:
            self._lap_lateral_m = 0.0

    def step(self, dt: float) -> RunSnapshot:
        dt = clamp(dt, 0.0, 5.0)
        if self.state != "running" or not self.track.valid_for_run:
            return self._last_snapshot

        self.elapsed_s += dt
        self._phase += dt * 0.45

        # Optional simulated traffic-light / breather micro-pause
        micro_pause = False
        if self.occasional_pause:
            if self._pause_remaining_s > 0.0:
                self._pause_remaining_s = max(0.0, self._pause_remaining_s - dt)
                micro_pause = True
            elif self.elapsed_s >= self._next_pause_at:
                self._pause_remaining_s = random.uniform(4.0, 9.0)
                self._next_pause_at = self.elapsed_s + random.uniform(120.0, 240.0)
                micro_pause = True

        if micro_pause:
            instant_speed = 0.0
        elif self.natural_variation:
            # Warm-up ramp during first 10 seconds (smoothly rises from 58% to 100%)
            ramp = clamp(0.58 + 0.42 * (self.elapsed_s / 10.0), 0.58, 1.0)
            self._speed_ar = 0.72 * self._speed_ar + random.gauss(0.0, 0.025)
            wave = 0.035 * math.sin(self._phase) + clamp(self._speed_ar, -0.07, 0.07)
            instant_speed = clamp(self.target_speed_kmh * ramp * (1.0 + wave), 1.5, 135.0)
        else:
            instant_speed = self.target_speed_kmh

        delta_m = (instant_speed / 3.6) * dt
        total = self.track.total_distance_m
        prev_lap = self.lap
        self.lap_distance_m += delta_m
        self.covered_distance_m += delta_m

        if self.lap_distance_m >= total:
            if self.loop_mode == "once":
                overflow = self.lap_distance_m - total
                self.covered_distance_m = max(0.0, self.covered_distance_m - overflow)
                self.lap_distance_m = total
                self.state = "finished"
                self.finish_reason = "已到达路线终点"
            elif self.loop_mode == "loop":
                completed_laps = int(self.lap_distance_m // total)
                self.lap += completed_laps
                self.lap_distance_m %= total
            else:  # pingpong
                while self.lap_distance_m >= total:
                    self.lap_distance_m -= total
                    self.reverse = not self.reverse
                    if not self.reverse:
                        self.lap += 1

        if self.lap != prev_lap:
            self._roll_new_lap_lane()

        # Check auto-stop targets (distance / duration)
        if self.state == "running":
            if self.target_distance_m > 0 and self.covered_distance_m >= self.target_distance_m:
                self.covered_distance_m = self.target_distance_m
                self.state = "finished"
                self.finish_reason = f"已达目标距离 ({format_distance(self.target_distance_m)})"
            elif self.target_duration_s > 0 and self.elapsed_s >= self.target_duration_s:
                self.elapsed_s = self.target_duration_s
                self.state = "finished"
                self.finish_reason = f"已达目标时长 ({format_duration(self.target_duration_s)})"

        raw_lat, raw_lon, bearing, _ = self.track.sample_at(self.lap_distance_m, reverse=self.reverse)

        east_total = 0.0
        north_total = 0.0
        if self.state == "running":
            # Per-lap perpendicular lane offset (smooth curve so laps don't overlap pixel-for-pixel)
            if self.lap_lane_offset and self.lap > 1:
                prog_rad = (self.lap_distance_m / max(1.0, total)) * math.tau
                lateral = self._lap_lateral_m + 0.55 * math.sin(prog_rad + self._lap_phase)
                perp_rad = math.radians((bearing + 90.0) % 360.0)
                east_total += lateral * math.sin(perp_rad)
                north_total += lateral * math.cos(perp_rad)

            if self.natural_variation and not micro_pause:
                drift_cap = 2.0 if self.transport_mode == "run" else 1.4
                self._east_drift_m = clamp(0.84 * self._east_drift_m + random.gauss(0.0, 0.42), -drift_cap, drift_cap)
                self._north_drift_m = clamp(0.84 * self._north_drift_m + random.gauss(0.0, 0.42), -drift_cap, drift_cap)
                east_total += self._east_drift_m
                north_total += self._north_drift_m

        lat, lon = offset_lat_lon(raw_lat, raw_lon, east_total, north_total) if (east_total or north_total) else (raw_lat, raw_lon)

        progress = clamp(self.lap_distance_m / max(1.0, total), 0.0, 1.0)
        progress_display = (1.0 - progress) if self.reverse else progress

        goal_ratios: list[float] = []
        if self.target_distance_m > 0:
            goal_ratios.append(clamp(self.covered_distance_m / self.target_distance_m, 0.0, 1.0))
        if self.target_duration_s > 0:
            goal_ratios.append(clamp(self.elapsed_s / self.target_duration_s, 0.0, 1.0))
        target_progress = max(goal_ratios) if goal_ratios else progress_display

        eta_s = 0.0 if self.state == "finished" else self._compute_eta(self.lap_distance_m, self.covered_distance_m, self.elapsed_s)
        display_speed = self.target_speed_kmh if self.state == "finished" else (0.0 if micro_pause else instant_speed)

        self._last_snapshot = RunSnapshot(
            state=self.state,
            lat=lat,
            lon=lon,
            raw_lat=raw_lat,
            raw_lon=raw_lon,
            bearing_deg=bearing,
            speed_kmh=0.0 if self.state == "finished" else instant_speed,
            target_speed_kmh=self.target_speed_kmh,
            pace_text="等灯/停顿" if micro_pause else format_speed_metric(display_speed, self.transport_mode),
            lap_distance_m=self.lap_distance_m,
            total_distance_m=total,
            covered_distance_m=self.covered_distance_m,
            progress=target_progress if goal_ratios else progress_display,
            lap=self.lap,
            elapsed_s=self.elapsed_s,
            eta_s=eta_s,
            reverse=self.reverse,
            transport_mode=self.transport_mode,
            target_distance_m=self.target_distance_m,
            target_duration_s=self.target_duration_s,
            target_progress=target_progress,
            finish_reason=self.finish_reason,
            micro_pause=micro_pause,
        )
        return self._last_snapshot
