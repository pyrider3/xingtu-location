"""GTK 4 hardware-friendly Cairo map surface with multi-style tiles, route editing, and 60fps runner animation."""

from __future__ import annotations

import hashlib
import io
import math
import os
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

import cairo
import gi
from PIL import Image, ImageEnhance

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo

from geo import AMAP_URL, OSM_URL, SAT_URL, gcj02_to_wgs84, is_gcj_style, wgs84_to_gcj02
from routing import haversine_distance

USER_AGENT = "XingtuLocationDesktop/4.1"
TILE_SIZE = 256
CACHE_AGE = 7 * 86400
MAX_WORKERS = 6
MAX_MEMORY_TILES = 360

MAP_STYLES: dict[str, dict[str, str]] = {
    "amap": {
        "label": "高德",
        "url": AMAP_URL,
        "transform": "none",
        "credit": "© 高德地图 AutoNavi (GCJ-02 自动纠偏)",
        "credit_url": "https://www.amap.com",
        "bg": "#eef1f4",
    },
    "amap_dark": {
        "label": "高德暗夜",
        "url": AMAP_URL,
        "transform": "dark",
        "credit": "© 高德地图 AutoNavi · 暗夜 (GCJ-02 自动纠偏)",
        "credit_url": "https://www.amap.com",
        "bg": "#12161d",
    },
    "dark": {
        "label": "暗夜",
        "url": OSM_URL,
        "transform": "dark",
        "credit": "© OpenStreetMap contributors",
        "credit_url": "https://www.openstreetmap.org/copyright",
        "bg": "#12161d",
    },
    "voyager": {
        "label": "极简",
        "url": OSM_URL,
        "transform": "minimal",
        "credit": "© OpenStreetMap contributors",
        "credit_url": "https://www.openstreetmap.org/copyright",
        "bg": "#eef1f4",
    },
    "osm": {
        "label": "标准",
        "url": OSM_URL,
        "transform": "none",
        "credit": "© OpenStreetMap contributors",
        "credit_url": "https://www.openstreetmap.org/copyright",
        "bg": "#eae6de",
    },
    "satellite": {
        "label": "卫星",
        "url": SAT_URL,
        "transform": "none",
        "credit": "Tiles © Esri",
        "credit_url": "https://www.esri.com",
        "bg": "#0e151a",
    },
}

_DARK_Y_LUT = [max(16, min(230, int(235 - (i / 255.0) ** 1.25 * 218))) for i in range(256)]
_DARK_CB_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 + 4))) for i in range(256)]
_DARK_CR_LUT = [max(0, min(255, int(128 + (i - 128) * 0.72 - 3))) for i in range(256)]

CUSTOM_TILE_URL = os.environ.get("XINGTU_TILE_URL")


def project(latitude: float, longitude: float, zoom: float) -> tuple[float, float]:
    world = TILE_SIZE * (2.0 ** zoom)
    latitude = max(-85.05112878, min(85.05112878, latitude))
    x = ((longitude + 180.0) / 360.0) * world
    y = (1.0 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2.0 * world
    return x, y


def unproject(x: float, y: float, zoom: float) -> tuple[float, float]:
    world = TILE_SIZE * (2.0 ** zoom)
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / world))))
    lon = (x / world * 360.0) % 360.0 - 180.0
    return max(-85.0511, min(85.0511, lat)), lon


def _transform_tile_bytes(data: bytes, transform: str) -> bytes:
    if transform == "none" or CUSTOM_TILE_URL:
        return data
    im = Image.open(io.BytesIO(data)).convert("RGB")
    if transform == "dark":
        y, cb, cr = im.convert("YCbCr").split()
        out = Image.merge(
            "YCbCr",
            (y.point(_DARK_Y_LUT), cb.point(_DARK_CB_LUT), cr.point(_DARK_CR_LUT)),
        ).convert("RGB")
    elif transform == "minimal":
        out = ImageEnhance.Color(im).enhance(0.42)
        out = ImageEnhance.Brightness(out).enhance(1.04)
    else:
        return data
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def decode_tile(data: bytes, transform: str = "none") -> GdkPixbuf.Pixbuf:
    rendered = _transform_tile_bytes(data, transform)
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(rendered)
    finally:
        loader.close()
    pixbuf = loader.get_pixbuf()
    if pixbuf is None:
        raise ValueError("Empty tile pixbuf")
    return pixbuf


