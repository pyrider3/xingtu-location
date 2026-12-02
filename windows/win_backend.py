"""Local HTTP backend and tile proxy shared by the Windows WebView2 / Browser App shell."""

from __future__ import annotations

import io
import json
import os
import re
import sys
import threading
import time
import webbrowser
from collections import OrderedDict
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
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
    connect_android_wifi,
    disconnect_android_wifi,
    enable_android_wifi,
    enable_ios_wifi,
    maybe_prompt_sponsor_after_run,
    open_android_dev_options,
    pair_ios_device,
    probe_devices,
    reveal_ios_developer_mode,
    setup_android_device,
)
from driver_installer import APPLE_STORE_DEVICES_URI, AppleDriverInstaller  # noqa: E402
from geo import AMAP_URL, OSM_URL, SAT_URL, PlaceSearch  # noqa: E402
from routing import (  # noqa: E402
    RoadRouter,
    RouteTrack,
    RunSnapshot,
    export_gpx_text,
    generate_oval_track,
    generate_road_loop,
    parse_gpx_text,
    transport_osrm_profile,
)
from updater import APP_VERSION, GITHUB_REPO, check_for_updates  # noqa: E402

WEB_DIR = BASE_DIR / "windows" / "web"
USER_AGENT = f"XingtuLocationDesktop/{APP_VERSION}"
CACHE_AGE = 7 * 86400
MAX_MEMORY_TILES = 400
RECENT_LIMIT = 10
VALID_MAP_STYLES = ("amap", "amap_dark", "dark", "voyager", "osm", "satellite")

_DARK_Y_LUT = [max(16, min(230, int(235 - (i / 255.0) ** 1.25 * 218))) for i in range(256)]
_DARK_CB_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 + 4))) for i in range(256)]
_DARK_CR_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 - 3))) for i in range(256)]
_TILE_PATH_RE = re.compile(r"^/tiles/(amap|amap_dark|dark|voyager|osm|satellite)/(\d+)/(\d+)/(\d+)\.png$")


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


