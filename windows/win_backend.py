"""Local HTTP backend and tile proxy shared by the Windows WebView2 / Browser App shell."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image, ImageEnhance

BASE_DIR = (
    Path(getattr(sys, "_MEIPASS"))
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent.parent
)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app import (  # noqa: E402
    LocationSimulation,
    open_android_dev_options,
    pair_ios_device,
    probe_devices,
    reveal_ios_developer_mode,
    setup_android_device,
)
from routing import (  # noqa: E402
    RoadRouter,
    RouteTrack,
    RunSnapshot,
    export_gpx_text,
    generate_oval_track,
    generate_road_loop,
    parse_gpx_text,
)

WEB_DIR = BASE_DIR / "windows" / "web"
USER_AGENT = "XingtuLocationDesktop/4.0"
GEOCODER = "https://nominatim.openstreetmap.org/search"
OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
SAT_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
CACHE_AGE = 7 * 86400
MAX_MEMORY_TILES = 360
RECENT_LIMIT = 10

_DARK_Y_LUT = [max(16, min(230, int(235 - (i / 255.0) ** 1.25 * 218))) for i in range(256)]
_DARK_CB_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 + 4))) for i in range(256)]
_DARK_CR_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 - 3))) for i in range(256)]
_TILE_PATH_RE = re.compile(r"^/tiles/(dark|voyager|osm|satellite)/(\d+)/(\d+)/(\d+)\.png$")


def user_data_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
        return root / "XingtuLocation"
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return root / "xingtu-location"


def tile_cache_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return root / "XingtuLocation" / "tiles"
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "xingtu-location" / "tiles"


def normalized_places(records: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not isinstance(records, list):
        return result
    for entry in records:
        if not isinstance(entry, dict):
            continue
        lat, lon = entry.get("lat"), entry.get("lon")
        if type(lat) not in (int, float) or type(lon) not in (int, float):
            continue
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            name = entry.get("name")
            result.append({
                "lat": float(lat),
                "lon": float(lon),
                "name": name if isinstance(name, str) and name else "地图选点",
            })
        if len(result) == RECENT_LIMIT:
            break
    return result


class PlaceSearch:
    def __init__(self):
        self.cache: dict[str, list[dict[str, Any]]] = {}
        self.last_request = float("-inf")
        self._lock = threading.Lock()

    def search(self, query: str) -> list[dict[str, Any]]:
        key = query.casefold()
        with self._lock:
            if key in self.cache:
                return self.cache[key]
            wait_s = max(0.0, 1.0 - (time.monotonic() - self.last_request))
            if wait_s > 0:
                time.sleep(wait_s)
            self.last_request = time.monotonic()

        params = urlencode({"format": "json", "limit": 5, "q": query, "accept-language": "zh-CN"})
        request = Request(f"{GEOCODER}?{params}", headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=10) as response:
            matches = json.load(response)
        places = normalized_places([
            {"lat": float(place["lat"]), "lon": float(place["lon"]), "name": place["display_name"]}
            for place in matches
        ])
        with self._lock:
            self.cache[key] = places
        return places


class TileProxy:
    """Downloads, caches, and tone-grades OpenStreetMap / Esri satellite tiles."""

    def __init__(self, cache_root: Path):
        self.cache_root = cache_root
        self._mem: OrderedDict[tuple[str, int, int, int], tuple[bytes, str]] = OrderedDict()
        self._lock = threading.Lock()

    def get_tile(self, style: str, z: int, x: int, y: int) -> tuple[bytes, str]:
        if z < 0 or z > 19:
            raise ValueError("Invalid zoom")
        cols = 1 << z
        x = x % cols
        if y < 0 or y >= cols:
            raise ValueError("Invalid y")

        mem_key = (style, z, x, y)
        with self._lock:
            cached = self._mem.get(mem_key)
            if cached is not None:
                self._mem.move_to_end(mem_key)
                return cached

        is_sat = style == "satellite"
        disk_ns = "satellite" if is_sat else "osm"
        path = self.cache_root / disk_ns / str(z) / str(x) / f"{y}.tile"
        legacy = self.cache_root / disk_ns / str(z) / str(x) / f"{y}.png"

        raw: bytes | None = None
        stale_raw: bytes | None = None
        for candidate in (path, legacy):
            try:
                data = candidate.read_bytes()
                if time.time() - candidate.stat().st_mtime < CACHE_AGE:
                    raw = data
                else:
                    stale_raw = data
                break
            except OSError:
                continue

        if raw is None:
            template = os.environ.get("XINGTU_TILE_URL") or (SAT_URL if is_sat else OSM_URL)
            url = template.format(z=z, x=x, y=y)
            try:
                req = Request(url, headers={"User-Agent": USER_AGENT})
                with urlopen(req, timeout=8) as resp:
                    raw = resp.read(2 * 1024 * 1024)
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(raw)
                    tmp.replace(path)
                except OSError:
                    pass
            except OSError:
                if stale_raw is None:
                    raise
                raw = stale_raw

        rendered, ctype = self._render(raw, style)
        with self._lock:
            self._mem[mem_key] = (rendered, ctype)
            if len(self._mem) > MAX_MEMORY_TILES:
                self._mem.popitem(last=False)
        return rendered, ctype

    def _render(self, data: bytes, style: str) -> tuple[bytes, str]:
        if style == "satellite":
            return data, "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
        if style == "osm" or os.environ.get("XINGTU_TILE_URL"):
            return data, "image/png"

        im = Image.open(io.BytesIO(data)).convert("RGB")
        if style == "dark":
            y_ch, cb_ch, cr_ch = im.convert("YCbCr").split()
            out = Image.merge(
                "YCbCr",
                (y_ch.point(_DARK_Y_LUT), cb_ch.point(_DARK_CB_LUT), cr_ch.point(_DARK_CR_LUT)),
            ).convert("RGB")
        elif style == "voyager":
            out = ImageEnhance.Brightness(ImageEnhance.Color(im).enhance(0.42)).enhance(1.04)
        else:
            return data, "image/png"
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue(), "image/png"


class StudioController:
    """Thread-safe application controller shared between HTTP API and desktop shell."""

    def __init__(self, data_dir: Path | None = None, cache_dir: Path | None = None):
        self.data_dir = data_dir or user_data_dir()
        self.history_path = self.data_dir / "recent.json"
        self.prefs_path = self.data_dir / "prefs.json"
        self.tile_proxy = TileProxy(cache_dir or tile_cache_dir())

        self.lock = threading.Lock()
        self.simulation = LocationSimulation(on_run_tick=self._on_run_tick)
        self.router = RoadRouter()
        self.searcher = PlaceSearch()

        self.history = self._load_history()
        self.prefs = self._load_prefs()
        self.waypoints: list[tuple[float, float]] = []
        self.route_path: list[tuple[float, float]] = []
        self.route_track = RouteTrack([])
        self.milestones: list[tuple[float, float, str]] = []
        self.last_run_snapshot: RunSnapshot | None = None
        self.needs_restore = False

        self.selected_platform = "auto"
        self.selected_serial = ""
        self.device_info: dict[str, Any] = {
            "connected": False,
            "active_platform": "none",
            "active_device": None,
            "devices": [],
            "device_name": "",
            "driver_missing": False,
            "ios_driver_missing": False,
            "adb_available": False,
            "helper_apk_available": False,
            "status_code": "disconnected",
            "hint": "正在检测 iPhone / Android 设备…",
        }
        self.last_heartbeat = time.monotonic()
        self.client_seen = False

        self._stop_probe = threading.Event()
        self._probe_thread = threading.Thread(target=self._probe_loop, daemon=True, name="win-usb-probe")
        self._probe_thread.start()

    def _on_run_tick(self, snap: RunSnapshot) -> None:
        with self.lock:
            self.last_run_snapshot = snap

    def refresh_devices_now(self) -> dict[str, Any]:
        with self.lock:
            pref_plat = self.selected_platform
            pref_serial = self.selected_serial
        try:
            info = probe_devices(pref_plat, pref_serial)
        except Exception:
            return dict(self.device_info)
        with self.lock:
            self.device_info = info
            active = info.get("active_device")
            if isinstance(active, dict):
                self.simulation.set_target(str(active.get("platform", "auto")), str(active.get("serial", "")))
            else:
                self.simulation.set_target(self.selected_platform, self.selected_serial)
        return info

    def _probe_loop(self) -> None:
        while not self._stop_probe.is_set():
            self.refresh_devices_now()
            self._stop_probe.wait(3.0)

    def _load_history(self) -> list[dict[str, Any]]:
        try:
            return normalized_places(json.loads(self.history_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return []

    def _save_history(self) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.history_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.history_path)

    def _load_prefs(self) -> dict[str, Any]:
        defaults: dict[str, Any] = {
            "color_scheme": "system",
            "map_style": "dark",
            "speed_kmh": 11.0,
            "loop_mode": "loop",
            "snap_to_road": True,
            "natural_variation": True,
            "follow_runner": True,
        }
        try:
            loaded = json.loads(self.prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key in defaults:
                    if key in loaded:
                        defaults[key] = loaded[key]
        except (OSError, ValueError):
            pass
        if defaults["map_style"] not in ("dark", "voyager", "osm", "satellite"):
            defaults["map_style"] = "dark"
        return defaults

    def _save_prefs(self) -> None:
        try:
            self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.prefs_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.prefs, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.prefs_path)
        except OSError:
            pass

    def select_device(self, platform: str = "auto", serial: str = "") -> dict[str, Any]:
        with self.lock:
            self.selected_platform = platform if platform in ("auto", "ios", "android") else "auto"
            self.selected_serial = str(serial or "")
            self.simulation.set_target(self.selected_platform, self.selected_serial)
        return self.refresh_devices_now()

    def touch_heartbeat(self) -> None:
        self.last_heartbeat = time.monotonic()
        self.client_seen = True

    def get_state(self) -> dict[str, Any]:
        self.touch_heartbeat()
        with self.lock:
            snap = self.simulation.run_snapshot or self.last_run_snapshot
            snap_dict = asdict(snap) if (snap is not None and self.simulation.mode == "running") else None
            completed: list[list[float]] = []
            remaining: list[list[float]] = []
            if snap_dict is not None and self.route_track.valid_for_run:
                comp, rem = self.route_track.split_at(snap_dict["lap_distance_m"])
                if snap_dict["reverse"]:
                    comp, rem = rem, comp
                completed = [[p[0], p[1]] for p in comp]
                remaining = [[p[0], p[1]] for p in rem]
            dev = dict(self.device_info)
            return {
                "connected": bool(dev.get("connected")),
                "device_name": str(dev.get("device_name") or ""),
                "driver_missing": bool(dev.get("driver_missing")),
                "ios_driver_missing": bool(dev.get("ios_driver_missing")),
                "adb_available": bool(dev.get("adb_available")),
                "helper_apk_available": bool(dev.get("helper_apk_available")),
                "active_platform": str(dev.get("active_platform") or "none"),
                "active_device": dev.get("active_device"),
                "devices": list(dev.get("devices") or []),
                "status_code": str(dev.get("status_code") or "disconnected"),
                "hint": str(dev.get("hint") or ""),
                "selected_platform": self.selected_platform,
                "selected_serial": self.selected_serial,
                "sim_platform": self.simulation.active_platform,
                "mode": self.simulation.mode,
                "phase": self.simulation.phase,
                "detail": self.simulation.last_detail,
                "error_code": self.simulation.last_error_code,
                "needs_restore": self.needs_restore,
                "run_snapshot": snap_dict,
                "completed_path": completed,
                "remaining_path": remaining,
                "waypoints": [[p[0], p[1]] for p in self.waypoints],
                "route_path": [[p[0], p[1]] for p in self.route_path],
                "total_distance_m": self.route_track.total_distance_m,
                "milestones": [[m[0], m[1], m[2]] for m in self.milestones],
                "history": list(self.history),
                "prefs": dict(self.prefs),
            }

    def update_prefs(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            for key in (
                "color_scheme",
                "map_style",
                "speed_kmh",
                "loop_mode",
                "snap_to_road",
                "natural_variation",
                "follow_runner",
            ):
                if key in updates:
                    self.prefs[key] = updates[key]
            self._save_prefs()
            return dict(self.prefs)

    def start_pin(self, lat: float, lon: float, name: str = "地图选点") -> dict[str, Any]:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError("坐标超出范围")
        place = {"lat": float(lat), "lon": float(lon), "name": str(name or "地图选点")}
        self.simulation.start(place["lat"], place["lon"])
        with self.lock:
            self.needs_restore = True
            key = (round(place["lat"], 5), round(place["lon"], 5))
            self.history = (
                [place]
                + [h for h in self.history if (round(h["lat"], 5), round(h["lon"], 5)) != key]
            )[:RECENT_LIMIT]
            try:
                self._save_history()
            except OSError:
                pass
            return {"ok": True, "history": list(self.history)}

    def delete_history(self, index: int) -> list[dict[str, Any]]:
        with self.lock:
            if 0 <= index < len(self.history):
                self.history = self.history[:index] + self.history[index + 1 :]
                self._save_history()
            return list(self.history)

    def set_route(self, raw_waypoints: list[list[float]], snap: bool) -> dict[str, Any]:
        waypoints = [(float(p[0]), float(p[1])) for p in raw_waypoints]
        warn = ""
        snapped = False
        if len(waypoints) >= 2 and snap:
            try:
                path = self.router.snap(waypoints, profile="foot")
                snapped = True
            except Exception:
                path = list(waypoints)
                warn = "道路规划不可用，已使用直线连接节点"
        else:
            path = list(waypoints)

        track = RouteTrack(path)
        milestones = track.milestone_markers()
        with self.lock:
            self.waypoints = waypoints
            self.route_path = path
            self.route_track = track
            self.milestones = milestones
        return {
            "waypoints": [[p[0], p[1]] for p in waypoints],
            "route_path": [[p[0], p[1]] for p in path],
            "total_distance_m": track.total_distance_m,
            "milestones": [[m[0], m[1], m[2]] for m in milestones],
            "snapped": snapped,
            "warn": warn,
        }

    def generate_loop(self, lat: float, lon: float, distance_m: float, kind: str) -> dict[str, Any]:
        if kind == "oval":
            oval = generate_oval_track(lat, lon, target_distance_m=distance_m)
            waypoints = oval[::4] + [oval[0]]
            path = oval
            snapped = False
            interval = 200.0
        else:
            waypoints, path, snapped = generate_road_loop(lat, lon, distance_m, self.router)
            interval = 1000.0
        track = RouteTrack(path)
        milestones = track.milestone_markers(interval)
        with self.lock:
            self.waypoints = waypoints
            self.route_path = path
            self.route_track = track
            self.milestones = milestones
        return {
            "waypoints": [[p[0], p[1]] for p in waypoints],
            "route_path": [[p[0], p[1]] for p in path],
            "total_distance_m": track.total_distance_m,
            "milestones": [[m[0], m[1], m[2]] for m in milestones],
            "snapped": snapped,
            "kind": kind,
        }

    def import_gpx(self, gpx_text: str) -> dict[str, Any]:
        pts = parse_gpx_text(gpx_text)
        if len(pts) > 12:
            step = max(1, len(pts) // 8)
            handles = pts[::step]
            if handles[-1] != pts[-1]:
                handles.append(pts[-1])
        else:
            handles = list(pts)
        track = RouteTrack(pts)
        milestones = track.milestone_markers()
        with self.lock:
            self.waypoints = handles
            self.route_path = pts
            self.route_track = track
            self.milestones = milestones
        return {
            "waypoints": [[p[0], p[1]] for p in handles],
            "route_path": [[p[0], p[1]] for p in pts],
            "total_distance_m": track.total_distance_m,
            "milestones": [[m[0], m[1], m[2]] for m in milestones],
        }

    def export_gpx(self) -> str:
        with self.lock:
            track = self.route_track
            speed = float(self.prefs["speed_kmh"])
        return export_gpx_text(track.points, speed_kmh=speed)

    def start_run(self, speed_kmh: float, loop_mode: str, natural_variation: bool) -> dict[str, Any]:
        with self.lock:
            track = self.route_track
        snap = self.simulation.start_run(
            track=track,
            speed_kmh=float(speed_kmh),
            loop_mode=str(loop_mode),
            natural_variation=bool(natural_variation),
        )
        with self.lock:
            self.needs_restore = True
            self.last_run_snapshot = snap
        return {"ok": True, "run_snapshot": asdict(snap)}

    def pause_run(self) -> dict[str, Any]:
        snap = self.simulation.pause_run()
        return {"ok": snap is not None, "run_snapshot": asdict(snap) if snap else None}

    def resume_run(self) -> dict[str, Any]:
        snap = self.simulation.resume_run()
        return {"ok": snap is not None, "run_snapshot": asdict(snap) if snap else None}

    def update_run_options(self, options: dict[str, Any]) -> dict[str, Any]:
        if "speed_kmh" in options:
            self.simulation.set_run_speed(float(options["speed_kmh"]))
        if "loop_mode" in options:
            self.simulation.set_run_loop_mode(str(options["loop_mode"]))
        if "natural_variation" in options:
            self.simulation.set_natural_variation(bool(options["natural_variation"]))
        self.update_prefs(options)
        return {"ok": True}

    def stop_simulation(self) -> bool:
        cleared = self.simulation.restore()
        with self.lock:
            self.last_run_snapshot = None
            if cleared:
                self.needs_restore = False
        return cleared

    def ios_pair(self, serial: str | None = None) -> dict[str, Any]:
        res = pair_ios_device(serial)
        self.refresh_devices_now()
        return res

    def ios_reveal_dev_mode(self, serial: str | None = None) -> dict[str, Any]:
        res = reveal_ios_developer_mode(serial)
        self.refresh_devices_now()
        return res

    def android_setup(self, serial: str | None = None) -> dict[str, Any]:
        res = setup_android_device(serial)
        self.refresh_devices_now()
        return res

    def android_open_dev_options(self, serial: str | None = None) -> dict[str, Any]:
        return open_android_dev_options(serial)

    def shutdown(self) -> bool:
        self._stop_probe.set()
        cleared = True
        if self.needs_restore:
            cleared = self.simulation.restore()
        self.simulation.shutdown()
        return cleared


def create_server(controller: StudioController, port: int = 0) -> ThreadingHTTPServer:
    """Create local HTTP server bound strictly to 127.0.0.1."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, body: bytes, content_type: str, code: int = 200, cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, obj: Any, code: int = 200) -> None:
            self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code)

        def _check_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if not origin:
                return True
            srv_port = self.server.server_port
            return origin in (f"http://127.0.0.1:{srv_port}", f"http://localhost:{srv_port}")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 8 * 1024 * 1024:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send_bytes((WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/styles.css":
                self._send_bytes((WEB_DIR / "styles.css").read_bytes(), "text/css; charset=utf-8")
                return
            if path == "/app.js":
                self._send_bytes((WEB_DIR / "app.js").read_bytes(), "application/javascript; charset=utf-8")
                return
            if path == "/icon.svg":
                self._send_bytes((BASE_DIR / "icon.svg").read_bytes(), "image/svg+xml")
                return
            if path == "/api/state":
                self._send_json(controller.get_state())
                return
            m = _TILE_PATH_RE.match(path)
            if m:
                style, z_s, x_s, y_s = m.groups()
                try:
                    data, ctype = controller.tile_proxy.get_tile(style, int(z_s), int(x_s), int(y_s))
                    self._send_bytes(data, ctype, cache="public, max-age=86400")
                except Exception:
                    self._send_bytes(b"", "text/plain", code=HTTPStatus.BAD_GATEWAY)
                return
            self._send_json({"error": "Not found"}, code=404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_origin():
                self._send_json({"error": "请求来源不允许"}, code=403)
                return
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
                if path == "/api/search":
                    q = str(body.get("query", "")).strip()
                    places = controller.searcher.search(q) if q else []
                    self._send_json({"places": places})
                elif path == "/api/prefs":
                    self._send_json({"prefs": controller.update_prefs(body)})
                elif path == "/api/device/select":
                    info = controller.select_device(str(body.get("platform", "auto")), str(body.get("serial", "")))
                    self._send_json(info)
                elif path == "/api/device/refresh":
                    self._send_json(controller.refresh_devices_now())
                elif path == "/api/ios/pair":
                    self._send_json(controller.ios_pair(body.get("serial")))
                elif path == "/api/ios/reveal_dev_mode":
                    self._send_json(controller.ios_reveal_dev_mode(body.get("serial")))
                elif path == "/api/android/setup":
                    self._send_json(controller.android_setup(body.get("serial")))
                elif path == "/api/android/open_dev_options":
                    self._send_json(controller.android_open_dev_options(body.get("serial")))
                elif path == "/api/heartbeat":
                    controller.touch_heartbeat()
                    self._send_json({"ok": True})
                elif path == "/api/pin/start":
                    self._send_json(controller.start_pin(float(body["lat"]), float(body["lon"]), body.get("name", "地图选点")))
                elif path == "/api/history/delete":
                    self._send_json({"history": controller.delete_history(int(body["index"]))})
                elif path == "/api/route/set":
                    self._send_json(controller.set_route(body.get("waypoints", []), bool(body.get("snap", True))))
                elif path == "/api/route/generate":
                    self._send_json(controller.generate_loop(
                        float(body["lat"]), float(body["lon"]), float(body["distance_m"]), str(body.get("kind", "road"))
                    ))
                elif path == "/api/route/import_gpx":
                    self._send_json(controller.import_gpx(str(body.get("gpx_text", ""))))
                elif path == "/api/route/export_gpx":
                    self._send_json({"filename": "xingtu-run.gpx", "gpx_text": controller.export_gpx()})
                elif path == "/api/run/start":
                    self._send_json(controller.start_run(
                        float(body.get("speed_kmh", 11.0)),
                        str(body.get("loop_mode", "loop")),
                        bool(body.get("natural_variation", True)),
                    ))
                elif path == "/api/run/pause":
                    self._send_json(controller.pause_run())
                elif path == "/api/run/resume":
                    self._send_json(controller.resume_run())
                elif path == "/api/run/options":
                    self._send_json(controller.update_run_options(body))
                elif path == "/api/stop":
                    cleared = controller.stop_simulation()
                    self._send_json({"ok": True, "cleared": cleared})
                else:
                    self._send_json({"error": "Unknown endpoint"}, code=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