def load_tile(
    key: tuple[str, int, int, int],
    url_template: str,
    cache_dir: Path,
    transform: str = "none",
) -> GdkPixbuf.Pixbuf | None:
    _style, zoom, x, y = key
    path = cache_dir / str(zoom) / str(x) / f"{y}.tile"
    legacy_png = cache_dir / str(zoom) / str(x) / f"{y}.png"

    previous = None
    for candidate in (path, legacy_png):
        try:
            previous = decode_tile(candidate.read_bytes(), transform)
            if time.time() - candidate.stat().st_mtime < CACHE_AGE:
                return previous
            break
        except (OSError, GLib.Error, ValueError):
            continue

    url = url_template.format(z=zoom, x=x, y=y)
    try:
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=8) as response:
            data = response.read(2 * 1024 * 1024)
        image = decode_tile(data, transform)
    except (OSError, GLib.Error, ValueError):
        return previous

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_bytes(data)
        temp.replace(path)
    except OSError:
        pass
    return image


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _hex_rgb(hex_color: str) -> tuple[float, float, float]:
    value = hex_color.lstrip("#")
    return tuple(int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


class MapView(Gtk.DrawingArea):
    """Interactive map canvas supporting pin selection, route drawing/dragging, and live runner HUD."""

    def __init__(
        self,
        on_pick: Callable[[float, float], None],
        on_tile_state: Callable[[str], None],
        on_waypoint_add: Callable[[float, float], None] | None = None,
        on_waypoint_drag: Callable[[int, float, float, bool], None] | None = None,
        on_waypoint_remove: Callable[[int], None] | None = None,
        style: str = "amap_dark",
    ):
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_draw_func(self._draw)

        self.on_pick = on_pick
        self.on_tile_state = on_tile_state
        self.on_waypoint_add = on_waypoint_add
        self.on_waypoint_drag = on_waypoint_drag
        self.on_waypoint_remove = on_waypoint_remove

        self.style = style if style in MAP_STYLES else "amap_dark"
        self.mode = "pin"  # "pin" | "run"
        self.route_editable = True
        self.zoom = 13
        # Default center: Taiyuan (from user's recent location) or sensible fallback
        init_lat, init_lon = self._to_display(37.86999, 112.54371)
        self.x, self.y = project(init_lat, init_lon, self.zoom)

        self.marker: tuple[float, float] | None = None
        self.pin_pulsing = False

        # Running route & live runner state
        self.waypoints: list[tuple[float, float]] = []
        self.route_path: list[tuple[float, float]] = []
        self.completed_path: list[tuple[float, float]] = []
        self.remaining_path: list[tuple[float, float]] = []
        self.milestones: list[tuple[float, float, str]] = []
        self.runner_active = False
        self.runner_paused = False
        self.runner_target: tuple[float, float, float] | None = None  # (lat, lon, bearing)
        self.runner_display: tuple[float, float, float] | None = None
        self._runner_prev: tuple[float, float, float] | None = None
        self._runner_anim_start = 0.0
        self._runner_anim_duration = 0.9

        # Camera smooth fly animation
        self._fly_from: tuple[float, float, int] | None = None
        self._fly_to: tuple[float, float, int] | None = None
        self._fly_start = 0.0
        self._fly_duration = 0.36

        # Drag / pointer / hover state
        self._drag_mode: str | None = None  # "pan" | "waypoint"
        self._drag_origin_x = 0.0
        self._drag_origin_y = 0.0
        self._drag_start_map_x = 0.0
        self._drag_start_map_y = 0.0
        self._drag_moved = False
        self._drag_wp_idx = -1
        self._hover_wp_idx = -1
        self._cursor_x = 0.0
        self._cursor_y = 0.0

        # Tile cache & loading
        self.tiles: OrderedDict[tuple[str, int, int, int], GdkPixbuf.Pixbuf] = OrderedDict()
        self.loading: set[tuple[str, int, int, int]] = set()
        self.failed: dict[tuple[str, int, int, int], float] = {}
        self.pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="map-tile")
        self.closed = False
        self.tile_state = None
        self.retry_timer = 0
        self.cache_root = Path(GLib.get_user_cache_dir()) / "xingtu-location" / "tiles"

        self._setup_controllers()
        self._tick_id = self.add_tick_callback(self._on_tick)

    def _setup_controllers(self) -> None:
        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        right_click = Gtk.GestureClick()
        right_click.set_button(3)
        right_click.connect("pressed", self._on_right_click)
        self.add_controller(right_click)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def _to_display(self, lat: float, lon: float) -> tuple[float, float]:
        if is_gcj_style(self.style):
            return wgs84_to_gcj02(lat, lon)
        return lat, lon

    def _from_display(self, lat: float, lon: float) -> tuple[float, float]:
        if is_gcj_style(self.style):
            return gcj02_to_wgs84(lat, lon)
        return lat, lon

    def get_center_wgs84(self) -> tuple[float, float]:
        d_lat, d_lon = unproject(self.x, self.y, self.zoom)
        return self._from_display(d_lat, d_lon)

    def _style_url(self, style: str) -> str:
        if CUSTOM_TILE_URL:
            return CUSTOM_TILE_URL
        return MAP_STYLES.get(style, MAP_STYLES["amap_dark"])["url"]

    def _style_cache_dir(self, style: str) -> Path:
        if CUSTOM_TILE_URL:
            ns = hashlib.sha256(CUSTOM_TILE_URL.encode()).hexdigest()[:16]
            return self.cache_root / ns
        if style in ("osm", "dark", "voyager"):
            return self.cache_root / "osm"
        if style in ("amap", "amap_dark"):
            return self.cache_root / "amap"
        return self.cache_root / style

    def set_style(self, style: str) -> None:
        if style not in MAP_STYLES or style == self.style:
            return
        prev_gcj = is_gcj_style(self.style)
        next_gcj = is_gcj_style(style)
        if prev_gcj != next_gcj:
            c_lat, c_lon = self.get_center_wgs84()
            self.style = style
            d_lat, d_lon = self._to_display(c_lat, c_lon)
            self.x, self.y = project(d_lat, d_lon, self.zoom)
            self._normalize()
            self._fly_to = None
        else:
            self.style = style
        self.failed.clear()
        self.tile_state = None
        self.queue_draw()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._hover_wp_idx = -1
        self.queue_draw()

    def set_route_editable(self, editable: bool) -> None:
        self.route_editable = editable
        if not editable:
            self._hover_wp_idx = -1
        self.queue_draw()

    def set_pin_pulsing(self, pulsing: bool) -> None:
        self.pin_pulsing = pulsing
        self.queue_draw()

    def set_marker(self, latitude: float, longitude: float) -> None:
        self.marker = (latitude, longitude)
        self.queue_draw()

    def set_route(
        self,
        waypoints: list[tuple[float, float]],
        route_path: list[tuple[float, float]],
        milestones: list[tuple[float, float, str]] | None = None,
    ) -> None:
        self.waypoints = list(waypoints)
        self.route_path = list(route_path)
        self.milestones = list(milestones or [])
        if not self.runner_active:
            self.completed_path = []
            self.remaining_path = []
        self.queue_draw()

    def set_runner_state(
        self,
        active: bool,
        paused: bool = False,
        lat: float | None = None,
        lon: float | None = None,
        bearing: float = 0.0,
        completed_path: list[tuple[float, float]] | None = None,
        remaining_path: list[tuple[float, float]] | None = None,
    ) -> None:
        self.runner_active = active
        self.runner_paused = paused
        if completed_path is not None:
            self.completed_path = list(completed_path)
        if remaining_path is not None:
            self.remaining_path = list(remaining_path)
        if not active or lat is None or lon is None:
            self.runner_target = None
            self.runner_display = None
            self._runner_prev = None
            if not active:
                self.completed_path = []
                self.remaining_path = []
        else:
            now = time.monotonic()
            if self.runner_display is None:
                self.runner_display = (lat, lon, bearing)
                self._runner_prev = (lat, lon, bearing)
            else:
                self._runner_prev = self.runner_display
            self.runner_target = (lat, lon, bearing)
            self._runner_anim_start = now
        self.queue_draw()

    def center_on(
        self,
        latitude: float,
        longitude: float,
        zoom: int | None = None,
        animate: bool = True,
        left_inset: float = 0.0,
    ) -> None:
        old_zoom = self.zoom
        target_zoom = old_zoom if zoom is None else max(2, min(19, int(zoom)))
        d_lat, d_lon = self._to_display(latitude, longitude)
        tx, ty = project(d_lat, d_lon, target_zoom)
        tx -= left_inset / 2.0
        if not animate or abs(target_zoom - old_zoom) > 4:
            self.zoom = target_zoom
            self.x, self.y = tx, ty
            self._normalize()
            self._fly_to = None
            self.queue_draw()
            return

        if target_zoom != old_zoom:
            scale = 2.0 ** (target_zoom - old_zoom)
            self.x *= scale
            self.y *= scale
            self.zoom = target_zoom
            self._normalize()

        # Handle world wrap shortest horizontal pan
        world = TILE_SIZE * (2.0 ** target_zoom)
        dx = ((tx - self.x + world / 2.0) % world) - world / 2.0
        self._fly_from = (self.x, self.y, target_zoom)
        self._fly_to = (self.x + dx, ty, target_zoom)
        self._fly_start = time.monotonic()
        self.queue_draw()

    def fit_points(self, points: list[tuple[float, float]], left_inset: float = 0.0) -> None:
        if not points:
            return
        if len(points) == 1:
            self.center_on(points[0][0], points[0][1], zoom=15, animate=True, left_inset=left_inset)
            return
        disp = [self._to_display(p[0], p[1]) for p in points]
        lats = [p[0] for p in disp]
        lons = [p[1] for p in disp]
        min_lat, max_lat = min(lats), max(lats)
        min_lon, max_lon = min(lons), max(lons)
        center_lat = (min_lat + max_lat) / 2.0
        center_lon = (min_lon + max_lon) / 2.0

        width = max(320, self.get_allocated_width() - left_inset - 80)
        height = max(240, self.get_allocated_height() - 160)
        best_zoom = 14
        for z in range(17, 3, -1):
            x1, y1 = project(max_lat, min_lon, z)
            x2, y2 = project(min_lat, max_lon, z)
            if abs(x2 - x1) <= width * 0.78 and abs(y2 - y1) <= height * 0.78:
                best_zoom = z
                break
        self.zoom = best_zoom
        tx, ty = project(center_lat, center_lon, best_zoom)
        self.x, self.y = tx - left_inset / 2.0, ty
        self._normalize()
        self._fly_to = None
        self.queue_draw()

    def change_zoom(self, amount: int, px: float | None = None, py: float | None = None) -> None:
        self._fly_to = None
        new_zoom = min(19, max(2, self.zoom + amount))
        if new_zoom == self.zoom:
            return
        w = max(1, self.get_allocated_width())
        h = max(1, self.get_allocated_height())
        dx = 0.0 if px is None else px - w / 2.0
        dy = 0.0 if py is None else py - h / 2.0
        factor = 2.0 ** (new_zoom - self.zoom)
        self.x = (self.x + dx) * factor - dx
        self.y = (self.y + dy) * factor - dy
        self.zoom = new_zoom
        self._normalize()
        self.queue_draw()

    def close(self) -> None:
        self.closed = True
        if self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        if self.retry_timer:
            GLib.source_remove(self.retry_timer)
            self.retry_timer = 0
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _normalize(self) -> None:
        world = TILE_SIZE * (2.0 ** self.zoom)
        self.x %= world
        self.y = max(0.0, min(world, self.y))

    def _geo_to_screen(self, lat: float, lon: float) -> tuple[float, float]:
        w = self.get_allocated_width()
        h = self.get_allocated_height()
        d_lat, d_lon = self._to_display(lat, lon)
        px, py = project(d_lat, d_lon, self.zoom)
        world = TILE_SIZE * (2.0 ** self.zoom)
        sx = w / 2.0 + ((px - self.x + world / 2.0) % world - world / 2.0)
        sy = h / 2.0 + (py - self.y)
        return sx, sy

    def _screen_to_geo(self, sx: float, sy: float) -> tuple[float, float] | None:
        w = self.get_allocated_width()
        h = self.get_allocated_height()
        wx = self.x + (sx - w / 2.0)
        wy = self.y + (sy - h / 2.0)
        world = TILE_SIZE * (2.0 ** self.zoom)
        if not (0.0 <= wy <= world):
            return None
        d_lat, d_lon = unproject(wx, wy, self.zoom)
        return self._from_display(d_lat, d_lon)

    def _hit_waypoint(self, sx: float, sy: float, radius: float = 15.0) -> int:
        if self.mode != "run" or not self.waypoints:
            return -1
        best_idx = -1
        best_dist = radius
        for i, (lat, lon) in enumerate(self.waypoints):
            wx, wy = self._geo_to_screen(lat, lon)
            d = math.hypot(sx - wx, sy - wy)
            if d <= best_dist:
                best_dist = d
                best_idx = i
        return best_idx

    def _on_motion(self, _ctrl, x: float, y: float) -> None:
        self._cursor_x, self._cursor_y = x, y
        if self._drag_mode is not None:
            return
        hit = self._hit_waypoint(x, y) if self.route_editable else -1
        if hit != self._hover_wp_idx:
            self._hover_wp_idx = hit
            self.set_cursor_from_name("grab" if hit >= 0 else None)
            self.queue_draw()

    def _on_drag_begin(self, _ctrl, start_x: float, start_y: float) -> None:
        self.grab_focus()
        self._fly_to = None
        self._drag_origin_x = start_x
        self._drag_origin_y = start_y
        self._drag_start_map_x = self.x
        self._drag_start_map_y = self.y
        self._drag_moved = False

        hit = self._hit_waypoint(start_x, start_y) if self.route_editable else -1
        if hit >= 0:
            self._drag_mode = "waypoint"
            self._drag_wp_idx = hit
            self.set_cursor_from_name("grabbing")
        else:
            self._drag_mode = "pan"
            self._drag_wp_idx = -1
            self.set_cursor_from_name("grabbing")

    def _on_drag_update(self, _ctrl, offset_x: float, offset_y: float) -> None:
        if self._drag_mode is None:
            return
        if math.hypot(offset_x, offset_y) >= 4.0:
            self._drag_moved = True
        if not self._drag_moved:
            return
        if self._drag_mode == "pan":
            self.x = self._drag_start_map_x - offset_x
            self.y = self._drag_start_map_y - offset_y
            self._normalize()
            self.queue_draw()
        elif self._drag_mode == "waypoint" and self.on_waypoint_drag is not None:
            pt = self._screen_to_geo(self._drag_origin_x + offset_x, self._drag_origin_y + offset_y)
            if pt is not None:
                self.on_waypoint_drag(self._drag_wp_idx, pt[0], pt[1], False)

    def _on_drag_end(self, _ctrl, offset_x: float, offset_y: float) -> None:
        mode = self._drag_mode
        wp_idx = self._drag_wp_idx
        moved = self._drag_moved
        self._drag_mode = None
        self._drag_wp_idx = -1
        self.set_cursor_from_name("grab" if self._hover_wp_idx >= 0 else None)

        if mode == "waypoint" and moved and self.on_waypoint_drag is not None:
            pt = self._screen_to_geo(self._drag_origin_x + offset_x, self._drag_origin_y + offset_y)
            if pt is not None:
                self.on_waypoint_drag(wp_idx, pt[0], pt[1], True)
            return

        if not moved:
            pt = self._screen_to_geo(self._drag_origin_x, self._drag_origin_y)
            if pt is None:
                return
            if self.mode == "run" and self.route_editable and self.on_waypoint_add is not None:
                self.on_waypoint_add(pt[0], pt[1])
            elif self.mode == "pin":
                self.on_pick(pt[0], pt[1])

    def _on_right_click(self, _ctrl, _n_press: int, x: float, y: float) -> None:
        if self.mode == "run" and self.route_editable and self.on_waypoint_remove is not None:
            hit = self._hit_waypoint(x, y, radius=18.0)
            if hit >= 0:
                self.on_waypoint_remove(hit)

    def _on_scroll(self, _ctrl, _dx: float, dy: float) -> bool:
        if dy == 0:
            return False
        delta = 1 if dy < 0 else -1
        self.change_zoom(delta, self._cursor_x or None, self._cursor_y or None)
        return True

    def _on_key(self, _ctrl, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        step = {
            Gdk.KEY_Left: (-96, 0),
            Gdk.KEY_Right: (96, 0),
            Gdk.KEY_Up: (0, -96),
            Gdk.KEY_Down: (0, 96),
        }.get(keyval)
        if step:
            self._fly_to = None
            self.x += step[0]
            self.y += step[1]
            self._normalize()
            self.queue_draw()
            return True
        if keyval in (Gdk.KEY_plus, Gdk.KEY_equal):
            self.change_zoom(1)
            return True
        if keyval == Gdk.KEY_minus:
            self.change_zoom(-1)
            return True
        return False

    def _on_tick(self, _widget, _frame_clock) -> bool:
        if self.closed:
            return GLib.SOURCE_REMOVE
        now = time.monotonic()
        needs_redraw = False

        if self._fly_to is not None and self._fly_from is not None:
            t = min(1.0, (now - self._fly_start) / self._fly_duration)
            eased = 1.0 - (1.0 - t) ** 3
            fx, fy, _ = self._fly_from
            tx, ty, tz = self._fly_to
            self.zoom = tz
            self.x = fx + (tx - fx) * eased
            self.y = fy + (ty - fy) * eased
            self._normalize()
            if t >= 1.0:
                self._fly_to = None
            needs_redraw = True

        if self.runner_active and self.runner_target is not None:
            if not self.runner_paused and self._runner_prev is not None:
                t = min(1.0, (now - self._runner_anim_start) / self._runner_anim_duration)
                lat0, lon0, b0 = self._runner_prev
                lat1, lon1, b1 = self.runner_target
                # Shortest angular interpolation for bearing
                diff = ((b1 - b0 + 540.0) % 360.0) - 180.0
                b = (b0 + diff * t) % 360.0
                self.runner_display = (lat0 + (lat1 - lat0) * t, lon0 + (lon1 - lon0) * t, b)
            needs_redraw = True

        if self.pin_pulsing and self.mode == "pin" and self.marker is not None:
            needs_redraw = True

        if needs_redraw:
            self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _fetch(self, key: tuple[str, int, int, int]) -> None:
        style = key[0]
        url_template = self._style_url(style)
        cache_dir = self._style_cache_dir(style)
        transform = MAP_STYLES.get(style, MAP_STYLES["dark"]).get("transform", "none")
        self.loading.add(key)
        fut = self.pool.submit(load_tile, key, url_template, cache_dir, transform)
        fut.add_done_callback(lambda f: GLib.idle_add(self._loaded, key, f))

    def _loaded(self, key: tuple[str, int, int, int], future) -> bool:
        self.loading.discard(key)
        if self.closed:
            return GLib.SOURCE_REMOVE
        try:
            tile = future.result()
        except Exception:
            tile = None
        if tile is None:
            self.failed[key] = time.monotonic() + 18.0
        else:
            self.tiles[key] = tile
            if len(self.tiles) > MAX_MEMORY_TILES:
                self.tiles.popitem(last=False)
        self.queue_draw()
        return GLib.SOURCE_REMOVE

    def _retry(self) -> bool:
        self.retry_timer = 0
        self.queue_draw()
        return GLib.SOURCE_REMOVE

    def _draw_fallback_tile(self, cr: cairo.Context, style: str, zoom: int, tx: int, ty: int, x: float, y: float) -> bool:
        # Try upscaling a cached parent tile (up to 2 zoom levels up) so zoom feels instant.
        for dz in (1, 2):
            pz = zoom - dz
            if pz < 2:
                break
            scale = 1 << dz
            pkey = (style, pz, tx >> dz, ty >> dz)
            parent = self.tiles.get(pkey)
            if parent is not None:
                src_size = TILE_SIZE / scale
                sx = (tx % scale) * src_size
                sy = (ty % scale) * src_size
                cr.save()
                cr.rectangle(x, y, TILE_SIZE, TILE_SIZE)
                cr.clip()
                cr.translate(x, y)
                cr.scale(scale, scale)
                Gdk.cairo_set_source_pixbuf(cr, parent, -sx, -sy)
                cr.paint()
                cr.restore()
                return True
        return False

    def _draw(self, _area, cr: cairo.Context, width: int, height: int) -> None:
        style_meta = MAP_STYLES.get(self.style, MAP_STYLES["dark"])
        bg_r, bg_g, bg_b = _hex_rgb(style_meta["bg"])
        cr.set_source_rgb(bg_r, bg_g, bg_b)
        cr.paint()
        if self.closed or width <= 0 or height <= 0:
            return

        origin_x = self.x - width / 2.0
        origin_y = self.y - height / 2.0
        columns = 1 << self.zoom
        visible = 0
        waiting: list[tuple[float, tuple[str, int, int, int]]] = []
        retry_at = float("inf")
        now = time.monotonic()
        self.failed = {k: u for k, u in self.failed.items() if u > now}

        y_start = max(0, math.floor(origin_y / TILE_SIZE))
        y_end = min(columns, math.ceil((origin_y + height) / TILE_SIZE))
        x_start = math.floor(origin_x / TILE_SIZE)
        x_end = math.ceil((origin_x + width) / TILE_SIZE)

        for tile_y in range(y_start, y_end):
            for tile_x in range(x_start, x_end):
                wrapped_x = tile_x % columns
                key = (self.style, self.zoom, wrapped_x, tile_y)
                x = round(tile_x * TILE_SIZE - origin_x)
                y = round(tile_y * TILE_SIZE - origin_y)
                if key in self.tiles:
                    Gdk.cairo_set_source_pixbuf(cr, self.tiles[key], x, y)
                    cr.rectangle(x, y, TILE_SIZE, TILE_SIZE)
                    cr.fill()
                    self.tiles.move_to_end(key)
                    visible += 1
                else:
                    if self._draw_fallback_tile(cr, self.style, self.zoom, wrapped_x, tile_y, x, y):
                        visible += 1
                    if key in self.failed:
                        retry_at = min(retry_at, self.failed[key])
                    elif key not in self.loading:
                        dist = (x + TILE_SIZE / 2 - width / 2) ** 2 + (y + TILE_SIZE / 2 - height / 2) ** 2
                        waiting.append((dist, key))

        for _, key in sorted(waiting):
            if len(self.loading) >= MAX_WORKERS:
                break
            if key not in self.loading:
                self._fetch(key)

        has_failed = math.isfinite(retry_at)
        if has_failed and not self.retry_timer:
            self.retry_timer = GLib.timeout_add(math.ceil((retry_at - now) * 1000) + 1, self._retry)
        state = "" if visible else ("地图加载失败，正在重试…" if has_failed else "正在加载地图瓦片…")
        if state != self.tile_state:
            self.tile_state = state
            GLib.idle_add(self.on_tile_state, state)

        # Draw routes, waypoints, runner or static pin
        if self.mode == "run":
            self._draw_route(cr)
        elif self.marker is not None:
            self._draw_pin(cr, *self.marker, now)

        self._draw_scale_bar(cr, width, height)

    def _draw_pin(self, cr: cairo.Context, lat: float, lon: float, now: float) -> None:
        sx, sy = self._geo_to_screen(lat, lon)
        cr.new_path()
        if self.pin_pulsing:
            pulse = (now * 0.9) % 1.0
            radius = 12.0 + pulse * 26.0
            alpha = 0.42 * (1.0 - pulse)
            cr.arc(sx, sy, radius, 0, math.tau)
            cr.set_source_rgba(0.06, 0.73, 0.51, alpha)
            cr.fill()

        # Soft halo
        cr.new_path()
        cr.arc(sx, sy, 18, 0, math.tau)
        cr.set_source_rgba(0.06, 0.73, 0.51, 0.22)
        cr.fill()

        # Main pin dot
        cr.new_path()
        cr.arc(sx, sy, 9.5, 0, math.tau)
        cr.set_source_rgb(0.06, 0.73, 0.51)
        cr.fill_preserve()
        cr.set_line_width(3.0)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.stroke()

        cr.new_path()
        cr.arc(sx, sy, 3.2, 0, math.tau)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.fill()

    def _stroke_polyline(self, cr: cairo.Context, pts: list[tuple[float, float]]) -> None:
        if len(pts) < 2:
            return
        cr.new_path()
        for idx, (lat, lon) in enumerate(pts):
            sx, sy = self._geo_to_screen(lat, lon)
            if idx == 0:
                cr.move_to(sx, sy)
            else:
                cr.line_to(sx, sy)

    def _draw_route(self, cr: cairo.Context) -> None:
        is_dark_map = self.style in ("dark", "amap_dark", "satellite")
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

        if self.runner_active and (self.completed_path or self.remaining_path):
            # Remaining route (subtle dashed)
            if len(self.remaining_path) >= 2:
                self._stroke_polyline(cr, self.remaining_path)
                cr.set_line_width(6.5)
                cr.set_source_rgba(0.04, 0.08, 0.12, 0.35)
                cr.stroke_preserve()
                cr.set_dash([8.0, 7.0])
                cr.set_line_width(3.8)
                cr.set_source_rgba(0.56, 0.66, 0.78, 0.85 if is_dark_map else 0.72)
                cr.stroke()
                cr.set_dash([])

            # Completed route (glowing emerald-cyan)
            if len(self.completed_path) >= 2:
                self._stroke_polyline(cr, self.completed_path)
                cr.set_line_width(11.0)
                cr.set_source_rgba(0.06, 0.78, 0.58, 0.25)
                cr.stroke_preserve()
                cr.set_line_width(4.8)
                cr.set_source_rgb(0.08, 0.83, 0.62)
                cr.stroke()
        elif len(self.route_path) >= 2:
            # Planned route
            self._stroke_polyline(cr, self.route_path)
            cr.set_line_width(11.0)
            cr.set_source_rgba(0.06, 0.73, 0.51, 0.22)
            cr.stroke_preserve()
            cr.set_line_width(7.0)
            cr.set_source_rgba(0.03, 0.14, 0.11, 0.45)
            cr.stroke_preserve()
            cr.set_line_width(4.2)
            cr.set_source_rgb(0.09, 0.78, 0.56)
            cr.stroke()
            self._draw_route_arrows(cr, self.route_path)

        # Milestone distance pills (1km, 2km...), avoiding screen-space overlap
        drawn_milestones: list[tuple[float, float]] = []
        for lat, lon, label in self.milestones:
            sx, sy = self._geo_to_screen(lat, lon)
            if any(math.hypot(sx - px, sy - py) < 40.0 for px, py in drawn_milestones):
                continue
            drawn_milestones.append((sx, sy))
            self._draw_pill_label(cr, sx, sy, label, is_dark_map)

        # Waypoint handles
        total_wp = len(self.waypoints)
        is_closed = (
            total_wp >= 3
            and haversine_distance(*self.waypoints[0], *self.waypoints[-1]) < 8.0
        )
        for idx, (lat, lon) in enumerate(self.waypoints):
            if is_closed and idx == total_wp - 1:
                continue  # Start and End coincide on closed loop
            sx, sy = self._geo_to_screen(lat, lon)
            hovered = idx == self._hover_wp_idx
            if idx == 0:
                self._draw_badge(cr, sx, sy, "起", (0.06, 0.73, 0.51), hovered)
            elif idx == total_wp - 1 and not is_closed:
                self._draw_badge(cr, sx, sy, "终", (0.94, 0.39, 0.28), hovered)
            else:
                r = 7.5 if hovered else 5.5
                if hovered:
                    cr.new_path()
                    cr.arc(sx, sy, 13, 0, math.tau)
                    cr.set_source_rgba(0.06, 0.73, 0.51, 0.28)
                    cr.fill()
                cr.new_path()
                cr.arc(sx, sy, r, 0, math.tau)
                cr.set_source_rgb(0.98, 0.99, 1.0)
                cr.fill_preserve()
                cr.set_line_width(2.5)
                cr.set_source_rgb(0.06, 0.73, 0.51)
                cr.stroke()

        # Live runner marker
        if self.runner_active and self.runner_display is not None:
            self._draw_runner_marker(cr, *self.runner_display, time.monotonic())

    def _draw_route_arrows(self, cr: cairo.Context, pts: list[tuple[float, float]]) -> None:
        acc = 0.0
        spacing = 92.0
        prev_s = self._geo_to_screen(*pts[0])
        for i in range(1, len(pts)):
            cur_s = self._geo_to_screen(*pts[i])
            dx = cur_s[0] - prev_s[0]
            dy = cur_s[1] - prev_s[1]
            seg_len = math.hypot(dx, dy)
            if seg_len < 1e-3:
                continue
            acc += seg_len
            if acc >= spacing:
                acc = 0.0
                mx = (prev_s[0] + cur_s[0]) / 2.0
                my = (prev_s[1] + cur_s[1]) / 2.0
                ang = math.atan2(dy, dx)
                cr.save()
                cr.translate(mx, my)
                cr.rotate(ang)
                cr.move_to(-3.5, -3.5)
                cr.line_to(3.0, 0.0)
                cr.line_to(-3.5, 3.5)
                cr.set_line_width(1.8)
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.9)
                cr.stroke()
                cr.restore()
            prev_s = cur_s

    def _pango_layout(self, cr: cairo.Context, text: str, size_pt: float, bold: bool = True):
        layout = PangoCairo.create_layout(cr)
        desc = Pango.FontDescription.from_string(
            f"Noto Sans CJK SC, Sans {'Bold ' if bold else ''}{size_pt:.1f}"
        )
        layout.set_font_description(desc)
        layout.set_text(text, -1)
        _ink, logical = layout.get_pixel_extents()
        return layout, logical.width, logical.height

    def _draw_pill_label(self, cr: cairo.Context, x: float, y: float, text: str, dark: bool) -> None:
        layout, tw, th = self._pango_layout(cr, text, 8.2, bold=True)
        w = tw + 12
        h = max(18, th + 5)
        cr.new_path()
        _rounded_rect(cr, x - w / 2.0, y - h / 2.0, w, h, h / 2.0)
        if dark:
            cr.set_source_rgba(0.08, 0.11, 0.16, 0.92)
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.95)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(0.06, 0.73, 0.51, 0.72)
        cr.stroke()
        cr.set_source_rgb(0.92, 0.96, 0.95) if dark else cr.set_source_rgb(0.10, 0.15, 0.20)
        cr.new_path()
        cr.move_to(x - tw / 2.0, y - th / 2.0)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()

    def _draw_badge(
        self, cr: cairo.Context, x: float, y: float, text: str, color: tuple[float, float, float], hovered: bool
    ) -> None:
        r = 12.5 if hovered else 11.0
        if hovered:
            cr.new_path()
            cr.arc(x, y, 18, 0, math.tau)
            cr.set_source_rgba(color[0], color[1], color[2], 0.28)
            cr.fill()
        cr.new_path()
        cr.arc(x, y, r, 0, math.tau)
        cr.set_source_rgb(*color)
        cr.fill_preserve()
        cr.set_line_width(2.2)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.stroke()

        layout, tw, th = self._pango_layout(cr, text, 8.0, bold=True)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.new_path()
        cr.move_to(x - tw / 2.0, y - th / 2.0)
        PangoCairo.show_layout(cr, layout)
        cr.new_path()

    def _draw_runner_marker(
        self, cr: cairo.Context, lat: float, lon: float, bearing_deg: float, now: float
    ) -> None:
        sx, sy = self._geo_to_screen(lat, lon)

        # Heading cone (North=0 clockwise -> Cairo angle -pi/2 + rad(bearing))
        cr.new_path()
        if not self.runner_paused:
            pulse = (now * 1.1) % 1.0
            cr.arc(sx, sy, 12.0 + pulse * 26.0, 0, math.tau)
            cr.set_source_rgba(0.13, 0.83, 0.93, 0.42 * (1.0 - pulse))
            cr.fill()

        ang = math.radians(bearing_deg) - math.pi / 2.0
        spread = math.radians(28.0)
        cr.save()
        cr.new_path()
        cr.move_to(sx, sy)
        cr.arc(sx, sy, 34.0, ang - spread, ang + spread)
        cr.close_path()
        grad = cairo.RadialGradient(sx, sy, 4.0, sx, sy, 34.0)
        grad.add_color_stop_rgba(0.0, 0.13, 0.83, 0.93, 0.48)
        grad.add_color_stop_rgba(1.0, 0.13, 0.83, 0.93, 0.0)
        cr.set_source(grad)
        cr.fill()
        cr.restore()

        # Runner core dot
        cr.new_path()
        cr.arc(sx, sy, 9.5, 0, math.tau)
        cr.set_source_rgb(0.04, 0.72, 0.85) if not self.runner_paused else cr.set_source_rgb(0.96, 0.62, 0.04)
        cr.fill_preserve()
        cr.set_line_width(3.0)
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.stroke()

    def _draw_scale_bar(self, cr: cairo.Context, width: int, height: int) -> None:
        center_lat, _ = self.get_center_wgs84()
        meters_per_px = (156543.03392 * math.cos(math.radians(center_lat))) / (2.0 ** self.zoom)
        target_m = meters_per_px * 90.0
        if target_m <= 0:
            return
        nice_steps = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
        chosen = nice_steps[-1]
        for s in nice_steps:
            if s >= target_m * 0.65:
                chosen = s
                break
        px_len = clamp_px = max(32.0, min(140.0, chosen / max(1e-6, meters_per_px)))
        label = f"{chosen // 1000} km" if chosen >= 1000 else f"{chosen} m"
        dark = self.style in ("dark", "amap_dark", "satellite")

        x2 = width - 74.0
        x1 = x2 - clamp_px
        y = height - 48.0
        cr.save()
        cr.set_line_width(2.0)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.85) if dark else cr.set_source_rgba(0.10, 0.14, 0.20, 0.80)
        cr.move_to(x1, y - 5)
        cr.line_to(x1, y)
        cr.line_to(x2, y)
        cr.line_to(x2, y - 5)
        cr.stroke()

        layout, tw, th = self._pango_layout(cr, label, 8.0, bold=True)
        cr.move_to((x1 + x2) / 2.0 - tw / 2.0, y - th - 4.0)
        PangoCairo.show_layout(cr, layout)
        cr.restore()