class TileProxy:
    """Downloads, caches, and tone-grades Amap / OpenStreetMap / Esri satellite tiles."""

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
        is_amap = style in ("amap", "amap_dark")
        disk_ns = "amap" if is_amap else ("satellite" if is_sat else "osm")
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
            template = os.environ.get("XINGTU_TILE_URL") or (
                AMAP_URL if is_amap else (SAT_URL if is_sat else OSM_URL)
            )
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
        if style in ("osm", "amap") or os.environ.get("XINGTU_TILE_URL"):
            return data, "image/png"

        im = Image.open(io.BytesIO(data)).convert("RGB")
        if style in ("dark", "amap_dark"):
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
        self.simulation = LocationSimulation(
            on_run_tick=self._on_run_tick,
            on_auto_finish=self._on_auto_finish,
        )
        self.router = RoadRouter()
        self.searcher = PlaceSearch()

        self.history = self._load_history()
        self.prefs = self._load_prefs()
        self.waypoints: list[tuple[float, float]] = []
        self.route_path: list[tuple[float, float]] = []
        self.route_track = RouteTrack([])
        self.milestones: list[tuple[float, float, str]] = []
        self.last_run_snapshot: RunSnapshot | None = None
        self.pending_sponsor_prompt: dict[str, Any] | None = None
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
        self.update_info: dict[str, Any] | None = None
        self.driver_installer = AppleDriverInstaller(on_done=self._on_driver_install_done)
        self.last_heartbeat = time.monotonic()
        self.client_seen = False
        self.quit_requested = False

        self._stop_probe = threading.Event()
        self._probe_thread = threading.Thread(target=self._probe_loop, daemon=True, name="win-usb-probe")
        self._probe_thread.start()
        threading.Thread(target=self._background_update_check, daemon=True, name="win-update-check").start()

    def _on_driver_install_done(self, _status: dict[str, Any]) -> None:
        self.refresh_devices_now()

    def _on_run_tick(self, snap: RunSnapshot) -> None:
        with self.lock:
            self.last_run_snapshot = snap

    def _record_completed_run(self, snap: RunSnapshot | None, had_sent: bool, auto_finished: bool) -> None:
        if snap is None:
            return
        with self.lock:
            show = maybe_prompt_sponsor_after_run(
                self.prefs,
                had_sent=had_sent,
                covered_distance_m=snap.covered_distance_m,
                elapsed_s=snap.elapsed_s,
                auto_finished=auto_finished,
            )
            self._save_prefs()
            if show:
                self.pending_sponsor_prompt = {
                    "covered_distance_m": float(snap.covered_distance_m),
                    "elapsed_s": float(snap.elapsed_s),
                    "transport_mode": str(snap.transport_mode or self.prefs.get("transport_mode", "run")),
                    "successful_runs": int(self.prefs.get("successful_runs") or 0),
                }

    def _on_auto_finish(self, snap: RunSnapshot, cleared: bool) -> None:
        had_sent = bool(self.simulation.run_had_sent)
        with self.lock:
            self.last_run_snapshot = None
            if cleared:
                self.needs_restore = False
        self._record_completed_run(snap, had_sent=had_sent, auto_finished=True)

    def _background_update_check(self) -> None:
        if self._stop_probe.wait(4.0):
            return
        res = check_for_updates(timeout=6.0)
        with self.lock:
            self.update_info = res

    def check_updates_now(self) -> dict[str, Any]:
        res = check_for_updates(timeout=8.0)
        with self.lock:
            self.update_info = res
        return res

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
            "map_style": "amap_dark",
            "search_provider": "cn",
            "transport_mode": "run",
            "speed_kmh": 11.0,
            "loop_mode": "loop",
            "snap_to_road": False,
            "natural_variation": True,
            "lap_lane_offset": True,
            "occasional_pause": False,
            "target_distance_m": 0.0,
            "target_duration_s": 0.0,
            "auto_restore_on_target": True,
            "follow_runner": True,
            "terms_accepted_version": "",
            "onboarding_done": False,
            "successful_runs": 0,
            "last_sponsor_prompt_ts": 0.0,
            "sponsor_prompt_disabled": False,
        }
        try:
            loaded = json.loads(self.prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key in defaults:
                    if key in loaded:
                        defaults[key] = loaded[key]
        except (OSError, ValueError):
            pass
        if defaults["map_style"] not in VALID_MAP_STYLES:
            defaults["map_style"] = "amap_dark"
        if defaults["search_provider"] not in ("cn", "osm"):
            defaults["search_provider"] = "cn"
        if defaults["transport_mode"] not in ("run", "bike", "drive"):
            defaults["transport_mode"] = "run"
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
            finish_notice = self.simulation.last_finish_notice
            if finish_notice:
                self.simulation.last_finish_notice = ""
            sponsor_prompt = self.pending_sponsor_prompt
            if sponsor_prompt is not None:
                self.pending_sponsor_prompt = None
            return {
                "app_version": APP_VERSION,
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
                "finish_notice": finish_notice,
                "sponsor_prompt": sponsor_prompt,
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
                "update_info": dict(self.update_info) if isinstance(self.update_info, dict) else None,
                "driver_install": self.driver_installer.get_status(),
            }

    def update_prefs(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = (
            "color_scheme",
            "map_style",
            "search_provider",
            "transport_mode",
            "speed_kmh",
            "loop_mode",
            "snap_to_road",
            "natural_variation",
            "lap_lane_offset",
            "occasional_pause",
            "target_distance_m",
            "target_duration_s",
            "auto_restore_on_target",
            "follow_runner",
            "terms_accepted_version",
            "onboarding_done",
            "sponsor_prompt_disabled",
        )
        with self.lock:
            for key in allowed:
                if key in updates:
                    self.prefs[key] = updates[key]
            if self.prefs["map_style"] not in VALID_MAP_STYLES:
                self.prefs["map_style"] = "amap_dark"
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

    def set_route(self, raw_waypoints: list[list[float]], snap: bool, transport_mode: str = "run") -> dict[str, Any]:
        waypoints = [(float(p[0]), float(p[1])) for p in raw_waypoints]
        warn = ""
        snapped = False
        profile = transport_osrm_profile(transport_mode)
        if len(waypoints) >= 2 and snap:
            try:
                path = self.router.snap(waypoints, profile=profile)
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

    def generate_loop(
        self,
        lat: float,
        lon: float,
        distance_m: float,
        kind: str,
        transport_mode: str = "run",
    ) -> dict[str, Any]:
        if kind == "oval":
            oval = generate_oval_track(lat, lon, target_distance_m=distance_m)
            waypoints = oval[::4] + [oval[0]]
            path = oval
            snapped = False
            interval = 200.0
        else:
            profile = transport_osrm_profile(transport_mode)
            waypoints, path, snapped = generate_road_loop(lat, lon, distance_m, self.router, profile=profile)
            interval = 1000.0 if distance_m <= 12000 else 2000.0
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

    def start_run(self, body: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            track = self.route_track
            prefs = dict(self.prefs)
        snap = self.simulation.start_run(
            track=track,
            speed_kmh=float(body.get("speed_kmh", prefs["speed_kmh"])),
            loop_mode=str(body.get("loop_mode", prefs["loop_mode"])),
            natural_variation=bool(body.get("natural_variation", prefs["natural_variation"])),
            transport_mode=str(body.get("transport_mode", prefs["transport_mode"])),
            target_distance_m=float(body.get("target_distance_m", prefs["target_distance_m"]) or 0.0),
            target_duration_s=float(body.get("target_duration_s", prefs["target_duration_s"]) or 0.0),
            auto_restore_on_target=bool(body.get("auto_restore_on_target", prefs["auto_restore_on_target"])),
            lap_lane_offset=bool(body.get("lap_lane_offset", prefs["lap_lane_offset"])),
            occasional_pause=bool(body.get("occasional_pause", prefs["occasional_pause"])),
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
        if "lap_lane_offset" in options:
            self.simulation.set_lap_lane_offset(bool(options["lap_lane_offset"]))
        if "occasional_pause" in options:
            self.simulation.set_occasional_pause(bool(options["occasional_pause"]))
        if "target_distance_m" in options or "target_duration_s" in options:
            self.simulation.set_run_targets(
                float(options["target_distance_m"]) if "target_distance_m" in options else None,
                float(options["target_duration_s"]) if "target_duration_s" in options else None,
            )
        if "auto_restore_on_target" in options:
            self.simulation.set_auto_restore_on_target(bool(options["auto_restore_on_target"]))
        self.update_prefs(options)
        return {"ok": True}

    def stop_simulation(self) -> bool:
        was_running = self.simulation.mode == "running"
        had_sent = bool(self.simulation.run_had_sent)
        snap = self.simulation.run_snapshot or self.last_run_snapshot
        cleared = self.simulation.restore()
        with self.lock:
            self.last_run_snapshot = None
            if cleared:
                self.needs_restore = False
        if was_running:
            self._record_completed_run(snap, had_sent=had_sent, auto_finished=False)
        return cleared

    def ios_pair(self, serial: str | None = None) -> dict[str, Any]:
        res = pair_ios_device(serial)
        self.refresh_devices_now()
        return res

    def ios_reveal_dev_mode(self, serial: str | None = None) -> dict[str, Any]:
        res = reveal_ios_developer_mode(serial)
        self.refresh_devices_now()
        return res

    def ios_enable_wifi(self, serial: str | None = None) -> dict[str, Any]:
        res = enable_ios_wifi(serial)
        self.refresh_devices_now()
        return res

    def android_setup(self, serial: str | None = None) -> dict[str, Any]:
        res = setup_android_device(serial)
        self.refresh_devices_now()
        return res

    def android_open_dev_options(self, serial: str | None = None) -> dict[str, Any]:
        return open_android_dev_options(serial)

    def android_enable_wifi(self, serial: str | None = None) -> dict[str, Any]:
        res = enable_android_wifi(serial)
        self.refresh_devices_now()
        return res

    def android_connect_wifi(self, address: str, pair_code: str = "") -> dict[str, Any]:
        res = connect_android_wifi(address, pair_code)
        self.refresh_devices_now()
        return res

    def android_disconnect_wifi(self, address: str = "") -> dict[str, Any]:
        res = disconnect_android_wifi(address)
        self.refresh_devices_now()
        return res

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
            if path == "/sponsor-qr.jpg":
                qr_path = BASE_DIR / "sponsor-qr.jpg"
                if qr_path.is_file():
                    self._send_bytes(qr_path.read_bytes(), "image/jpeg", cache="public, max-age=86400")
                else:
                    self._send_json({"error": "Not found"}, code=404)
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
                    prov = str(body.get("provider", controller.prefs.get("search_provider", "cn")))
                    places = controller.searcher.search(q, provider=prov) if q else []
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
                elif path == "/api/ios/enable_wifi":
                    self._send_json(controller.ios_enable_wifi(body.get("serial")))
                elif path == "/api/android/setup":
                    self._send_json(controller.android_setup(body.get("serial")))
                elif path == "/api/android/open_dev_options":
                    self._send_json(controller.android_open_dev_options(body.get("serial")))
                elif path == "/api/android/enable_wifi":
                    self._send_json(controller.android_enable_wifi(body.get("serial")))
                elif path == "/api/android/connect_wifi":
                    self._send_json(controller.android_connect_wifi(
                        str(body.get("address", "")), str(body.get("pair_code", ""))
                    ))
                elif path == "/api/android/disconnect_wifi":
                    self._send_json(controller.android_disconnect_wifi(str(body.get("address", ""))))
                elif path == "/api/update/check":
                    self._send_json(controller.check_updates_now())
                elif path == "/api/driver/install_apple":
                    self._send_json(controller.driver_installer.start())
                elif path == "/api/driver/cancel":
                    self._send_json(controller.driver_installer.cancel())
                elif path == "/api/driver/open_store":
                    if sys.platform == "win32":
                        try:
                            os.startfile(APPLE_STORE_DEVICES_URI)  # type: ignore[attr-defined]
                        except OSError:
                            webbrowser.open("https://apps.microsoft.com/detail/9NP83LWLPZ9K")
                    else:
                        webbrowser.open("https://apps.microsoft.com/detail/9NP83LWLPZ9K")
                    self._send_json({"ok": True})
                elif path == "/api/open_url":
                    target_url = str(body.get("url", "")).strip()
                    if target_url.startswith(f"https://github.com/{GITHUB_REPO}"):
                        webbrowser.open(target_url)
                        self._send_json({"ok": True})
                    else:
                        self._send_json({"error": "链接不在允许范围内"}, code=400)
                elif path == "/api/heartbeat":
                    controller.touch_heartbeat()
                    self._send_json({"ok": True})
                elif path == "/api/quit":
                    controller.quit_requested = True
                    self._send_json({"ok": True})
                elif path == "/api/pin/start":
                    self._send_json(controller.start_pin(float(body["lat"]), float(body["lon"]), body.get("name", "地图选点")))
                elif path == "/api/history/delete":
                    self._send_json({"history": controller.delete_history(int(body["index"]))})
                elif path == "/api/route/set":
                    self._send_json(controller.set_route(
                        body.get("waypoints", []),
                        bool(body.get("snap", False)),
                        str(body.get("transport_mode", controller.prefs.get("transport_mode", "run"))),
                    ))
                elif path == "/api/route/generate":
                    self._send_json(controller.generate_loop(
                        float(body["lat"]),
                        float(body["lon"]),
                        float(body["distance_m"]),
                        str(body.get("kind", "road")),
                        str(body.get("transport_mode", controller.prefs.get("transport_mode", "run"))),
                    ))
                elif path == "/api/route/import_gpx":
                    self._send_json(controller.import_gpx(str(body.get("gpx_text", ""))))
                elif path == "/api/route/export_gpx":
                    self._send_json({"filename": "xingtu-run.gpx", "gpx_text": controller.export_gpx()})
                elif path == "/api/run/start":
                    self._send_json(controller.start_run(body))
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
