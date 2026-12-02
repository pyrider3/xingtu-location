#!/usr/bin/env python3
"""Modern GTK 4 + Libadwaita desktop studio for Xingtu Location & Running Simulation."""

from __future__ import annotations

import json
import sqlite3
import threading
import webbrowser
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from app import (
    APP_DIR,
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
from driver_installer import AppleDriverInstaller
from geo import PlaceSearch
from icons import icon_widget, make_icon_texture, set_icon
from map_view import MAP_STYLES, MapView
from routing import (
    TRANSPORT_MODES,
    RoadRouter,
    RouteTrack,
    RunSnapshot,
    export_gpx,
    format_distance,
    format_duration,
    format_pace,
    format_speed_metric,
    generate_oval_track,
    generate_road_loop,
    haversine_distance,
    parse_gpx,
    transport_osrm_profile,
)
from updater import APP_VERSION, check_for_updates

DATA_DIR = Path(GLib.get_user_data_dir()) / "xingtu-location"
HISTORY_PATH = DATA_DIR / "recent.json"
PREFS_PATH = DATA_DIR / "prefs.json"
RECENT_LIMIT = 10
TERMS_VERSION = "1"

TRANSPORT_UI: dict[str, dict] = {
    "run": {
        "verb": "跑步",
        "presets": [("步行", 5.0), ("慢跑", 8.5), ("配速", 11.0), ("冲刺", 15.0)],
        "loops": [("400m操场", 400.0, "oval"), ("1 km", 1000.0, "road"), ("3 km", 3000.0, "road"), ("5 km", 5000.0, "road"), ("10 km", 10000.0, "road")],
    },
    "bike": {
        "verb": "骑行",
        "presets": [("休闲", 14.0), ("通勤", 20.0), ("公路", 28.0), ("冲刺", 36.0)],
        "loops": [("3 km", 3000.0, "road"), ("5 km", 5000.0, "road"), ("10 km", 10000.0, "road"), ("20 km", 20000.0, "road")],
    },
    "drive": {
        "verb": "驾车",
        "presets": [("城区", 30.0), ("主干", 50.0), ("快速", 80.0), ("高速", 110.0)],
        "loops": [("5 km", 5000.0, "road"), ("10 km", 10000.0, "road"), ("20 km", 20000.0, "road"), ("30 km", 30000.0, "road")],
    },
}

CSS_TEMPLATE = """
window.xingtu-root {
    background-color: @bg_base;
    color: @text_primary;
    font-family: "Noto Sans CJK SC", "Noto Sans", sans-serif;
}

.studio-dock {
    background-color: @dock_bg;
    border: 1px solid @dock_border;
    border-radius: 22px;
    box-shadow: 0 18px 48px @shadow_lg, 0 2px 10px @shadow_md;
}

.dock-header {
    padding: 13px 16px 10px 16px;
    border-bottom: 1px solid @divider;
}

.brand-title {
    font-size: 17px;
    font-weight: 800;
    letter-spacing: 0.4px;
    color: @text_primary;
}

.brand-badge {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
    padding: 3px 8px;
    border-radius: 999px;
    background-color: @accent_soft;
    color: @accent;
}

.segmented {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 13px;
    padding: 3px;
}

.segmented button {
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    border-radius: 10px;
    padding: 7px 10px;
    font-size: 13px;
    font-weight: 600;
    color: @text_secondary;
    transition: all 150ms ease;
}

.segmented button:hover {
    color: @text_primary;
    background-color: @hover_tint;
}

.segmented button:checked {
    background-color: @segment_active_bg;
    color: @text_primary;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.18);
}

.search-pill {
    background-color: @card_bg;
    border: 1px solid @card_border;
    border-radius: 14px;
    padding: 4px 6px 4px 12px;
    transition: border-color 150ms ease;
}

.search-pill:focus-within {
    border-color: @accent;
}

entry.search-input {
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    outline: none;
    color: @text_primary;
    font-size: 13px;
    min-height: 30px;
    padding: 0 6px;
}

.card {
    background-color: @card_bg;
    border: 1px solid @card_border;
    border-radius: 15px;
    padding: 11px 12px;
}

.section-title {
    font-size: 12px;
    font-weight: 700;
    color: @text_secondary;
    letter-spacing: 0.3px;
}

.place-title {
    font-size: 14px;
    font-weight: 700;
    color: @text_primary;
}

.mono-coord {
    font-family: "JetBrainsMono Nerd Font", "JetBrains Mono", monospace;
    font-size: 13px;
    font-weight: 600;
    color: @accent;
}

.metric-tile {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 11px;
    padding: 7px 9px;
}

.metric-label {
    font-size: 11px;
    color: @text_muted;
    font-weight: 500;
}

.metric-value {
    font-size: 15px;
    font-weight: 800;
    color: @text_primary;
    font-variant-numeric: tabular-nums;
}

.pace-hero {
    font-size: 22px;
    font-weight: 800;
    color: @accent;
    font-variant-numeric: tabular-nums;
}

.speed-sub {
    font-size: 13px;
    font-weight: 600;
    color: @text_secondary;
    font-variant-numeric: tabular-nums;
}

.muted-note {
    font-size: 12px;
    color: @text_muted;
}

.feedback-banner {
    background-color: @accent_soft;
    border: 1px solid @accent_border;
    border-radius: 12px;
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 600;
    color: @text_primary;
}

.feedback-warn {
    background-color: rgba(245, 158, 11, 0.14);
    border-color: rgba(245, 158, 11, 0.38);
    color: @warn_text;
}

button.cta-primary {
    background-image: linear-gradient(135deg, #10b981, #059669);
    background-color: #10b981;
    color: #ffffff;
    border: none;
    border-radius: 13px;
    padding: 11px 16px;
    font-size: 14px;
    font-weight: 700;
    box-shadow: 0 6px 18px rgba(16, 185, 129, 0.28);
    transition: all 150ms ease;
}

button.cta-primary:hover {
    background-image: linear-gradient(135deg, #34d399, #10b981);
    box-shadow: 0 8px 22px rgba(16, 185, 129, 0.36);
}

button.cta-primary:disabled {
    background-image: none;
    background-color: @surface_muted;
    color: @text_muted;
    box-shadow: none;
}

button.cta-amber {
    background-image: linear-gradient(135deg, #f59e0b, #d97706);
    color: #ffffff;
    border: none;
    border-radius: 13px;
    padding: 11px 16px;
    font-size: 14px;
    font-weight: 700;
    box-shadow: 0 6px 18px rgba(245, 158, 11, 0.26);
}

button.cta-tonal {
    background-image: none;
    background-color: @surface_muted;
    color: @text_primary;
    border: 1px solid @card_border;
    border-radius: 13px;
    padding: 10px 14px;
    font-size: 13px;
    font-weight: 600;
    box-shadow: none;
}

button.cta-tonal:hover {
    background-color: @hover_tint;
    border-color: @accent_border;
}

button.cta-tonal:disabled {
    opacity: 0.45;
}

button.cta-danger {
    background-image: none;
    background-color: rgba(239, 68, 68, 0.13);
    color: #f87171;
    border: 1px solid rgba(239, 68, 68, 0.26);
    border-radius: 13px;
    padding: 10px 14px;
    font-size: 13px;
    font-weight: 600;
    box-shadow: none;
}

button.cta-danger:hover {
    background-color: rgba(239, 68, 68, 0.22);
}

button.chip-btn {
    background-image: none;
    background-color: @surface_muted;
    color: @text_secondary;
    border: 1px solid @card_border;
    border-radius: 10px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 600;
    box-shadow: none;
    min-height: 28px;
}

button.chip-btn:hover {
    background-color: @hover_tint;
    color: @text_primary;
}

button.chip-btn:checked,
button.chip-btn.active-chip {
    background-color: @accent_soft;
    border-color: @accent_border;
    color: @accent;
}

button.chip-btn:disabled {
    opacity: 0.42;
}

button.icon-btn {
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 6px;
    min-width: 30px;
    min-height: 30px;
    box-shadow: none;
    color: @text_secondary;
}

button.icon-btn:hover {
    background-color: @hover_tint;
    color: @text_primary;
}

button.recent-row-btn {
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    border-radius: 11px;
    padding: 8px 10px;
    color: @text_primary;
}

button.recent-row-btn:hover {
    background-color: @hover_tint;
}

.recent-item {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 12px;
    padding: 2px 4px 2px 2px;
}

.search-results-card {
    background-color: @card_bg;
    border: 1px solid @card_border;
    border-radius: 14px;
    padding: 6px;
}

button.search-result-btn {
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    border-radius: 9px;
    padding: 8px 10px;
    color: @text_primary;
    font-size: 12px;
}

button.search-result-btn:hover {
    background-color: @accent_soft;
}

.setup-banner {
    background-color: rgba(245, 158, 11, 0.14);
    border: 1px solid rgba(245, 158, 11, 0.38);
    border-radius: 14px;
    padding: 10px 12px;
}

.setup-banner-title {
    font-size: 13px;
    font-weight: 800;
    color: @warn_text;
}

.device-switcher {
    padding: 7px 14px 3px 14px;
    border-top: 1px solid @divider;
    background-color: @footer_bg;
}

.guide-step-card {
    background-color: @card_bg;
    border: 1px solid @card_border;
    border-radius: 14px;
    padding: 11px 12px;
}

.guide-step-highlight {
    background-color: @accent_soft;
    border: 1px solid @accent_border;
    border-radius: 14px;
    padding: 11px 12px;
}

.guide-step-num {
    min-width: 24px;
    min-height: 24px;
    border-radius: 999px;
    background-color: #10b981;
    color: #ffffff;
    font-size: 12px;
    font-weight: 800;
}

.diag-pill {
    font-size: 11px;
    font-weight: 700;
    padding: 4px 10px;
    border-radius: 999px;
    border: 1px solid @card_border;
    background-color: @surface_muted;
    color: @text_secondary;
}

.diag-pill.ok {
    background-color: @accent_soft;
    border-color: @accent_border;
    color: @accent;
}

.diag-pill.warn {
    background-color: rgba(245, 158, 11, 0.14);
    border-color: rgba(245, 158, 11, 0.38);
    color: @warn_text;
}

.device-footer {
    padding: 12px 14px 12px 16px;
    border-top: 1px solid @divider;
    background-color: @footer_bg;
    border-bottom-left-radius: 22px;
    border-bottom-right-radius: 22px;
}

.status-dot {
    min-width: 9px;
    min-height: 9px;
    border-radius: 999px;
    background-color: #64748b;
}

.status-dot.connected {
    background-color: #10b981;
    box-shadow: 0 0 0 4px rgba(16, 185, 129, 0.22);
}

.status-dot.running {
    background-color: #22d3ee;
    box-shadow: 0 0 0 4px rgba(34, 211, 238, 0.24);
}

.status-dot.retrying {
    background-color: #f59e0b;
    box-shadow: 0 0 0 4px rgba(245, 158, 11, 0.22);
}

.floating-pill {
    background-color: @dock_bg;
    border: 1px solid @dock_border;
    border-radius: 16px;
    box-shadow: 0 10px 30px @shadow_lg;
    padding: 5px;
}

.floating-note {
    background-color: @dock_bg;
    border: 1px solid @dock_border;
    border-radius: 999px;
    box-shadow: 0 8px 24px @shadow_md;
    padding: 7px 16px;
    font-size: 12px;
    font-weight: 600;
    color: @text_secondary;
}

.hud-bar {
    background-color: @dock_bg;
    border: 1px solid @dock_border;
    border-radius: 18px;
    box-shadow: 0 14px 36px @shadow_lg;
    padding: 10px 14px;
}

.cta-dock {
    padding: 10px 16px 12px 16px;
    border-top: 1px solid @divider;
}

button.hud-map-btn {
    background-image: none;
    background-color: transparent;
    border: none;
    border-radius: 11px;
    box-shadow: none;
    min-width: 34px;
    min-height: 34px;
    padding: 0 10px;
    font-size: 12px;
    font-weight: 600;
    color: @text_secondary;
}

button.hud-map-btn:hover {
    background-color: @hover_tint;
    color: @text_primary;
}

button.hud-map-btn:checked {
    background-color: @accent_soft;
    color: @accent;
}

.attribution-pill {
    background-color: @dock_bg;
    border: 1px solid @card_border;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 10px;
    color: @text_muted;
}

scale.pace-slider trough {
    min-height: 6px;
    border-radius: 999px;
    background-color: @surface_muted;
    border: none;
}

scale.pace-slider trough highlight {
    border-radius: 999px;
    background-image: linear-gradient(90deg, #10b981, #22d3ee);
}

scale.pace-slider trough slider {
    min-width: 18px;
    min-height: 18px;
    margin: -6px 0;
    border-radius: 999px;
    background-color: #ffffff;
    border: 2px solid #10b981;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.30);
}

switch.modern-switch {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 999px;
    min-width: 42px;
    min-height: 24px;
}

switch.modern-switch:checked {
    background-color: #10b981;
    border-color: #10b981;
}

switch.modern-switch slider {
    min-width: 18px;
    min-height: 18px;
    margin: 2px;
    border-radius: 999px;
    background-color: #ffffff;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.25);
}

progressbar.run-progress trough {
    min-height: 7px;
    border-radius: 999px;
    background-color: @surface_muted;
}

progressbar.run-progress progress {
    min-height: 7px;
    border-radius: 999px;
    background-image: linear-gradient(90deg, #10b981, #22d3ee);
}

scrollbar slider {
    min-width: 5px;
    border-radius: 999px;
    background-color: @scrollbar;
}

.goal-box {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 12px;
    padding: 8px 10px;
}

spinbutton.goal-spin,
entry.wifi-entry {
    background-color: @card_bg;
    border: 1px solid @card_border;
    border-radius: 9px;
    color: @text_primary;
    min-height: 30px;
    font-size: 12px;
}

.update-notes {
    background-color: @surface_muted;
    border: 1px solid @card_border;
    border-radius: 12px;
    padding: 10px 12px;
    font-size: 12px;
    color: @text_secondary;
}

button.hud-map-btn.has-update {
    color: @accent;
}

button.hud-map-btn.sponsor-btn {
    color: #f59e0b;
}

button.hud-map-btn.sponsor-btn:hover {
    background-color: rgba(245, 158, 11, 0.14);
    color: #f59e0b;
}

.sponsor-qr-card {
    background-color: #ffffff;
    border: 1px solid rgba(15, 23, 42, 0.10);
    border-radius: 18px;
    padding: 14px 16px 12px 16px;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.18);
}

.sponsor-qr-caption {
    font-size: 12px;
    font-weight: 700;
    color: #334155;
}
"""

DARK_VARS = """
@define-color bg_base #0c1016;
@define-color dock_bg rgba(16, 21, 29, 0.92);
@define-color dock_border rgba(255, 255, 255, 0.10);
@define-color footer_bg rgba(11, 15, 21, 0.65);
@define-color card_bg rgba(255, 255, 255, 0.045);
@define-color card_border rgba(255, 255, 255, 0.08);
@define-color surface_muted rgba(255, 255, 255, 0.06);
@define-color segment_active_bg rgba(255, 255, 255, 0.13);
@define-color hover_tint rgba(255, 255, 255, 0.09);
@define-color divider rgba(255, 255, 255, 0.08);
@define-color text_primary #f1f5f9;
@define-color text_secondary #94a3b8;
@define-color text_muted #64748b;
@define-color accent #34d399;
@define-color accent_soft rgba(16, 185, 129, 0.16);
@define-color accent_border rgba(52, 211, 153, 0.36);
@define-color scrollbar rgba(148, 163, 184, 0.28);
@define-color shadow_lg rgba(0, 0, 0, 0.44);
@define-color shadow_md rgba(0, 0, 0, 0.24);
@define-color warn_text #fbbf24;
"""

LIGHT_VARS = """
@define-color bg_base #e8edf2;
@define-color dock_bg rgba(252, 253, 255, 0.94);
@define-color dock_border rgba(15, 23, 42, 0.10);
@define-color footer_bg rgba(241, 245, 249, 0.85);
@define-color card_bg rgba(248, 250, 252, 0.92);
@define-color card_border rgba(15, 23, 42, 0.08);
@define-color surface_muted rgba(15, 23, 42, 0.05);
@define-color segment_active_bg #ffffff;
@define-color hover_tint rgba(15, 23, 42, 0.06);
@define-color divider rgba(15, 23, 42, 0.08);
@define-color text_primary #0f172a;
@define-color text_secondary #475569;
@define-color text_muted #64748b;
@define-color accent #059669;
@define-color accent_soft rgba(16, 185, 129, 0.13);
@define-color accent_border rgba(5, 150, 105, 0.32);
@define-color scrollbar rgba(100, 116, 139, 0.30);
@define-color shadow_lg rgba(15, 23, 42, 0.15);
@define-color shadow_md rgba(15, 23, 42, 0.08);
@define-color warn_text #b45309;
"""


def make_label(text: str = "", css_class: str | None = None, wrap: bool = False, ellipsize: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    if wrap:
        label.set_wrap(True)
    if ellipsize:
        label.set_ellipsize(Pango.EllipsizeMode.END)
    if css_class:
        for cls in css_class.split():
            label.add_css_class(cls)
    return label


def hbox(spacing: int = 0) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)


def vbox(spacing: int = 0) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def spawn_worker(operation, done) -> None:
    def run() -> None:
        try:
            result = operation()
        except Exception as error:
            GLib.idle_add(done, None, error)
        else:
            GLib.idle_add(done, result, None)

    threading.Thread(target=run, daemon=True).start()


def normalized_places(records) -> list[dict]:
    result: list[dict] = []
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


def save_history(records: list[dict]) -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = HISTORY_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    temporary.replace(HISTORY_PATH)


def load_history() -> list[dict]:
    try:
        return normalized_places(json.loads(HISTORY_PATH.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return []

    storage = Path(GLib.get_user_data_dir()) / "desktop.py/localstorage"
    for port in (18765, 8765):
        previous = storage / f"http_127.0.0.1_{port}.localstorage"
        try:
            with sqlite3.connect(previous.as_uri() + "?mode=ro", uri=True) as db:
                row = db.execute("SELECT value FROM ItemTable WHERE key=?", ("xingtu.recent.v1",)).fetchone()
            if row is None:
                continue
            value = row[0].decode("utf-16-le") if isinstance(row[0], bytes) else row[0]
            records = normalized_places(json.loads(value))
        except (sqlite3.Error, ValueError):
            continue
        try:
            save_history(records)
        except OSError:
            pass
        return records
    return []


def load_prefs(default_dark: bool) -> dict:
    defaults = {
        "dark": default_dark,
        "map_style": "amap_dark" if default_dark else "amap",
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
        loaded = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            defaults.update({k: loaded[k] for k in defaults if k in loaded})
    except (OSError, ValueError):
        pass
    if defaults["map_style"] not in MAP_STYLES:
        defaults["map_style"] = "amap_dark" if defaults["dark"] else "amap"
    if defaults["search_provider"] not in ("cn", "osm"):
        defaults["search_provider"] = "cn"
    if defaults["transport_mode"] not in TRANSPORT_MODES:
        defaults["transport_mode"] = "run"
    return defaults


def save_prefs(prefs: dict) -> None:
    try:
        PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PREFS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(PREFS_PATH)
    except OSError:
        pass


class Window(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, css_provider: Gtk.CssProvider):
        super().__init__(application=application, title="星图定位")
        self.set_default_size(1260, 820)
        self.set_size_request(920, 620)
        self.add_css_class("xingtu-root")
        self.connect("close-request", self._on_close)

        self.css_provider = css_provider
        self.style_manager = Adw.StyleManager.get_default()
        self.prefs = load_prefs(self.style_manager.get_dark())
        self.dark_mode = bool(self.prefs["dark"])

        self.simulation = LocationSimulation(
            on_state_change=lambda: GLib.idle_add(self._on_sim_state),
            on_run_tick=lambda snap: GLib.idle_add(self._on_run_tick, snap),
            on_auto_finish=lambda snap, cleared: GLib.idle_add(self._on_auto_finish, snap, cleared),
        )
        self.history = load_history()
        self.search = PlaceSearch()
        self.router = RoadRouter()

        self.mode = "pin"  # "pin" | "run"
        self.selected: dict | None = None
        self.busy = False
        self.closing = False
        self.close_requested = False
        self.probing = False
        self.connected = False
        self.device_name = ""
        self.selected_platform = "auto"
        self.selected_serial = ""
        self.device_info: dict = {
            "connected": False,
            "active_platform": "none",
            "active_device": None,
            "devices": [],
            "device_name": "",
            "status_code": "disconnected",
            "hint": "支持 iPhone 与 Android USB / 无线连接",
            "ios_driver_missing": False,
            "adb_available": False,
            "helper_apk_available": False,
        }
        self.helper_busy = False
        self._setup_banner_key = ""
        self._guide_window: Gtk.Window | None = None
        self._guide_feedback: Gtk.Label | None = None
        self._guide_ready_lbl: Gtk.Label | None = None
        self._guide_done_btn: Gtk.Button | None = None
        self._guide_ios_pills: Gtk.Box | None = None
        self._guide_and_pills: Gtk.Box | None = None
        self._guide_stack: Gtk.Stack | None = None
        self._guide_tab_ios: Gtk.ToggleButton | None = None
        self._guide_tab_and: Gtk.ToggleButton | None = None
        self.driver_installer = AppleDriverInstaller(on_done=lambda st: GLib.idle_add(self._on_driver_install_done, st))
        self._wifi_window: Gtk.Window | None = None
        self._wifi_feedback: Gtk.Label | None = None
        self._wifi_addr_entry: Gtk.Entry | None = None
        self._wifi_pair_entry: Gtk.Entry | None = None
        self._update_window: Gtk.Window | None = None
        self._update_status_lbl: Gtk.Label | None = None
        self._update_sub_lbl: Gtk.Label | None = None
        self._update_notes_lbl: Gtk.Label | None = None
        self._update_notes_scroll: Gtk.ScrolledWindow | None = None
        self._update_dl_btn: Gtk.Button | None = None
        self._update_recheck_btn: Gtk.Button | None = None
        self._terms_window: Gtk.Window | None = None
        self._terms_sub_lbl: Gtk.Label | None = None
        self._terms_decline_btn: Gtk.Button | None = None
        self._terms_accept_btn: Gtk.Button | None = None
        self._terms_mandatory = False
        self._sponsor_window: Gtk.Window | None = None
        self._sponsor_title_lbl: Gtk.Label | None = None
        self._sponsor_sub_lbl: Gtk.Label | None = None
        self._sponsor_terms_btn: Gtk.Button | None = None
        self._sponsor_dont_ask_btn: Gtk.Button | None = None
        self._sponsor_close_btn: Gtk.Button | None = None
        self._pending_stop_run: tuple[RunSnapshot | None, bool] | None = None
        self.update_info: dict | None = None
        self.searching = False
        self.needs_restore = False
        self.dock_collapsed = False

        # Search & motion planning state
        self.search_provider = str(self.prefs["search_provider"])
        self.transport_mode = str(self.prefs["transport_mode"])
        self.waypoints: list[tuple[float, float]] = []
        self.route_path: list[tuple[float, float]] = []
        self.route_track = RouteTrack([])
        self.route_generation_seq = 0
        self.snapping_route = False
        self.snap_to_road = bool(self.prefs["snap_to_road"])
        self.natural_variation = bool(self.prefs["natural_variation"])
        self.lap_lane_offset = bool(self.prefs["lap_lane_offset"])
        self.occasional_pause = bool(self.prefs["occasional_pause"])
        self.target_distance_m = float(self.prefs["target_distance_m"])
        self.target_duration_s = float(self.prefs["target_duration_s"])
        self.auto_restore_on_target = bool(self.prefs["auto_restore_on_target"])
        self.follow_runner = bool(self.prefs["follow_runner"])
        self.speed_kmh = float(self.prefs["speed_kmh"])
        self.loop_mode = str(self.prefs["loop_mode"])
        self._updating_speed_ui = False
        self._updating_goal_ui = False

        self._themed_icons: list[tuple[Gtk.Image, str, int, str]] = []
        self._history_icons: list[tuple[Gtk.Image, str, int, str]] = []
        self._build_ui()
        self._apply_theme(self.dark_mode, initial=True)

        # Initialize map position from recent history if present
        if self.history:
            first = self.history[0]
            self.map.center_on(first["lat"], first["lon"], zoom=14, animate=False, left_inset=410)
            self._select(first, center=False)
        else:
            self.map.center_on(37.86999, 112.54371, zoom=13, animate=False, left_inset=410)

        self._render_history()
        self._refresh_route_metrics()
        self._update_controls()
        self._update_context_hint()

        self.timer = GLib.timeout_add_seconds(4, self._refresh_device)
        self._refresh_device()
        GLib.timeout_add_seconds(4, self._bg_check_updates)
        if str(self.prefs.get("terms_accepted_version") or "") != TERMS_VERSION:
            GLib.idle_add(self._show_first_run_terms)
        elif not bool(self.prefs.get("onboarding_done")):
            GLib.timeout_add(900, self._show_first_run_onboarding)

    # ---------- Theme & Icon Management ----------

    def _register_icon(self, img: Gtk.Image, name: str, size: int = 16, role: str = "primary") -> Gtk.Image:
        self._themed_icons.append((img, name, size, role))
        return img

    def _themed_icon(self, name: str, size: int = 16, role: str = "primary", bucket: list | None = None) -> Gtk.Image:
        img = icon_widget(name, size, self._icon_color(role))
        if bucket is not None:
            bucket.append((img, name, size, role))
        else:
            self._themed_icons.append((img, name, size, role))
        return img

    def _icon_color(self, role: str) -> str:
        if role == "white":
            return "#ffffff"
        if role == "accent":
            return "#34d399" if self.dark_mode else "#059669"
        if role == "danger":
            return "#f87171"
        if role == "amber":
            return "#f59e0b"
        if role == "muted":
            return "#94a3b8" if self.dark_mode else "#64748b"
        return "#f1f5f9" if self.dark_mode else "#0f172a"

    def _refresh_icons(self) -> None:
        for img, name, size, role in (*self._themed_icons, *self._history_icons):
            icon_name = ("sun" if self.dark_mode else "moon") if name == "_theme" else name
            set_icon(img, icon_name, size, self._icon_color(role))

    def _apply_theme(self, dark: bool, initial: bool = False) -> None:
        self.dark_mode = dark
        self.prefs["dark"] = dark
        scheme = Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT
        self.style_manager.set_color_scheme(scheme)
        vars_css = DARK_VARS if dark else LIGHT_VARS
        self.css_provider.load_from_data((vars_css + CSS_TEMPLATE).encode("utf-8"))
        self._refresh_icons()
        if not initial:
            save_prefs(self.prefs)

    def _toggle_theme(self, _btn) -> None:
        self._apply_theme(not self.dark_mode)

    # ---------- UI Construction ----------

    def _build_ui(self) -> None:
        self.overlay = Gtk.Overlay()
        self.set_content(self.overlay)

        self.map = MapView(
            on_pick=self._on_map_pick,
            on_tile_state=self._on_tile_state,
            on_waypoint_add=self._on_waypoint_add,
            on_waypoint_drag=self._on_waypoint_drag,
            on_waypoint_remove=self._on_waypoint_remove,
            style=self.prefs["map_style"],
        )
        self.overlay.set_child(self.map)

        # Floating Left Studio Dock
        self.dock = self._build_studio_dock()
        self.dock.set_halign(Gtk.Align.START)
        self.dock.set_valign(Gtk.Align.FILL)
        self.dock.set_margin_start(16)
        self.dock.set_margin_top(16)
        self.dock.set_margin_bottom(16)
        self.overlay.add_overlay(self.dock)

        # Collapsed restore button
        self.expand_btn = Gtk.Button()
        self.expand_btn.add_css_class("floating-pill")
        self.expand_btn.set_tooltip_text("展开控制面板")
        expand_box = hbox(6)
        expand_box.set_margin_start(6)
        expand_box.set_margin_end(8)
        expand_box.set_margin_top(3)
        expand_box.set_margin_bottom(3)
        expand_box.append(self._register_icon(icon_widget("panel_left", 16), "panel_left", 16))
        expand_box.append(make_label("星图定位", "place-title"))
        self.expand_btn.set_child(expand_box)
        self.expand_btn.set_halign(Gtk.Align.START)
        self.expand_btn.set_valign(Gtk.Align.START)
        self.expand_btn.set_margin_start(16)
        self.expand_btn.set_margin_top(16)
        self.expand_btn.set_visible(False)
        self.expand_btn.connect("clicked", lambda _: self._set_dock_collapsed(False))
        self.overlay.add_overlay(self.expand_btn)

        # Top-Left-of-Map Context Hint / Tile Note Pill (never collides with top-right pills)
        self.map_note = make_label("", "floating-note")
        self.map_note.set_halign(Gtk.Align.START)
        self.map_note.set_valign(Gtk.Align.START)
        self.map_note.set_margin_top(16)
        self.map_note.set_margin_start(424)
        self.map_note.set_can_target(False)
        self.overlay.add_overlay(self.map_note)

        # Top-Right Map Style + Theme + Dock Toggle
        top_right = hbox(8)
        top_right.set_halign(Gtk.Align.END)
        top_right.set_valign(Gtk.Align.START)
        top_right.set_margin_end(16)
        top_right.set_margin_top(16)

        style_pill = hbox(2)
        style_pill.add_css_class("floating-pill")
        self.style_buttons: dict[str, Gtk.ToggleButton] = {}
        first_style_btn = None
        for key, meta in MAP_STYLES.items():
            btn = Gtk.ToggleButton(label=meta["label"])
            btn.add_css_class("hud-map-btn")
            if first_style_btn is None:
                first_style_btn = btn
            else:
                btn.set_group(first_style_btn)
            btn.set_active(key == self.prefs["map_style"])
            btn.connect("toggled", self._on_map_style_toggled, key)
            self.style_buttons[key] = btn
            style_pill.append(btn)
        top_right.append(style_pill)

        util_pill = hbox(2)
        util_pill.add_css_class("floating-pill")

        wifi_btn = Gtk.Button()
        wifi_btn.add_css_class("hud-map-btn")
        wifi_btn.set_tooltip_text("安卓 / iPhone 局域网无线连接")
        wifi_inner = hbox(5)
        wifi_inner.append(self._register_icon(icon_widget("wifi", 15), "wifi", 15))
        wifi_inner.append(make_label("无线"))
        wifi_btn.set_child(wifi_inner)
        wifi_btn.connect("clicked", lambda _: self._open_wifi_dialog())
        util_pill.append(wifi_btn)

        guide_btn = Gtk.Button()
        guide_btn.add_css_class("hud-map-btn")
        guide_btn.set_tooltip_text("新手连接向导（iPhone 开发者模式 / 安卓设置）")
        guide_inner = hbox(5)
        guide_inner.append(self._register_icon(icon_widget("help", 15), "help", 15))
        guide_inner.append(make_label("向导"))
        guide_btn.set_child(guide_inner)
        guide_btn.connect("clicked", lambda _: self._open_setup_guide())
        util_pill.append(guide_btn)

        self.update_btn = Gtk.Button()
        self.update_btn.add_css_class("hud-map-btn")
        self.update_btn.set_tooltip_text(f"检查软件更新（当前 v{APP_VERSION}）")
        update_inner = hbox(5)
        update_inner.append(self._register_icon(icon_widget("refresh", 14), "refresh", 14))
        self.update_btn_lbl = make_label("更新")
        update_inner.append(self.update_btn_lbl)
        self.update_btn.set_child(update_inner)
        self.update_btn.connect("clicked", lambda _: self._open_update_dialog())
        util_pill.append(self.update_btn)

        sponsor_btn = Gtk.Button()
        sponsor_btn.add_css_class("hud-map-btn")
        sponsor_btn.add_css_class("sponsor-btn")
        sponsor_btn.set_tooltip_text("如果觉得好用，可以请我们喝杯奶茶")
        sponsor_inner = hbox(5)
        sponsor_inner.append(self._register_icon(icon_widget("coffee", 14, "#f59e0b"), "coffee", 14, "amber"))
        sponsor_inner.append(make_label("赞赏"))
        sponsor_btn.set_child(sponsor_inner)
        sponsor_btn.connect("clicked", lambda _: self._open_sponsor_dialog())
        util_pill.append(sponsor_btn)

        theme_btn = Gtk.Button()
        theme_btn.add_css_class("hud-map-btn")
        theme_btn.set_tooltip_text("切换深色/浅色界面")
        theme_btn.set_child(self._register_icon(icon_widget("sun", 16), "_theme", 16))
        theme_btn.connect("clicked", self._toggle_theme)
        util_pill.append(theme_btn)

        collapse_btn = Gtk.Button()
        collapse_btn.add_css_class("hud-map-btn")
        collapse_btn.set_tooltip_text("收起左侧面板")
        collapse_btn.set_child(self._register_icon(icon_widget("panel_left", 16), "panel_left", 16))
        collapse_btn.connect("clicked", lambda _: self._set_dock_collapsed(True))
        util_pill.append(collapse_btn)
        top_right.append(util_pill)
        self.overlay.add_overlay(top_right)

        # Bottom-Center Live Telemetry Bar (visible during active run)
        self.hud_bar = self._build_live_hud()
        self.hud_bar.set_halign(Gtk.Align.CENTER)
        self.hud_bar.set_valign(Gtk.Align.END)
        self.hud_bar.set_margin_bottom(22)
        self.hud_bar.set_margin_start(418)
        self.hud_bar.set_visible(False)
        self.overlay.add_overlay(self.hud_bar)

        # Bottom-Right Zoom + Recenter + Attribution
        br_box = vbox(8)
        br_box.set_halign(Gtk.Align.END)
        br_box.set_valign(Gtk.Align.END)
        br_box.set_margin_end(16)
        br_box.set_margin_bottom(14)

        zoom_pill = vbox(2)
        zoom_pill.add_css_class("floating-pill")
        zoom_pill.set_halign(Gtk.Align.END)
        for icon_name, tip, cb in [
            ("plus", "放大地图", lambda _: self.map.change_zoom(1)),
            ("minus", "缩小地图", lambda _: self.map.change_zoom(-1)),
            ("target", "定位到当前目标", self._recenter_map),
        ]:
            b = Gtk.Button()
            b.add_css_class("hud-map-btn")
            b.set_tooltip_text(tip)
            b.set_child(self._register_icon(icon_widget(icon_name, 16), icon_name, 16))
            b.connect("clicked", cb)
            zoom_pill.append(b)
        br_box.append(zoom_pill)

        self.attribution = Gtk.LinkButton.new_with_label(
            MAP_STYLES[self.prefs["map_style"]]["credit_url"],
            MAP_STYLES[self.prefs["map_style"]]["credit"],
        )
        self.attribution.add_css_class("attribution-pill")
        self.attribution.set_halign(Gtk.Align.END)
        br_box.append(self.attribution)
        self.overlay.add_overlay(br_box)

    def _build_studio_dock(self) -> Gtk.Box:
        dock = vbox(0)
        dock.add_css_class("studio-dock")
        dock.set_size_request(392, -1)

        # Draggable header (WindowHandle for floating Niri / GNOME windows)
        handle = Gtk.WindowHandle()
        header = vbox(12)
        header.add_css_class("dock-header")

        brand_row = hbox(10)
        logo = Gtk.Image.new_from_file(str(APP_DIR / "icon.svg"))
        logo.set_pixel_size(32)
        brand_row.append(logo)
        title_box = vbox(1)
        title_box.set_hexpand(True)
        title_box.append(make_label("星图定位", "brand-title"))
        title_box.append(make_label("iOS & Android 位置模拟与跑步工作室", "muted-note"))
        brand_row.append(title_box)
        self.platform_badge = make_label("双端", "brand-badge")
        self.platform_badge.set_valign(Gtk.Align.CENTER)
        brand_row.append(self.platform_badge)
        header.append(brand_row)

        # Mode segmented switch
        seg = hbox(4)
        seg.add_css_class("segmented")
        seg.set_homogeneous(True)

        self.mode_pin_btn = Gtk.ToggleButton()
        pin_content = hbox(6)
        pin_content.set_halign(Gtk.Align.CENTER)
        pin_content.append(self._register_icon(icon_widget("pin", 15), "pin", 15))
        pin_content.append(make_label("定点传送"))
        self.mode_pin_btn.set_child(pin_content)
        self.mode_pin_btn.set_active(True)
        self.mode_pin_btn.connect("toggled", self._on_mode_toggled, "pin")

        self.mode_run_btn = Gtk.ToggleButton()
        self.mode_run_btn.set_group(self.mode_pin_btn)
        run_content = hbox(6)
        run_content.set_halign(Gtk.Align.CENTER)
        run_content.append(self._register_icon(icon_widget("runner", 15), "runner", 15))
        run_content.append(make_label("模拟运动"))
        self.mode_run_btn.set_child(run_content)
        self.mode_run_btn.connect("toggled", self._on_mode_toggled, "run")

        seg.append(self.mode_pin_btn)
        seg.append(self.mode_run_btn)
        header.append(seg)
        handle.set_child(header)
        dock.append(handle)

        # Scrollable studio content
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        body = vbox(12)
        body.set_margin_start(16)
        body.set_margin_end(16)
        body.set_margin_top(14)
        body.set_margin_bottom(14)

        # Contextual Onboarding / Diagnostic Action Banner
        self.setup_banner = vbox(6)
        self.setup_banner.add_css_class("setup-banner")
        self.setup_banner.set_visible(False)
        self.setup_banner_title = make_label("", "setup-banner-title", wrap=True)
        self.setup_banner_desc = make_label("", "muted-note", wrap=True)
        self.setup_banner_actions = hbox(6)
        self.setup_banner.append(self.setup_banner_title)
        self.setup_banner.append(self.setup_banner_desc)
        self.setup_banner.append(self.setup_banner_actions)
        body.append(self.setup_banner)

        # Search Pill
        search_pill = hbox(4)
        search_pill.add_css_class("search-pill")
        search_pill.append(self._register_icon(icon_widget("search", 15), "search", 15, "muted"))
        self.entry = Gtk.Entry()
        self.entry.add_css_class("search-input")
        self.entry.set_hexpand(True)
        self.entry.set_placeholder_text("搜索地点，或直接粘贴 纬度,经度…")
        self.entry.connect("activate", self._on_search)
        search_pill.append(self.entry)
        self.search_src_btn = Gtk.Button(label="国内" if self.search_provider == "cn" else "OSM")
        self.search_src_btn.add_css_class("chip-btn")
        self.search_src_btn.set_tooltip_text("点击切换搜索源（国内中文 POI / OSM 全球）")
        self.search_src_btn.connect("clicked", self._toggle_search_provider)
        search_pill.append(self.search_src_btn)
        self.search_btn = Gtk.Button(label="搜索")
        self.search_btn.add_css_class("chip-btn")
        self.search_btn.connect("clicked", self._on_search)
        search_pill.append(self.search_btn)
        body.append(search_pill)

        # Search results card
        self.results_card = vbox(4)
        self.results_card.add_css_class("search-results-card")
        self.results_card.set_visible(False)
        body.append(self.results_card)

        # Feedback banner
        self.feedback = make_label("", "feedback-banner", wrap=True)
        self.feedback.set_visible(False)
        body.append(self.feedback)

        # Mode Stack
        self.mode_stack = Gtk.Stack()
        self.mode_stack.set_vhomogeneous(False)
        self.mode_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.mode_stack.set_transition_duration(160)
        self.mode_stack.add_named(self._build_pin_page(), "pin")
        self.mode_stack.add_named(self._build_run_page(), "run")
        self.mode_stack.set_visible_child_name("pin")
        body.append(self.mode_stack)

        scroller.set_child(body)
        dock.append(scroller)

        # Pinned CTA Footer (always visible without scrolling)
        cta_dock = vbox(0)
        cta_dock.add_css_class("cta-dock")
        self.cta_stack = Gtk.Stack()
        self.cta_stack.set_vhomogeneous(False)
        self.cta_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.cta_stack.set_transition_duration(140)
        self.cta_stack.add_named(self._build_pin_ctas(), "pin")
        self.cta_stack.add_named(self._build_run_ctas(), "run")
        self.cta_stack.set_visible_child_name("pin")
        cta_dock.append(self.cta_stack)
        dock.append(cta_dock)

        # Multi-device switcher (visible when 2+ devices are plugged in)
        self.device_switcher = hbox(6)
        self.device_switcher.add_css_class("device-switcher")
        self.device_switcher.set_visible(False)
        dock.append(self.device_switcher)

        # Bottom Device Status Footer
        footer = hbox(10)
        footer.add_css_class("device-footer")
        self.status_dot = Gtk.Box()
        self.status_dot.add_css_class("status-dot")
        self.status_dot.set_valign(Gtk.Align.CENTER)
        footer.append(self.status_dot)

        dev_text = vbox(1)
        dev_text.set_hexpand(True)
        self.device_title = make_label("正在检测手机…", "place-title", ellipsize=True)
        self.device_sub = make_label("支持 iPhone 与 Android USB 连接", "muted-note", ellipsize=True)
        dev_text.append(self.device_title)
        dev_text.append(self.device_sub)
        footer.append(dev_text)

        footer_guide = Gtk.Button(label="向导")
        footer_guide.add_css_class("chip-btn")
        footer_guide.set_valign(Gtk.Align.CENTER)
        footer_guide.set_tooltip_text("打开新手连接向导")
        footer_guide.connect("clicked", lambda _: self._open_setup_guide())
        footer.append(footer_guide)
        dock.append(footer)

        return dock

    def _build_pin_page(self) -> Gtk.Box:
        page = vbox(12)

        # Selected location card
        loc_card = vbox(10)
        loc_card.add_css_class("card")
        top_row = hbox(8)
        top_row.append(make_label("目标位置", "section-title"))
        top_row.set_hexpand(True)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        top_row.append(spacer)

        self.copy_btn = Gtk.Button()
        self.copy_btn.add_css_class("chip-btn")
        self.copy_icon = self._register_icon(icon_widget("copy", 13), "copy", 13, "muted")
        self.copy_label = make_label("复制坐标", "muted-note")
        copy_inner = hbox(4)
        copy_inner.append(self.copy_icon)
        copy_inner.append(self.copy_label)
        self.copy_btn.set_child(copy_inner)
        self.copy_btn.connect("clicked", self._copy_coords)
        top_row.append(self.copy_btn)
        loc_card.append(top_row)

        self.place_name = make_label("在右侧地图点击选点，或上方搜索地点", "place-title", wrap=True)
        loc_card.append(self.place_name)

        coord_row = hbox(8)
        self.coordinates = make_label("—", "mono-coord")
        self.coordinates.set_hexpand(True)
        coord_row.append(self.coordinates)
        self.to_run_btn = Gtk.Button(label="设为跑步起点")
        self.to_run_btn.add_css_class("chip-btn")
        self.to_run_btn.connect("clicked", self._use_pin_as_run_start)
        coord_row.append(self.to_run_btn)
        loc_card.append(coord_row)
        page.append(loc_card)

        # Recents card
        rec_card = vbox(8)
        rec_card.add_css_class("card")
        rec_head = hbox(8)
        rec_head.append(make_label("最近使用", "section-title"))
        s2 = Gtk.Box()
        s2.set_hexpand(True)
        rec_head.append(s2)
        rec_head.append(make_label("点击快速传送", "muted-note"))
        rec_card.append(rec_head)

        self.recents_box = vbox(6)
        rec_card.append(self.recents_box)
        page.append(rec_card)

        return page

    def _build_pin_ctas(self) -> Gtk.Box:
        btn_box = vbox(8)
        self.pin_start_btn = Gtk.Button()
        self.pin_start_btn.add_css_class("cta-primary")
        start_inner = hbox(8)
        start_inner.set_halign(Gtk.Align.CENTER)
        start_inner.append(self._register_icon(icon_widget("pin", 16, "#ffffff"), "pin", 16, "white"))
        start_inner.append(make_label("开始模拟定位"))
        self.pin_start_btn.set_child(start_inner)
        self.pin_start_btn.connect("clicked", self._start_pin)
        btn_box.append(self.pin_start_btn)

        self.pin_stop_btn = Gtk.Button(label="停止并恢复真实定位")
        self.pin_stop_btn.add_css_class("cta-tonal")
        self.pin_stop_btn.connect("clicked", self._stop_simulation)
        btn_box.append(self.pin_stop_btn)
        return btn_box

    def _build_run_page(self) -> Gtk.Box:
        page = vbox(10)

        # 0. Active Run Telemetry Card (front-and-center while running/paused)
        self.run_telemetry_card = vbox(8)
        self.run_telemetry_card.add_css_class("card")
        self.run_telemetry_card.set_visible(False)

        t_head = hbox(8)
        self.run_state_badge = make_label("实时跑步遥测", "section-title")
        self.run_state_badge.set_hexpand(True)
        t_head.append(self.run_state_badge)
        self.run_lap_lbl = make_label("第 1 圈", "brand-badge")
        t_head.append(self.run_lap_lbl)
        self.run_telemetry_card.append(t_head)

        self.run_progress_bar = Gtk.ProgressBar()
        self.run_progress_bar.add_css_class("run-progress")
        self.run_telemetry_card.append(self.run_progress_bar)

        tele_row1 = hbox(6)
        tele_row1.set_homogeneous(True)
        self.tele_dist_lbl = self._add_metric_tile(tele_row1, "已跑距离", "0 m")
        self.tele_time_lbl = self._add_metric_tile(tele_row1, "已用时间", "00:00")
        self.run_telemetry_card.append(tele_row1)

        tele_row2 = hbox(6)
        tele_row2.set_homogeneous(True)
        self.tele_pace_lbl = self._add_metric_tile(tele_row2, "实时配速", format_pace(self.speed_kmh))
        self.tele_eta_lbl = self._add_metric_tile(tele_row2, "本圈剩余", "00:00")
        self.run_telemetry_card.append(tele_row2)
        page.append(self.run_telemetry_card)

        # 1. Route Builder Card
        route_card = vbox(8)
        route_card.add_css_class("card")

        r_head = hbox(6)
        r_head.append(make_label("运动模式与路线规划", "section-title"))
        sp = Gtk.Box()
        sp.set_hexpand(True)
        r_head.append(sp)
        r_head.append(make_label("右键节点可删除", "muted-note"))
        route_card.append(r_head)

        # Transport mode switcher (run / bike / drive)
        transport_seg = hbox(4)
        transport_seg.add_css_class("segmented")
        transport_seg.set_homogeneous(True)
        self.transport_buttons: dict[str, Gtk.ToggleButton] = {}
        first_tbtn = None
        for key, meta in TRANSPORT_MODES.items():
            b = Gtk.ToggleButton(label=str(meta["label"]))
            if first_tbtn is None:
                first_tbtn = b
            else:
                b.set_group(first_tbtn)
            b.set_active(key == self.transport_mode)
            b.connect("toggled", self._on_transport_toggled, key)
            self.transport_buttons[key] = b
            transport_seg.append(b)
        route_card.append(transport_seg)

        # 3-column route summary tiles
        metrics_row = hbox(6)
        metrics_row.set_homogeneous(True)
        self.route_dist_lbl = self._add_metric_tile(metrics_row, "路线总长", "0 m")
        self.route_eta_lbl = self._add_metric_tile(metrics_row, "预计用时", "00:00")
        self.route_pts_lbl = self._add_metric_tile(metrics_row, "路径节点", "0")
        route_card.append(metrics_row)

        # Route tool strip
        tools = hbox(6)
        tools.set_homogeneous(True)
        self.undo_btn = self._tool_chip("undo", "撤销", self._undo_waypoint)
        self.close_loop_btn = self._tool_chip("loop", "闭合", self._close_loop)
        self.clear_route_btn = self._tool_chip("trash", "清空", self._clear_route)
        self.import_gpx_btn = self._tool_chip("upload", "导入", self._import_gpx)
        self.export_gpx_btn = self._tool_chip("download", "导出", self._export_gpx)
        for b in (self.undo_btn, self.close_loop_btn, self.clear_route_btn, self.import_gpx_btn, self.export_gpx_btn):
            tools.append(b)
        route_card.append(tools)

        # Snap to road switch
        snap_row = hbox(8)
        snap_txt = vbox(1)
        snap_txt.set_hexpand(True)
        snap_txt.append(make_label("贴合真实道路 / 步道", "place-title"))
        snap_txt.append(make_label("自动沿街道规划路线，离线时回退直线", "muted-note"))
        snap_row.append(snap_txt)
        self.snap_switch = Gtk.Switch()
        self.snap_switch.add_css_class("modern-switch")
        self.snap_switch.set_valign(Gtk.Align.CENTER)
        self.snap_switch.set_active(self.snap_to_road)
        self.snap_switch.connect("notify::active", self._on_snap_toggled)
        snap_row.append(self.snap_switch)
        route_card.append(snap_row)

        # Quick Auto-Loop Generator (rebuilt dynamically per transport mode)
        auto_box = vbox(5)
        auto_head = hbox(6)
        auto_head.append(self._register_icon(icon_widget("sparkles", 14), "sparkles", 14, "accent"))
        auto_head.append(make_label("一键生成周边环线（按当前出行方式匹配路网）", "muted-note"))
        auto_box.append(auto_head)

        self.gen_row = hbox(5)
        self.gen_row.set_homogeneous(True)
        self.gen_buttons: list[Gtk.Button] = []
        auto_box.append(self.gen_row)
        route_card.append(auto_box)
        page.append(route_card)

        # 2. Pace, Auto-Stop & Realism Card
        pace_card = vbox(8)
        pace_card.add_css_class("card")

        p_head = hbox(8)
        p_head.append(make_label("速度、目标与拟真控制", "section-title"))
        sp2 = Gtk.Box()
        sp2.set_hexpand(True)
        p_head.append(sp2)
        self.speed_label = make_label(f"{self.speed_kmh:.1f} km/h", "speed-sub")
        p_head.append(self.speed_label)
        pace_card.append(p_head)

        self.pace_label = make_label(format_speed_metric(self.speed_kmh, self.transport_mode), "pace-hero")
        pace_card.append(self.pace_label)

        # Speed slider (live adjustable, range adapts to run/bike/drive)
        t_cfg = TRANSPORT_MODES.get(self.transport_mode, TRANSPORT_MODES["run"])
        self.speed_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, float(t_cfg["min_speed"]), float(t_cfg["max_speed"]), 0.1
        )
        self.speed_scale.add_css_class("pace-slider")
        self.speed_scale.set_draw_value(False)
        self.speed_scale.set_value(self.speed_kmh)
        self.speed_scale.connect("value-changed", self._on_speed_changed)
        pace_card.append(self.speed_scale)

        # Speed preset chips (rebuilt per transport mode)
        self.preset_row = hbox(6)
        self.preset_row.set_homogeneous(True)
        self.speed_chips: list[tuple[Gtk.Button, float]] = []
        pace_card.append(self.preset_row)

        # Loop mode segmented control
        loop_seg = hbox(4)
        loop_seg.add_css_class("segmented")
        loop_seg.set_homogeneous(True)
        self.loop_buttons: dict[str, Gtk.ToggleButton] = {}
        first_loop_btn = None
        for key, label in [("once", "单程到达"), ("loop", "环形循环"), ("pingpong", "往返折返")]:
            b = Gtk.ToggleButton(label=label)
            if first_loop_btn is None:
                first_loop_btn = b
            else:
                b.set_group(first_loop_btn)
            b.set_active(key == self.loop_mode)
            b.connect("toggled", self._on_loop_mode_toggled, key)
            self.loop_buttons[key] = b
            loop_seg.append(b)
        pace_card.append(loop_seg)

        # Target Auto-Stop Box
        goal_box = vbox(6)
        goal_box.add_css_class("goal-box")
        goal_box.append(make_label("目标自动停表（0 表示不限）", "section-title"))
        goal_inputs = hbox(8)
        goal_inputs.set_homogeneous(True)

        dist_col = vbox(3)
        dist_col.append(make_label("目标距离 (km)", "metric-label"))
        self.target_dist_spin = Gtk.SpinButton.new_with_range(0.0, 500.0, 0.1)
        self.target_dist_spin.set_digits(1)
        self.target_dist_spin.add_css_class("goal-spin")
        self.target_dist_spin.set_value(round(self.target_distance_m / 1000.0, 2))
        self.target_dist_spin.connect("value-changed", self._on_goal_spin_changed)
        dist_col.append(self.target_dist_spin)
        goal_inputs.append(dist_col)

        dur_col = vbox(3)
        dur_col.append(make_label("目标时长 (分钟)", "metric-label"))
        self.target_min_spin = Gtk.SpinButton.new_with_range(0.0, 600.0, 1.0)
        self.target_min_spin.set_digits(0)
        self.target_min_spin.add_css_class("goal-spin")
        self.target_min_spin.set_value(round(self.target_duration_s / 60.0))
        self.target_min_spin.connect("value-changed", self._on_goal_spin_changed)
        dur_col.append(self.target_min_spin)
        goal_inputs.append(dur_col)
        goal_box.append(goal_inputs)

        goal_presets = hbox(5)
        goal_presets.set_homogeneous(True)
        self.goal_preset_btns: list[tuple[Gtk.Button, float, float]] = []
        for lbl, km, mins in [("不限", 0.0, 0.0), ("3 km", 3.0, 0.0), ("5 km", 5.0, 0.0), ("20 分钟", 0.0, 20.0)]:
            gb = Gtk.Button(label=lbl)
            gb.add_css_class("chip-btn")
            gb.connect("clicked", self._set_goal_preset, km, mins)
            self.goal_preset_btns.append((gb, km, mins))
            goal_presets.append(gb)
        goal_box.append(goal_presets)
        pace_card.append(goal_box)

        # Realism & Camera switches
        for title, initial, cb in [
            ("达成目标后自动恢复真实定位", self.auto_restore_on_target, self._on_auto_restore_toggled),
            ("拟真波动、起跑缓加速与 GPS 漂移", self.natural_variation, self._on_natural_toggled),
            ("多圈跑道自然偏移（防轨迹重合）", self.lap_lane_offset, self._on_lap_offset_toggled),
            ("模拟偶发等红灯 / 短暂喘息停顿", self.occasional_pause, self._on_occ_pause_toggled),
            ("地图视角跟随移动目标", self.follow_runner, self._on_follow_toggled),
        ]:
            row = hbox(8)
            lbl = make_label(title, "muted-note")
            lbl.set_hexpand(True)
            row.append(lbl)
            sw = Gtk.Switch()
            sw.add_css_class("modern-switch")
            sw.set_active(initial)
            sw.connect("notify::active", cb)
            row.append(sw)
            pace_card.append(row)

        page.append(pace_card)

        self._rebuild_transport_ui(reset_speed=False)
        self._highlight_goal_presets()
        return page

    def _build_run_ctas(self) -> Gtk.Box:
        run_btns = vbox(8)
        self.run_start_btn = Gtk.Button()
        self.run_start_btn.add_css_class("cta-primary")
        rs_inner = hbox(8)
        rs_inner.set_halign(Gtk.Align.CENTER)
        rs_inner.append(self._register_icon(icon_widget("play", 15, "#ffffff"), "play", 15, "white"))
        verb = TRANSPORT_UI.get(self.transport_mode, TRANSPORT_UI["run"])["verb"]
        self.run_start_label = make_label(f"开始模拟{verb}")
        rs_inner.append(self.run_start_label)
        self.run_start_btn.set_child(rs_inner)
        self.run_start_btn.connect("clicked", self._start_run)
        run_btns.append(self.run_start_btn)

        self.run_pause_btn = Gtk.Button()
        self.run_pause_btn.add_css_class("cta-amber")
        self.run_pause_icon = self._register_icon(icon_widget("pause", 15, "#ffffff"), "pause", 15, "white")
        self.run_pause_label = make_label("暂停跑步")
        rp_inner = hbox(8)
        rp_inner.set_halign(Gtk.Align.CENTER)
        rp_inner.append(self.run_pause_icon)
        rp_inner.append(self.run_pause_label)
        self.run_pause_btn.set_child(rp_inner)
        self.run_pause_btn.set_visible(False)
        self.run_pause_btn.connect("clicked", self._toggle_pause_run)
        run_btns.append(self.run_pause_btn)

        self.run_stop_btn = Gtk.Button(label="停止并恢复真实定位")
        self.run_stop_btn.add_css_class("cta-tonal")
        self.run_stop_btn.connect("clicked", self._stop_simulation)
        run_btns.append(self.run_stop_btn)
        return run_btns

    def _build_live_hud(self) -> Gtk.Box:
        bar = hbox(14)
        bar.add_css_class("hud-bar")

        left = vbox(2)
        self.hud_status_lbl = make_label("模拟跑步中", "section-title")
        self.hud_metrics_lbl = make_label("0 m · 5'30\"/km · 00:00", "place-title")
        left.append(self.hud_status_lbl)
        left.append(self.hud_metrics_lbl)
        bar.append(left)

        self.hud_pause_btn = Gtk.Button()
        self.hud_pause_btn.add_css_class("chip-btn")
        self.hud_pause_icon = self._register_icon(icon_widget("pause", 14), "pause", 14)
        self.hud_pause_btn.set_child(self.hud_pause_icon)
        self.hud_pause_btn.set_tooltip_text("暂停 / 继续")
        self.hud_pause_btn.connect("clicked", self._toggle_pause_run)
        bar.append(self.hud_pause_btn)

        stop_btn = Gtk.Button()
        stop_btn.add_css_class("cta-danger")
        stop_inner = hbox(5)
        stop_inner.append(self._register_icon(icon_widget("stop", 13, "#f87171"), "stop", 13, "danger"))
        stop_inner.append(make_label("结束"))
        stop_btn.set_child(stop_inner)
        stop_btn.connect("clicked", self._stop_simulation)
        bar.append(stop_btn)
        return bar

    def _add_metric_tile(self, container: Gtk.Box, title: str, initial: str) -> Gtk.Label:
        tile = vbox(2)
        tile.add_css_class("metric-tile")
        tile.append(make_label(title, "metric-label"))
        val = make_label(initial, "metric-value")
        tile.append(val)
        container.append(tile)
        return val

    def _tool_chip(self, icon_name: str, text: str, callback) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("chip-btn")
        box = vbox(2)
        box.set_halign(Gtk.Align.CENTER)
        img = self._register_icon(icon_widget(icon_name, 14), icon_name, 14, "muted")
        img.set_halign(Gtk.Align.CENTER)
        lbl = make_label(text, "metric-label")
        lbl.set_halign(Gtk.Align.CENTER)
        box.append(img)
        box.append(lbl)
        btn.set_child(box)
        btn.connect("clicked", callback)
        return btn

    # ---------- Dock / Map Controls ----------

    def _set_dock_collapsed(self, collapsed: bool) -> None:
        self.dock_collapsed = collapsed
        self.dock.set_visible(not collapsed)
        self.expand_btn.set_visible(collapsed)
        self.map_note.set_margin_start(156 if collapsed else 424)
        self.hud_bar.set_margin_start(0 if collapsed else 418)

    def _on_map_style_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active():
            return
        self.prefs["map_style"] = key
        save_prefs(self.prefs)
        self.map.set_style(key)
        meta = MAP_STYLES[key]
        self.attribution.set_label(meta["credit"])
        self.attribution.set_uri(meta["credit_url"])

    def _on_mode_toggled(self, btn: Gtk.ToggleButton, mode: str) -> None:
        if not btn.get_active() or self.mode == mode:
            return
        self.mode = mode
        self.mode_stack.set_visible_child_name(mode)
        self.cta_stack.set_visible_child_name(mode)
        self.map.set_mode(mode)
        self._update_context_hint()
        self._update_controls()

    def _recenter_map(self, _btn) -> None:
        inset = 0.0 if self.dock_collapsed else 410.0
        if self.mode == "run":
            if self.simulation.mode == "running" and self.simulation.run_snapshot is not None:
                snap = self.simulation.run_snapshot
                self.map.center_on(snap.lat, snap.lon, zoom=max(15, self.map.zoom), left_inset=inset)
                return
            if self.route_path:
                self.map.fit_points(self.route_path, left_inset=inset)
                return
        if self.selected is not None:
            self.map.center_on(self.selected["lat"], self.selected["lon"], zoom=max(14, self.map.zoom), left_inset=inset)

    def _on_tile_state(self, text: str) -> bool:
        if not self.closing and hasattr(self, "map_note"):
            if text:
                self.map_note.set_text(text)
                self.map_note.set_visible(True)
            else:
                self._update_context_hint()
        return GLib.SOURCE_REMOVE

    def _transport_verb(self, mode: str | None = None) -> str:
        key = mode or self.transport_mode
        return str(TRANSPORT_UI.get(key, TRANSPORT_UI["run"])["verb"])

    def _update_context_hint(self) -> None:
        if self.map.tile_state:
            self.map_note.set_text(self.map.tile_state)
            self.map_note.set_visible(True)
            return
        verb = self._transport_verb()
        if self.mode == "pin":
            hint = "点击地图任意位置选择传送坐标"
        elif self.simulation.mode == "running":
            hint = f"模拟{verb}进行中 · 可实时拖动左侧速度滑块"
        else:
            hint = f"点击地图添加{verb}节点 · 拖动节点微调 · 右键删除"
        self.map_note.set_text(hint)
        self.map_note.set_visible(True)

    def _message(self, text: str, warn: bool = False) -> None:
        self.feedback.set_text(text)
        self.feedback.set_visible(bool(text))
        if warn:
            self.feedback.add_css_class("feedback-warn")
        else:
            self.feedback.remove_css_class("feedback-warn")

    # ---------- Search ----------

    def _toggle_search_provider(self, _btn) -> None:
        self.search_provider = "osm" if self.search_provider == "cn" else "cn"
        self.prefs["search_provider"] = self.search_provider
        save_prefs(self.prefs)
        self.search_src_btn.set_label("国内" if self.search_provider == "cn" else "OSM")

    def _on_search(self, _widget) -> None:
        query = self.entry.get_text().strip()
        if self.searching or not query:
            return
        self.searching = True
        self.search_btn.set_sensitive(False)
        self._clear_box(self.results_card)
        self.results_card.append(make_label("正在搜索地点…", "muted-note"))
        self.results_card.set_visible(True)
        prov = self.search_provider
        spawn_worker(
            lambda: self.search.search(query, provider=prov),
            lambda places, err: self._search_done(query, places, err),
        )

    def _search_done(self, query: str, places, error) -> bool:
        if self.closing:
            return GLib.SOURCE_REMOVE
        self.searching = False
        self.search_btn.set_sensitive(True)
        self._clear_box(self.results_card)
        if query != self.entry.get_text().strip():
            self.results_card.set_visible(False)
            return GLib.SOURCE_REMOVE
        if error or not places:
            msg = "搜索失败，请检查网络连接" if error else "没有找到匹配的地点，可切换搜索源或粘贴「纬度,经度」"
            self.results_card.append(make_label(msg, "muted-note"))
        else:
            head = hbox(6)
            src_lbl = "国内" if self.search_provider == "cn" else "OSM"
            head.append(make_label(f"搜索结果（{src_lbl}）", "metric-label"))
            s = Gtk.Box()
            s.set_hexpand(True)
            head.append(s)
            close_res = Gtk.Button()
            close_res.add_css_class("icon-btn")
            close_res.set_child(icon_widget("close", 13, self._icon_color("muted")))
            close_res.connect("clicked", lambda _: self.results_card.set_visible(False))
            head.append(close_res)
            self.results_card.append(head)

            for place in places:
                btn = Gtk.Button()
                btn.add_css_class("search-result-btn")
                lbl = make_label(place["name"], ellipsize=True)
                lbl.set_max_width_chars(34)
                btn.set_child(lbl)
                btn.set_tooltip_text(place["name"])
                btn.connect("clicked", self._pick_search_result, place)
                self.results_card.append(btn)
        self.results_card.set_visible(True)
        return GLib.SOURCE_REMOVE

    def _pick_search_result(self, _btn, place: dict) -> None:
        self.results_card.set_visible(False)
        inset = 0.0 if self.dock_collapsed else 410.0
        self.map.center_on(place["lat"], place["lon"], zoom=15, animate=True, left_inset=inset)
        self._select(place, center=False)
        self.entry.set_text(place["name"])

    # ---------- Pin Mode ----------

    def _on_map_pick(self, lat: float, lon: float) -> None:
        self._select({"lat": lat, "lon": lon, "name": "地图选点"}, center=False)
        # If static simulation is already active, jump immediately on the existing tunnel.
        if self.simulation.mode == "static" and not self.busy:
            self._start_pin(None)

    def _select(self, place: dict, center: bool = False) -> None:
        self.selected = place
        lat, lon = place["lat"], place["lon"]
        self.place_name.set_text(place["name"])
        self.coordinates.set_text(f"{lat:.5f}, {lon:.5f}")
        self.map.set_marker(lat, lon)
        if center:
            inset = 0.0 if self.dock_collapsed else 410.0
            self.map.center_on(lat, lon, zoom=15, animate=True, left_inset=inset)
            self.results_card.set_visible(False)
        self._message("")
        self._update_controls()

    def _copy_coords(self, _btn) -> None:
        if self.selected is None:
            return
        text = f'{self.selected["lat"]:.6f}, {self.selected["lon"]:.6f}'
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            set_icon(self.copy_icon, "check", 13, self._icon_color("accent"))
            self.copy_label.set_text("已复制")
            GLib.timeout_add(1400, self._reset_copy_badge)

    def _reset_copy_badge(self) -> bool:
        if not self.closing:
            set_icon(self.copy_icon, "copy", 13, self._icon_color("muted"))
            self.copy_label.set_text("复制坐标")
        return GLib.SOURCE_REMOVE

    def _use_pin_as_run_start(self, _btn) -> None:
        if self.selected is None:
            return
        if self.simulation.mode == "running":
            self._message("请先停止当前跑步后再修改起点", warn=True)
            return
        pt = (self.selected["lat"], self.selected["lon"])
        self.waypoints = [pt]
        self._rebuild_route(fit=False)
        self.mode_run_btn.set_active(True)
        inset = 0.0 if self.dock_collapsed else 410.0
        self.map.center_on(pt[0], pt[1], zoom=max(15, self.map.zoom), animate=True, left_inset=inset)

    def _render_history(self) -> None:
        self._clear_box(self.recents_box)
        self._history_icons.clear()
        if not self.history:
            self.recents_box.append(make_label("开始定位后，常用地点会保存在这里", "muted-note"))
            return
        for index, place in enumerate(self.history):
            row = hbox(4)
            row.add_css_class("recent-item")

            pick = Gtk.Button()
            pick.add_css_class("recent-row-btn")
            pick.set_hexpand(True)
            info = vbox(2)
            name_lbl = make_label(place["name"], ellipsize=True)
            name_lbl.set_max_width_chars(27)
            coord_lbl = make_label(f'{place["lat"]:.5f}, {place["lon"]:.5f}', "muted-note")
            info.append(name_lbl)
            info.append(coord_lbl)
            pick.set_child(info)
            pick.set_tooltip_text(place["name"])
            pick.connect("clicked", lambda _b, p=place: self._select(p, center=True))

            rem = Gtk.Button()
            rem.add_css_class("icon-btn")
            rem.set_valign(Gtk.Align.CENTER)
            rem.set_tooltip_text("删除此记录")
            rem.set_child(self._themed_icon("close", 14, "muted", bucket=self._history_icons))
            rem.connect("clicked", lambda _b, i=index: self._remove_recent(i))

            row.append(pick)
            row.append(rem)
            self.recents_box.append(row)

    def _remove_recent(self, index: int) -> None:
        entries = self.history[:index] + self.history[index + 1 :]
        try:
            save_history(entries)
        except OSError:
            self._message("无法保存最近使用记录", warn=True)
            return
        self.history = entries
        self._render_history()

    def _record_recent(self, place: dict) -> None:
        key = (round(place["lat"], 5), round(place["lon"], 5))
        history = [place] + [
            entry for entry in self.history
            if (round(entry["lat"], 5), round(entry["lon"], 5)) != key
        ]
        self.history = history[:RECENT_LIMIT]
        self._render_history()
        try:
            save_history(self.history)
        except OSError:
            pass

    def _start_pin(self, _btn) -> None:
        if self.busy or self.selected is None:
            return
        place = self.selected
        self.busy = True
        self._update_controls()
        self._message("正在启动模拟定位…")
        spawn_worker(
            lambda: self.simulation.start(place["lat"], place["lon"]),
            lambda _res, err: self._pin_started(place, err),
        )

    def _pin_started(self, place: dict, error) -> bool:
        self.busy = False
        if error:
            self._message(f"无法启动模拟定位：{error}", warn=True)
        else:
            self.needs_restore = True
            self.map.set_pin_pulsing(True)
            self._record_recent(place)
            self._message("")
        self._update_controls()
        self._refresh_device_labels()
        if self.close_requested:
            self._on_close()
        return GLib.SOURCE_REMOVE

    # ---------- Running Mode ----------

    def _on_waypoint_add(self, lat: float, lon: float) -> None:
        if self.simulation.mode == "running":
            return
        self.waypoints.append((lat, lon))
        self._rebuild_route(fit=False)

    def _on_waypoint_drag(self, idx: int, lat: float, lon: float, finished: bool) -> None:
        if self.simulation.mode == "running" or not (0 <= idx < len(self.waypoints)):
            return
        was_closed = (
            len(self.waypoints) >= 3
            and haversine_distance(*self.waypoints[0], *self.waypoints[-1]) < 8.0
        )
        self.waypoints[idx] = (lat, lon)
        if was_closed and idx == 0:
            self.waypoints[-1] = (lat, lon)
        # During drag, preview raw segments immediately; on release, snap to road if enabled.
        self._rebuild_route(fit=False, allow_snap=finished)

    def _on_waypoint_remove(self, idx: int) -> None:
        if self.simulation.mode == "running" or not (0 <= idx < len(self.waypoints)):
            return
        self.waypoints.pop(idx)
        self._rebuild_route(fit=False)

    def _undo_waypoint(self, _btn) -> None:
        if self.simulation.mode == "running" or not self.waypoints:
            return
        self.waypoints.pop()
        self._rebuild_route(fit=False)

    def _close_loop(self, _btn) -> None:
        if self.simulation.mode == "running" or len(self.waypoints) < 2:
            return
        if haversine_distance(*self.waypoints[0], *self.waypoints[-1]) >= 8.0:
            self.waypoints.append(self.waypoints[0])
            self._rebuild_route(fit=False)

    def _clear_route(self, _btn) -> None:
        if self.simulation.mode == "running":
            return
        self.waypoints = []
        self.route_path = []
        self.route_track = RouteTrack([])
        self.map.set_route([], [], [])
        self._refresh_route_metrics()
        self._update_controls()
        self._message("")

    def _on_snap_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.snap_to_road = switch.get_active()
        self.prefs["snap_to_road"] = self.snap_to_road
        save_prefs(self.prefs)
        if self.simulation.mode != "running" and len(self.waypoints) >= 2:
            self._rebuild_route(fit=False)

    def _rebuild_route(self, fit: bool = False, allow_snap: bool = True) -> None:
        waypoints = list(self.waypoints)
        self.route_generation_seq += 1
        seq = self.route_generation_seq

        if len(waypoints) < 2:
            self.route_path = list(waypoints)
            self.route_track = RouteTrack(self.route_path)
            self.map.set_route(waypoints, self.route_path, [])
            self._refresh_route_metrics()
            self._update_controls()
            return

        if not self.snap_to_road or not allow_snap:
            self.route_path = list(waypoints)
            self.route_track = RouteTrack(self.route_path)
            self.map.set_route(waypoints, self.route_path, self.route_track.milestone_markers())
            self._refresh_route_metrics()
            self._update_controls()
            if fit:
                self.map.fit_points(self.route_path, left_inset=0.0 if self.dock_collapsed else 410.0)
            return

        # Show straight preview immediately while OSRM snaps in background
        self.route_path = list(waypoints)
        self.route_track = RouteTrack(self.route_path)
        self.map.set_route(waypoints, self.route_path, [])
        self._refresh_route_metrics()
        self._update_controls()

        self.snapping_route = True
        profile = transport_osrm_profile(self.transport_mode)
        spawn_worker(
            lambda: self.router.snap(waypoints, profile=profile),
            lambda path, err: self._route_snapped(seq, waypoints, path, err, fit),
        )

    def _route_snapped(self, seq: int, waypoints: list[tuple[float, float]], path, error, fit: bool) -> bool:
        if self.closing or seq != self.route_generation_seq:
            return GLib.SOURCE_REMOVE
        self.snapping_route = False
        if error or not path:
            self.route_path = list(waypoints)
            self._message("道路规划不可用，已使用直线连接节点", warn=True)
        else:
            self.route_path = path
            self._message("")
        self.route_track = RouteTrack(self.route_path)
        self.map.set_route(waypoints, self.route_path, self.route_track.milestone_markers())
        self._refresh_route_metrics()
        self._update_controls()
        if fit and self.route_path:
            self.map.fit_points(self.route_path, left_inset=0.0 if self.dock_collapsed else 410.0)
        return GLib.SOURCE_REMOVE

    def _anchor_point(self) -> tuple[float, float]:
        if self.waypoints:
            return self.waypoints[0]
        if self.selected is not None:
            return self.selected["lat"], self.selected["lon"]
        return self.map.get_center_wgs84()

    def _generate_loop(self, _btn, target_distance_m: float, kind: str) -> None:
        if self.simulation.mode == "running":
            return
        anchor_lat, anchor_lon = self._anchor_point()
        self.route_generation_seq += 1
        seq = self.route_generation_seq

        if kind == "oval":
            oval = generate_oval_track(anchor_lat, anchor_lon, target_distance_m=target_distance_m)
            # Keep 6 control handles visually clean while drawing the full smooth oval path
            self.waypoints = oval[::4] + [oval[0]]
            self.route_path = oval
            self.route_track = RouteTrack(oval)
            self.map.set_route(self.waypoints, self.route_path, self.route_track.milestone_markers(200.0))
            self._refresh_route_metrics()
            self._update_controls()
            self.map.fit_points(self.route_path, left_inset=0.0 if self.dock_collapsed else 410.0)
            self._message(f"已生成 {format_distance(self.route_track.total_distance_m)} 操场跑道")
            return

        self.snapping_route = True
        self._update_controls()
        profile = transport_osrm_profile(self.transport_mode)
        self._message(f"正在沿路网生成 {format_distance(target_distance_m)} 环线…")
        spawn_worker(
            lambda: generate_road_loop(anchor_lat, anchor_lon, target_distance_m, self.router, profile=profile),
            lambda res, err: self._loop_generated(seq, res, err),
        )

    def _loop_generated(self, seq: int, result, error) -> bool:
        if self.closing or seq != self.route_generation_seq:
            return GLib.SOURCE_REMOVE
        self.snapping_route = False
        if error or not result:
            self._message(f"环线生成失败：{error}", warn=True)
            self._update_controls()
            return GLib.SOURCE_REMOVE
        waypoints, path, snapped = result
        self.waypoints = waypoints
        self.route_path = path
        self.route_track = RouteTrack(path)
        self.map.set_route(waypoints, path, self.route_track.milestone_markers())
        self._refresh_route_metrics()
        self._update_controls()
        self.map.fit_points(path, left_inset=0.0 if self.dock_collapsed else 410.0)
        note = "已生成贴合道路环线" if snapped else "离线模式：已生成几何环线"
        self._message(f"{note}（{format_distance(self.route_track.total_distance_m)}）", warn=not snapped)
        return GLib.SOURCE_REMOVE

    def _import_gpx(self, _btn) -> None:
        if self.simulation.mode == "running":
            return
        dialog = Gtk.FileDialog(title="导入 GPX 跑步路线")
        flt = Gtk.FileFilter()
        flt.set_name("GPX 轨迹文件 (*.gpx)")
        flt.add_pattern("*.gpx")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(flt)
        dialog.set_filters(filters)
        dialog.open(self, None, self._on_import_gpx_done)

    def _on_import_gpx_done(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        if file is None or file.get_path() is None:
            return
        try:
            pts = parse_gpx(file.get_path())
        except Exception as exc:
            self._message(f"GPX 导入失败：{exc}", warn=True)
            return
        # Sample up to ~10 visual waypoint handles if GPX has hundreds of track points
        if len(pts) > 12:
            step = max(1, len(pts) // 8)
            handles = pts[::step]
            if handles[-1] != pts[-1]:
                handles.append(pts[-1])
        else:
            handles = list(pts)
        self.route_generation_seq += 1
        self.waypoints = handles
        self.route_path = pts
        self.route_track = RouteTrack(pts)
        self.map.set_route(handles, pts, self.route_track.milestone_markers())
        self._refresh_route_metrics()
        self._update_controls()
        self.map.fit_points(pts, left_inset=0.0 if self.dock_collapsed else 410.0)
        self._message(f"已导入 GPX 路线（{format_distance(self.route_track.total_distance_m)}）")

    def _export_gpx(self, _btn) -> None:
        if not self.route_track.valid_for_run:
            return
        dialog = Gtk.FileDialog(title="导出 GPX 跑步路线")
        dialog.set_initial_name("xingtu-run.gpx")
        dialog.save(self, None, self._on_export_gpx_done)

    def _on_export_gpx_done(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return
        if file is None or file.get_path() is None:
            return
        try:
            export_gpx(file.get_path(), self.route_track.points, speed_kmh=self.speed_kmh)
            self._message("GPX 路线已导出")
        except Exception as exc:
            self._message(f"导出失败：{exc}", warn=True)

    # ---------- Speed, Transport, Targets & Physics Controls ----------

    def _on_transport_toggled(self, btn: Gtk.ToggleButton, mode: str) -> None:
        if not btn.get_active() or mode == self.transport_mode:
            return
        if self.simulation.mode == "running":
            return
        self.transport_mode = mode
        self.prefs["transport_mode"] = mode
        save_prefs(self.prefs)
        self._rebuild_transport_ui(reset_speed=True)
        self._update_context_hint()
        if len(self.waypoints) >= 2 and self.snap_to_road:
            self._rebuild_route(fit=False)

    def _rebuild_transport_ui(self, reset_speed: bool = False) -> None:
        t_cfg = TRANSPORT_MODES.get(self.transport_mode, TRANSPORT_MODES["run"])
        ui_cfg = TRANSPORT_UI.get(self.transport_mode, TRANSPORT_UI["run"])
        min_v = float(t_cfg["min_speed"])
        max_v = float(t_cfg["max_speed"])
        step_v = 1.0 if self.transport_mode == "drive" else 0.1

        self._updating_speed_ui = True
        self.speed_scale.set_range(min_v, max_v)
        self.speed_scale.set_increments(step_v, step_v * 5.0)
        self._updating_speed_ui = False

        # Rebuild speed preset chips
        self._clear_box(self.preset_row)
        self.speed_chips = []
        for title, val in ui_cfg["presets"]:
            b = Gtk.Button(label=f"{title} {val:g}")
            b.add_css_class("chip-btn")
            b.connect("clicked", self._set_speed_preset, val)
            self.speed_chips.append((b, val))
            self.preset_row.append(b)

        # Rebuild quick loop buttons
        self._clear_box(self.gen_row)
        self.gen_buttons = []
        editable = (not self.busy) and (self.simulation.mode != "running")
        for label, dist_m, kind in ui_cfg["loops"]:
            b = Gtk.Button(label=label)
            b.add_css_class("chip-btn")
            b.set_sensitive(editable)
            b.connect("clicked", self._generate_loop, dist_m, kind)
            self.gen_buttons.append(b)
            self.gen_row.append(b)

        start_lbl = getattr(self, "run_start_label", None)
        if start_lbl is not None:
            start_lbl.set_text(f"开始模拟{ui_cfg['verb']}")

        next_speed = float(t_cfg["default_speed"]) if reset_speed else max(min_v, min(max_v, self.speed_kmh))
        self._apply_speed(next_speed, sync_slider=True)

    def _on_speed_changed(self, scale: Gtk.Scale) -> None:
        if self._updating_speed_ui:
            return
        self._apply_speed(round(scale.get_value(), 1), sync_slider=False)

    def _set_speed_preset(self, _btn, value: float) -> None:
        self._apply_speed(value, sync_slider=True)

    def _apply_speed(self, speed_kmh: float, sync_slider: bool) -> None:
        t_cfg = TRANSPORT_MODES.get(self.transport_mode, TRANSPORT_MODES["run"])
        self.speed_kmh = max(float(t_cfg["min_speed"]), min(float(t_cfg["max_speed"]), float(speed_kmh)))
        self.prefs["speed_kmh"] = self.speed_kmh
        save_prefs(self.prefs)
        if sync_slider:
            self._updating_speed_ui = True
            self.speed_scale.set_value(self.speed_kmh)
            self._updating_speed_ui = False
        if self.transport_mode == "run":
            self.speed_label.set_text(f"{self.speed_kmh:.1f} km/h")
            self.pace_label.set_text(format_pace(self.speed_kmh))
        else:
            self.speed_label.set_text(f"{t_cfg['label']}模式 · {format_pace(self.speed_kmh)}")
            self.pace_label.set_text(f"{self.speed_kmh:.1f} km/h")
        self._highlight_speed_chips()
        self._refresh_route_metrics()
        self.simulation.set_run_speed(self.speed_kmh)

    def _highlight_speed_chips(self) -> None:
        for btn, val in self.speed_chips:
            if abs(self.speed_kmh - val) < 0.25:
                btn.add_css_class("active-chip")
            else:
                btn.remove_css_class("active-chip")

    def _on_goal_spin_changed(self, _spin) -> None:
        if self._updating_goal_ui:
            return
        self.target_distance_m = max(0.0, self.target_dist_spin.get_value() * 1000.0)
        self.target_duration_s = max(0.0, self.target_min_spin.get_value() * 60.0)
        self.prefs["target_distance_m"] = self.target_distance_m
        self.prefs["target_duration_s"] = self.target_duration_s
        save_prefs(self.prefs)
        self.simulation.set_run_targets(self.target_distance_m, self.target_duration_s)
        self._highlight_goal_presets()

    def _set_goal_preset(self, _btn, km: float, mins: float) -> None:
        self._updating_goal_ui = True
        self.target_dist_spin.set_value(km)
        self.target_min_spin.set_value(mins)
        self._updating_goal_ui = False
        self._on_goal_spin_changed(None)

    def _highlight_goal_presets(self) -> None:
        cur_km = self.target_distance_m / 1000.0
        cur_min = round(self.target_duration_s / 60.0)
        for btn, km, mins in self.goal_preset_btns:
            if abs(cur_km - km) < 0.05 and cur_min == int(mins):
                btn.add_css_class("active-chip")
            else:
                btn.remove_css_class("active-chip")

    def _on_loop_mode_toggled(self, btn: Gtk.ToggleButton, mode: str) -> None:
        if not btn.get_active():
            return
        self.loop_mode = mode
        self.prefs["loop_mode"] = mode
        save_prefs(self.prefs)
        self.simulation.set_run_loop_mode(mode)

    def _on_auto_restore_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.auto_restore_on_target = switch.get_active()
        self.prefs["auto_restore_on_target"] = self.auto_restore_on_target
        save_prefs(self.prefs)
        self.simulation.set_auto_restore_on_target(self.auto_restore_on_target)

    def _on_natural_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.natural_variation = switch.get_active()
        self.prefs["natural_variation"] = self.natural_variation
        save_prefs(self.prefs)
        self.simulation.set_natural_variation(self.natural_variation)

    def _on_lap_offset_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.lap_lane_offset = switch.get_active()
        self.prefs["lap_lane_offset"] = self.lap_lane_offset
        save_prefs(self.prefs)
        self.simulation.set_lap_lane_offset(self.lap_lane_offset)

    def _on_occ_pause_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.occasional_pause = switch.get_active()
        self.prefs["occasional_pause"] = self.occasional_pause
        save_prefs(self.prefs)
        self.simulation.set_occasional_pause(self.occasional_pause)

    def _on_follow_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        self.follow_runner = switch.get_active()
        self.prefs["follow_runner"] = self.follow_runner
        save_prefs(self.prefs)

    def _refresh_route_metrics(self) -> None:
        total = self.route_track.total_distance_m
        self.route_dist_lbl.set_text(format_distance(total))
        eta = total / max(0.5, self.speed_kmh / 3.6) if total > 0 else 0.0
        self.route_eta_lbl.set_text(format_duration(eta))
        self.route_pts_lbl.set_text(str(len(self.waypoints)))

    # ---------- Run Execution ----------

    def _start_run(self, _btn) -> None:
        if self.busy or not self.route_track.valid_for_run:
            return
        self.busy = True
        self._update_controls()
        verb = self._transport_verb()
        self._message(f"正在启动模拟{verb}…")
        track = self.route_track
        speed = self.speed_kmh
        loop_mode = self.loop_mode
        natural = self.natural_variation
        transport_mode = self.transport_mode
        target_dist = self.target_distance_m
        target_dur = self.target_duration_s
        auto_restore = self.auto_restore_on_target
        lap_offset = self.lap_lane_offset
        occ_pause = self.occasional_pause
        spawn_worker(
            lambda: self.simulation.start_run(
                track=track,
                speed_kmh=speed,
                loop_mode=loop_mode,
                natural_variation=natural,
                transport_mode=transport_mode,
                target_distance_m=target_dist,
                target_duration_s=target_dur,
                auto_restore_on_target=auto_restore,
                lap_lane_offset=lap_offset,
                occasional_pause=occ_pause,
            ),
            self._run_started,
        )

    def _run_started(self, snap: RunSnapshot | None, error) -> bool:
        self.busy = False
        if error:
            self._message(f"无法启动模拟{self._transport_verb()}：{error}", warn=True)
        else:
            self.needs_restore = True
            self.map.set_pin_pulsing(False)
            self.map.set_route_editable(False)
            if snap is not None:
                self._apply_run_snapshot(snap)
            self._message("")
        self._update_controls()
        self._refresh_device_labels()
        self._update_context_hint()
        if self.close_requested:
            self._on_close()
        return GLib.SOURCE_REMOVE

    def _maybe_schedule_sponsor_prompt(self, snap: RunSnapshot | None, had_sent: bool, auto_finished: bool) -> None:
        if snap is None or self.closing or self.close_requested:
            return
        show = maybe_prompt_sponsor_after_run(
            self.prefs,
            had_sent=had_sent,
            covered_distance_m=snap.covered_distance_m,
            elapsed_s=snap.elapsed_s,
            auto_finished=auto_finished,
        )
        save_prefs(self.prefs)
        if show:
            ctx = {
                "covered_distance_m": float(snap.covered_distance_m),
                "elapsed_s": float(snap.elapsed_s),
                "transport_mode": str(snap.transport_mode or self.transport_mode),
            }
            GLib.timeout_add(900, self._show_auto_sponsor_prompt, ctx)

    def _show_auto_sponsor_prompt(self, ctx: dict) -> bool:
        if self.closing or self.close_requested:
            return GLib.SOURCE_REMOVE
        for w in (self._terms_window, self._guide_window, self._wifi_window, self._update_window):
            if w is not None and w.is_visible():
                return GLib.SOURCE_REMOVE
        self._open_sponsor_dialog(auto_context=ctx)
        return GLib.SOURCE_REMOVE

    def _on_auto_finish(self, snap: RunSnapshot, cleared: bool) -> bool:
        if self.closing:
            return GLib.SOURCE_REMOVE
        had_sent = bool(self.simulation.run_had_sent)
        if cleared:
            self.needs_restore = False
        self.map.set_pin_pulsing(False)
        self.map.set_runner_state(False)
        self.map.set_route_editable(True)
        reason = getattr(snap, "finish_reason", "") or (snap if isinstance(snap, str) else "已完成模拟路线")
        msg = f"{reason}，已自动停止并恢复真实定位" if cleared else f"{reason}，已自动停止模拟"
        self._message(msg, warn=False)
        self._update_controls()
        self._refresh_device_labels()
        self._update_context_hint()
        if isinstance(snap, RunSnapshot):
            self._maybe_schedule_sponsor_prompt(snap, had_sent=had_sent, auto_finished=True)
        return GLib.SOURCE_REMOVE

    def _toggle_pause_run(self, _btn) -> None:
        runner = self.simulation.runner
        if runner is None:
            return
        if runner.state == "running":
            self.simulation.pause_run()
        elif runner.state == "paused":
            self.simulation.resume_run()

    def _on_run_tick(self, snap: RunSnapshot) -> bool:
        if not self.closing and self.simulation.mode == "running":
            self._apply_run_snapshot(snap)
        return GLib.SOURCE_REMOVE

    def _apply_run_snapshot(self, snap: RunSnapshot) -> None:
        completed, remaining = self.route_track.split_at(snap.lap_distance_m)
        if snap.reverse:
            completed, remaining = remaining, completed
        self.map.set_runner_state(
            active=True,
            paused=(snap.state != "running" or snap.micro_pause),
            lat=snap.lat,
            lon=snap.lon,
            bearing=snap.bearing_deg,
            completed_path=completed,
            remaining_path=remaining,
        )
        if self.follow_runner and snap.state == "running":
            inset = 0.0 if self.dock_collapsed else 410.0
            self.map.center_on(snap.lat, snap.lon, animate=True, left_inset=inset)

        verb = self._transport_verb(snap.transport_mode)
        state_title = {
            "running": "⏸ 模拟等灯/停顿" if snap.micro_pause else f"● 模拟{verb}中",
            "paused": f"⏸ 已暂停{verb}",
            "finished": f"✓ {snap.finish_reason}" if snap.finish_reason else "✓ 已到达终点",
        }.get(snap.state, f"实时{verb}遥测")
        self.run_state_badge.set_text(state_title)
        has_goal = snap.target_distance_m > 0.0 or snap.target_duration_s > 0.0
        progress = snap.target_progress if has_goal else snap.progress
        self.run_lap_lbl.set_text(
            f"目标 {int(round(progress * 100))}% · 第 {snap.lap} 圈" if has_goal else f"第 {snap.lap} 圈"
        )
        self.run_progress_bar.set_fraction(max(0.0, min(1.0, progress)))
        self.tele_dist_lbl.set_text(format_distance(snap.covered_distance_m))
        self.tele_time_lbl.set_text(format_duration(snap.elapsed_s))
        self.tele_pace_lbl.set_text(snap.pace_text)
        self.tele_eta_lbl.set_text(format_duration(snap.eta_s))

        self.hud_status_lbl.set_text(f"{state_title} · 第 {snap.lap} 圈")
        target_suffix = (
            f" / 目标 {format_distance(snap.target_distance_m)}"
            if snap.target_distance_m > 0.0
            else f" / {format_distance(snap.total_distance_m)}"
        )
        self.hud_metrics_lbl.set_text(
            f"{format_distance(snap.covered_distance_m)}{target_suffix}"
            f" · {snap.pace_text} · {format_duration(snap.elapsed_s)}"
        )

        is_paused = snap.state == "paused"
        is_finished = snap.state == "finished"
        self.run_pause_btn.set_visible(not is_finished)
        self.hud_pause_btn.set_visible(not is_finished)
        if is_paused:
            set_icon(self.run_pause_icon, "play", 15, "#ffffff")
            self.run_pause_label.set_text(f"继续{verb}")
            set_icon(self.hud_pause_icon, "play", 14, self._icon_color("primary"))
        else:
            set_icon(self.run_pause_icon, "pause", 15, "#ffffff")
            self.run_pause_label.set_text(f"暂停{verb}")
            set_icon(self.hud_pause_icon, "pause", 14, self._icon_color("primary"))

    # ---------- Stop / Restore / Device Polling ----------

    def _stop_simulation(self, _btn) -> None:
        if self.busy:
            return
        if self.simulation.mode == "running":
            self._pending_stop_run = (self.simulation.run_snapshot, bool(self.simulation.run_had_sent))
        else:
            self._pending_stop_run = None
        self.busy = True
        self._update_controls()
        self._message("正在停止模拟并恢复真实定位…")
        spawn_worker(self.simulation.restore, self._restored)

    def _restored(self, cleared, error) -> bool:
        self.busy = False
        restored = bool(cleared) and error is None
        pending_run = self._pending_stop_run
        self._pending_stop_run = None
        if restored:
            self.needs_restore = False
        self.map.set_pin_pulsing(False)
        self.map.set_runner_state(False)
        self.map.set_route_editable(True)

        is_android = self.simulation.active_platform == "android"
        if self.closing:
            if not restored:
                dialog = Adw.AlertDialog(
                    heading="未能确认真实定位已恢复",
                    body=(
                        "如果手机位置仍停留在模拟坐标，请开关一次手机定位服务或重启手机。"
                        if is_android
                        else "如果手机位置仍停留在模拟坐标，请重启 iPhone。"
                    ),
                )
                dialog.add_response("ok", "知道了")
                dialog.connect("response", lambda _d, _r: self.destroy())
                dialog.present(self)
                return GLib.SOURCE_REMOVE
            self.destroy()
            return GLib.SOURCE_REMOVE

        self._message(
            ("已恢复 Android 真实定位" if is_android else "已恢复 iPhone 真实定位")
            if restored
            else ("已停止模拟；如位置未刷新请开关一次手机定位" if is_android else "已停止模拟；若手机定位未恢复请重启 iPhone"),
            warn=not restored,
        )
        self._update_controls()
        self._refresh_device_labels()
        self._update_context_hint()
        if self.close_requested:
            self._on_close()
        elif pending_run is not None:
            snap, had_sent = pending_run
            self._maybe_schedule_sponsor_prompt(snap, had_sent=had_sent, auto_finished=False)
        return GLib.SOURCE_REMOVE

    def _refresh_device(self) -> bool:
        if self.closing:
            return GLib.SOURCE_REMOVE
        self._refresh_device_labels()
        if not self.probing:
            self.probing = True
            pref_plat = self.selected_platform
            pref_serial = self.selected_serial
            spawn_worker(lambda: probe_devices(pref_plat, pref_serial), self._probe_done)
        return GLib.SOURCE_CONTINUE

    def _probe_done(self, result, error) -> bool:
        self.probing = False
        if not self.closing:
            if error is None and isinstance(result, dict):
                self.device_info = result
                self.connected = bool(result.get("connected"))
                self.device_name = str(result.get("device_name") or "")
                active = result.get("active_device")
                if isinstance(active, dict):
                    self.simulation.set_target(str(active.get("platform", "auto")), str(active.get("serial", "")))
                else:
                    self.simulation.set_target(self.selected_platform, self.selected_serial)
            else:
                self.connected, self.device_name = False, ""
            self._refresh_device_labels("无法读取设备列表" if error else None)
            self._refresh_guide_diagnostics()
        return GLib.SOURCE_REMOVE

    def _on_sim_state(self) -> bool:
        if not self.closing:
            self._refresh_device_labels()
            self._update_controls()
        return GLib.SOURCE_REMOVE

    def _run_helper_action(self, fn, working_msg: str, in_guide: bool = False) -> None:
        if self.helper_busy:
            return
        self.helper_busy = True
        if in_guide:
            self._guide_message(working_msg)
        else:
            self._message(working_msg)

        def done(res, err) -> bool:
            self.helper_busy = False
            if self.closing:
                return GLib.SOURCE_REMOVE
            if err:
                msg, warn = str(err), True
            elif isinstance(res, dict):
                msg = str(res.get("message") or ("操作完成" if res.get("ok") else "操作未完成"))
                warn = (not res.get("ok")) or bool(res.get("needs_manual_select")) or res.get("status_code") == "dev_mode_off"
            else:
                msg, warn = "操作完成", False
            if in_guide:
                self._guide_message(msg, warn=warn)
            else:
                self._message(msg, warn=warn)
            self._refresh_device()
            return GLib.SOURCE_REMOVE

        spawn_worker(fn, done)

    def _clear_box(self, box: Gtk.Box) -> None:
        child = box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            box.remove(child)
            child = nxt

    def _render_setup_banner(self) -> None:
        info = self.device_info
        code = self.simulation.last_error_code or str(info.get("status_code") or "")
        active = info.get("active_device") or {}
        serial = str(active.get("serial") or "")

        key = ""
        title = ""
        desc = ""
        actions: list[tuple[str, str, object]] = []

        if code == "dev_mode_off":
            key = "dev_mode_off"
            title = "iPhone 尚未开启「开发者模式」（首次必做）"
            desc = "Apple 默认隐藏该入口。先点下方按钮在手机设置里显示它，再前往 设置 → 隐私与安全性 → 开发者模式 开启并重启。"
            actions = [
                ("一键显示开发者模式", "cta-primary", lambda _: self._run_helper_action(lambda: reveal_ios_developer_mode(serial), "正在向 iPhone 发送显示「开发者模式」请求…")),
                ("查看步骤", "chip-btn", lambda _: self._open_setup_guide("ios")),
            ]
        elif code in ("needs_trust", "device_locked"):
            key = code
            title = "请先解锁 iPhone 屏幕" if code == "device_locked" else "请解锁 iPhone 并点击「信任此电脑」"
            desc = "已自动发送信任请求：请在手机屏幕点「信任」并输入锁屏密码；若未弹窗或无反应点下方重试。"
            actions = [
                ("触发信任弹窗", "cta-primary", lambda _: self._run_helper_action(lambda: pair_ios_device(serial), "正在等待 iPhone 信任并输入锁屏密码（最长 45 秒）…")),
                ("查看步骤", "chip-btn", lambda _: self._open_setup_guide("ios")),
            ]
        elif code == "ddi_error":
            detail = self.simulation.last_detail or str(info.get("hint") or "")
            key = f"ddi_error:{detail}"
            title = "首次挂载 iOS 开发者镜像失败（需联网）"
            desc = detail or "全新 iPhone 首次使用需自动下载开发者镜像并经 Apple 签名，请确保电脑网络通畅后重试。"
            actions = [
                ("刷新检测", "cta-primary", lambda _: self._refresh_device()),
                ("查看步骤", "chip-btn", lambda _: self._open_setup_guide("ios")),
            ]
        elif code == "ios_error":
            detail = self.simulation.last_detail or str(info.get("hint") or "")
            key = f"ios_error:{detail}"
            title = "连接 iPhone 响应异常"
            desc = detail or "请解锁屏幕，若刚点击「信任」请等待 3 秒后点下方重试或重新插拔数据线。"
            actions = [
                ("重新触发信任", "cta-primary", lambda _: self._run_helper_action(lambda: pair_ios_device(serial), "正在重新与 iPhone 配对信任…")),
                ("刷新检测", "chip-btn", lambda _: self._refresh_device()),
            ]
        elif code == "android_unauthorized":
            key = "android_unauthorized"
            title = "请在安卓手机点击「允许 USB 调试」"
            desc = "解锁手机并在弹窗勾选「一律允许此计算机进行调试」后点允许。"
            actions = [
                ("刷新检测", "chip-btn", lambda _: self._refresh_device()),
                ("安卓步骤", "chip-btn", lambda _: self._open_setup_guide("android")),
            ]
        elif code == "android_location_off":
            key = "android_location_off"
            title = "安卓手机「位置信息（定位服务）」开关未开启"
            desc = "请下拉手机控制中心打开「位置信息 / GPS」总开关后重试。"
            actions = [
                ("刷新检测", "cta-primary", lambda _: self._refresh_device()),
            ]
        elif code == "ios_wifi_needs_rp_pair":
            key = "ios_wifi_needs_rp_pair"
            name = str(info.get("device_name") or "iPhone")
            title = f"已在局域网发现 {name}，需完成一次无线隧道密钥配对"
            desc = "iOS 17+ 无线控制需要先在插线状态下执行一次免弹窗密钥交换：请短暂插上数据线并解锁手机，再点下方按钮，成功后即可永久拔线无线使用。"
            actions = [
                ("打开无线配对", "cta-primary", lambda _: self._open_wifi_dialog()),
            ]
        elif code == "android_need_mock_app":
            installed = bool(active.get("helper_installed"))
            oem = str(active.get("oem_family") or "")
            detail = self.simulation.last_detail or str(info.get("hint") or "")
            key = f"android_need_mock_app:{oem}:{int(installed)}:{detail}"
            title = "请在手机开发者选项选中「星图定位助手」" if installed else "需要安装并授权「星图定位助手」"
            desc = detail or "小米 HyperOS / vivo OriginOS 等国产系统需安装并在「开发者选项 → 选择模拟位置信息应用」选中「星图定位助手」。"
            actions = (
                [
                    ("打开开发者选项", "cta-primary", lambda _: self._run_helper_action(lambda: open_android_dev_options(serial), "正在手机上打开开发者选项…")),
                    ("重新安装/授权助手", "chip-btn", lambda _: self._run_helper_action(lambda: setup_android_device(serial), "正在重新配置安卓定位助手…")),
                ]
                if installed
                else [
                    ("一键配置助手", "cta-primary", lambda _: self._run_helper_action(lambda: setup_android_device(serial), "正在配置安卓定位助手…")),
                    ("打开开发者选项", "chip-btn", lambda _: self._run_helper_action(lambda: open_android_dev_options(serial), "正在手机上打开开发者选项…")),
                ]
            )

        if not key:
            self._setup_banner_key = ""
            self.setup_banner.set_visible(False)
            return
        self.setup_banner.set_visible(True)
        if key == self._setup_banner_key:
            return
        self._setup_banner_key = key
        self.setup_banner_title.set_text(title)
        self.setup_banner_desc.set_text(desc)
        self._clear_box(self.setup_banner_actions)
        for label, css_cls, cb in actions:
            btn = Gtk.Button(label=label)
            btn.add_css_class(css_cls)
            btn.connect("clicked", cb)
            self.setup_banner_actions.append(btn)

    def _render_device_switcher(self) -> None:
        devices = self.device_info.get("devices") or []
        if len(devices) < 2:
            self.device_switcher.set_visible(False)
            return
        self.device_switcher.set_visible(True)
        self._clear_box(self.device_switcher)
        active = self.device_info.get("active_device") or {}
        active_serial = active.get("serial")
        for dev in devices:
            plat = str(dev.get("platform") or "ios")
            ser = str(dev.get("serial") or "")
            tag = "Android" if plat == "android" else "iOS"
            conn = " Wi-Fi" if dev.get("connection_type") == "wifi" else ""
            btn = Gtk.Button(label=f"{tag}{conn} · {dev.get('name') or tag}")
            btn.add_css_class("chip-btn")
            if ser == active_serial:
                btn.add_css_class("active-chip")
            btn.connect("clicked", self._on_select_device, plat, ser)
            self.device_switcher.append(btn)

    def _on_select_device(self, _btn, platform: str, serial: str) -> None:
        self.selected_platform = platform
        self.selected_serial = serial
        self.simulation.set_target(platform, serial)
        self._refresh_device()

    def _refresh_device_labels(self, fallback: str | None = None) -> None:
        self.status_dot.remove_css_class("connected")
        self.status_dot.remove_css_class("running")
        self.status_dot.remove_css_class("retrying")

        phase = self.simulation.phase
        mode = self.simulation.mode
        info = self.device_info
        plat = str(info.get("active_platform") or "none")
        active_dev = info.get("active_device") or {}
        is_wifi = active_dev.get("connection_type") == "wifi"
        status_code = str(info.get("status_code") or "disconnected")
        hint = str(info.get("hint") or "支持 iPhone 与 Android USB / 无线连接")

        p_text = "iOS" if plat == "ios" else ("Android" if plat == "android" else "双端")
        self.platform_badge.set_text(f"{p_text} Wi-Fi" if is_wifi else p_text)

        if self.connected:
            plat_tag = "Android" if plat == "android" else "iOS"
            conn_tag = " [Wi-Fi]" if is_wifi else ""
            title = f"已连接{conn_tag} · {self.device_name or plat_tag}"
        else:
            title = fallback or "未检测到手机"
        self.device_title.set_text(title)

        is_and_sim = (self.simulation.active_platform if mode != "idle" else plat) == "android"
        verb = self._transport_verb()
        if phase == "connecting":
            self.status_dot.add_css_class("retrying")
            self.device_sub.set_text(
                self.simulation.last_detail
                or ("正在建立 Android 模拟定位通道…" if is_and_sim else "正在建立 iOS 开发者定位隧道…")
            )
        elif phase == "retrying":
            self.status_dot.add_css_class("retrying")
            self.device_sub.set_text(self.simulation.last_detail or "连接中断，正在自动重连…")
        elif phase == "sending":
            detail = self.simulation.last_detail
            if mode == "running":
                self.status_dot.add_css_class("running")
                self.device_sub.set_text(f"模拟{verb}同步中 · {detail}" if detail else f"模拟{verb}同步中 · 实时每秒更新")
            else:
                self.status_dot.add_css_class("connected")
                self.device_sub.set_text(f"模拟定位维持中 · {detail}" if detail else "模拟定位维持中 · 自动保活")
        elif status_code in (
            "dev_mode_off", "needs_trust", "device_locked", "ddi_error", "ios_error",
            "ios_wifi_needs_rp_pair", "android_unauthorized", "android_need_mock_app",
            "android_location_off", "android_error",
        ):
            self.status_dot.add_css_class("retrying")
            self.device_sub.set_text(hint)
        elif self.connected:
            self.status_dot.add_css_class("connected")
            self.device_sub.set_text("Wi-Fi 无线就绪 · 点击开始即可模拟" if is_wifi else hint)
        else:
            self.device_sub.set_text(hint)

        self._render_setup_banner()
        self._render_device_switcher()

    # ---------- Interactive Setup & Onboarding Guide Dialog ----------

    def _guide_message(self, text: str, warn: bool = False) -> None:
        if self._guide_feedback is None:
            return
        self._guide_feedback.set_text(text)
        self._guide_feedback.set_visible(bool(text))
        if warn:
            self._guide_feedback.add_css_class("feedback-warn")
        else:
            self._guide_feedback.remove_css_class("feedback-warn")

    def _make_diag_pill(self, text: str, cls: str = "") -> Gtk.Label:
        lbl = make_label(text, "diag-pill")
        if cls:
            lbl.add_css_class(cls)
        return lbl

    def _refresh_guide_diagnostics(self) -> None:
        if self._guide_ios_pills is None or self._guide_and_pills is None:
            return
        self._clear_box(self._guide_ios_pills)
        self._clear_box(self._guide_and_pills)

        devices = self.device_info.get("devices") or []
        ios_dev = next((d for d in devices if d.get("platform") == "ios"), None)
        and_dev = next((d for d in devices if d.get("platform") == "android"), None)

        if not ios_dev:
            self._guide_ios_pills.append(self._make_diag_pill("未检测到 iPhone"))
        else:
            self._guide_ios_pills.append(self._make_diag_pill(f"✓ 已接入 {ios_dev.get('name') or 'iPhone'}", "ok"))
            self._guide_ios_pills.append(
                self._make_diag_pill("✓ 已信任此电脑", "ok") if ios_dev.get("paired") else self._make_diag_pill("✗ 待信任此电脑", "warn")
            )
            if ios_dev.get("has_dev_mode"):
                if ios_dev.get("dev_mode_enabled") is True:
                    self._guide_ios_pills.append(self._make_diag_pill("✓ 开发者模式已开启", "ok"))
                elif ios_dev.get("dev_mode_enabled") is False:
                    self._guide_ios_pills.append(self._make_diag_pill("✗ 开发者模式未开启", "warn"))

        self._guide_and_pills.append(
            self._make_diag_pill("✓ ADB 就绪", "ok") if self.device_info.get("adb_available") else self._make_diag_pill("✗ 未安装 adb (android-tools)", "warn")
        )
        if not and_dev:
            self._guide_and_pills.append(self._make_diag_pill("未检测到安卓设备"))
        elif and_dev.get("status_code") == "android_unauthorized":
            self._guide_and_pills.append(self._make_diag_pill("✗ 等待手机点击允许 USB 调试", "warn"))
        else:
            self._guide_and_pills.append(self._make_diag_pill(f"✓ 已接入 {and_dev.get('name') or 'Android'}", "ok"))
            if and_dev.get("helper_mock_allowed"):
                self._guide_and_pills.append(self._make_diag_pill("✓ 星图定位助手已授权", "ok"))
            elif and_dev.get("status_code") == "ready" and and_dev.get("mock_mode") == "cmd_location":
                self._guide_and_pills.append(self._make_diag_pill("✓ 原生直连已就绪", "ok"))
            elif and_dev.get("helper_installed"):
                self._guide_and_pills.append(self._make_diag_pill("✗ 已装助手，待在开发者选项选中", "warn"))
            else:
                self._guide_and_pills.append(self._make_diag_pill("✗ 需安装并授权星图定位助手", "warn"))

        any_ready = bool(self.connected and str(self.device_info.get("status_code") or "") == "ready")
        if self._guide_ready_lbl is not None:
            self._guide_ready_lbl.set_visible(any_ready)
        if self._guide_done_btn is not None:
            self._guide_done_btn.set_label("🎉 开始使用星图定位" if any_ready else "暂不配置，先看地图")
            if any_ready:
                self._guide_done_btn.remove_css_class("cta-tonal")
                self._guide_done_btn.add_css_class("cta-primary")
            else:
                self._guide_done_btn.remove_css_class("cta-primary")
                self._guide_done_btn.add_css_class("cta-tonal")

    def _start_driver_install(self, _btn=None) -> None:
        self._guide_message("正在检查并自动安装系统驱动依赖（usbmuxd / libimobiledevice / adb）…")
        self.driver_installer.start()

    def _on_driver_install_done(self, status: dict) -> bool:
        if self.closing:
            return GLib.SOURCE_REMOVE
        msg = str(status.get("message") or "驱动检查完成")
        self._guide_message(msg, warn=not bool(status.get("ok")))
        self._refresh_device()
        return GLib.SOURCE_REMOVE

    def _mark_onboarding_done(self) -> None:
        if not bool(self.prefs.get("onboarding_done")):
            self.prefs["onboarding_done"] = True
            save_prefs(self.prefs)

    def _show_first_run_onboarding(self) -> bool:
        if not self.closing and not bool(self.prefs.get("onboarding_done")):
            if not (self.connected and str(self.device_info.get("status_code") or "") == "ready"):
                self._open_setup_guide()
        return GLib.SOURCE_REMOVE

    def _make_step_card(self, num: str, title: str, body: str, highlight: bool = False, actions: list[tuple[str, str, object]] | None = None) -> Gtk.Box:
        card = hbox(10)
        card.add_css_class("guide-step-highlight" if highlight else "guide-step-card")
        badge = make_label(num, "guide-step-num")
        badge.set_halign(Gtk.Align.CENTER)
        badge.set_valign(Gtk.Align.START)
        badge.set_xalign(0.5)
        card.append(badge)

        content = vbox(4)
        content.set_hexpand(True)
        content.append(make_label(title, "place-title", wrap=True))
        content.append(make_label(body, "muted-note", wrap=True))
        if actions:
            row = hbox(8)
            row.set_margin_top(4)
            for lbl, css_cls, cb in actions:
                b = Gtk.Button(label=lbl)
                b.add_css_class(css_cls)
                b.connect("clicked", cb)
                row.append(b)
            content.append(row)
        card.append(content)
        return card

    def _open_setup_guide(self, preferred_tab: str | None = None) -> None:
        if self._guide_window is None:
            win = Gtk.Window(title="手机连接与新手向导", transient_for=self, modal=True)
            win.add_css_class("xingtu-root")
            win.set_default_size(580, 620)
            win.set_resizable(True)
            win.connect("close-request", self._on_guide_close)

            root = vbox(12)
            root.set_margin_start(18)
            root.set_margin_end(18)
            root.set_margin_top(16)
            root.set_margin_bottom(16)

            header = vbox(2)
            header.append(make_label("3 步快速开始 · 手机连接向导", "brand-title"))
            header.append(make_label("先选你的手机类型，跟着下方进度一步一步点按钮即可直接用（仅首次需要）", "muted-note", wrap=True))
            root.append(header)

            tabs = hbox(4)
            tabs.add_css_class("segmented")
            tabs.set_homogeneous(True)
            tab_ios = Gtk.ToggleButton(label="我用 iPhone (iOS)")
            tab_ios.set_active(True)
            tab_and = Gtk.ToggleButton(label="我用安卓 (Android)")
            tab_and.set_group(tab_ios)
            tabs.append(tab_ios)
            tabs.append(tab_and)
            root.append(tabs)

            ready_lbl = make_label(
                "🎉 手机已完全就绪！点右下角「开始使用」，点击地图任意位置即可开始模拟定位或跑步。",
                "feedback-banner",
                wrap=True,
            )
            ready_lbl.set_visible(False)
            root.append(ready_lbl)
            self._guide_ready_lbl = ready_lbl

            fb = make_label("", "feedback-banner", wrap=True)
            fb.set_visible(False)
            root.append(fb)
            self._guide_feedback = fb

            stack = Gtk.Stack()
            stack.set_vexpand(True)
            stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
            stack.set_transition_duration(140)

            # iOS page
            ios_scroll = Gtk.ScrolledWindow()
            ios_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            ios_page = vbox(9)
            ios_pills = hbox(6)
            self._guide_ios_pills = ios_pills
            ios_page.append(ios_pills)
            ios_page.append(self._make_step_card(
                "1", "一键检查并安装系统驱动依赖（usbmuxd / libimobiledevice）",
                "Linux 需安装 usbmuxd 与 libimobiledevice（点下方按钮可一键联网自动安装），然后用数据线连接 iPhone。",
                actions=[("一键检查 / 安装驱动依赖", "chip-btn", self._start_driver_install)],
            ))
            ios_page.append(self._make_step_card(
                "2", "插上数据线、解锁手机并点击「信任此电脑」",
                "解锁屏幕并在弹窗点击「信任」后输入锁屏密码。若未弹窗可点下方按钮主动触发：",
                actions=[("触发「信任此电脑」弹窗", "chip-btn", lambda _: self._run_helper_action(pair_ios_device, "正在触发 iPhone 信任弹窗，请在手机屏幕点击信任…", in_guide=True))],
            ))
            ios_page.append(self._make_step_card(
                "3", "开启「开发者模式」（iOS 16+ 首次必做）",
                "新 iPhone 系统设置里默认隐藏此开关！先点下方按钮让它显示出来，再到手机 设置 → 隐私与安全性 → 最底部「开发者模式」打开并重启，重启解锁后点「打开」即可开始使用！",
                highlight=True,
                actions=[("一键在 iPhone 上显示开发者模式", "cta-primary", lambda _: self._run_helper_action(reveal_ios_developer_mode, "正在通过 AMFI 在 iPhone 上显示「开发者模式」…", in_guide=True))],
            ))
            ios_scroll.set_child(ios_page)
            stack.add_named(ios_scroll, "ios")

            # Android page
            and_scroll = Gtk.ScrolledWindow()
            and_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            and_page = vbox(9)
            and_pills = hbox(6)
            self._guide_and_pills = and_pills
            and_page.append(and_pills)
            and_page.append(self._make_step_card(
                "1", "开启手机「开发者选项」",
                "打开手机 设置 → 关于手机 → 连续点击「版本号 / MIUI / HyperOS / 系统版本」7 次。",
            ))
            and_page.append(self._make_step_card(
                "2", "打开「USB 调试」",
                "进入 设置 → 更多设置 / 系统 → 开发者选项 → 打开「USB 调试」（小米/红米建议同时开启「USB 调试（安全设置）」与「USB 安装」）。",
            ))
            and_page.append(self._make_step_card(
                "3", "连接电脑并点击「允许 USB 调试」",
                "用数据线连接电脑（USB 模式选文件传输），勾选「一律允许」并点击允许。",
            ))
            and_page.append(self._make_step_card(
                "4", "一键安装并授权「星图定位助手」（小米 / vivo 必做）",
                "小米 HyperOS 需在开发者选项开启「USB 安装」；vivo / OPPO 请在手机弹窗点「继续安装」。安装后如系统未自动授权，会自动在手机打开开发者选项，在「选择模拟位置信息应用」中选中「星图定位助手」并允许后台无限制运行即可。",
                highlight=True,
                actions=[
                    ("一键配置安卓定位助手", "cta-primary", lambda _: self._run_helper_action(setup_android_device, "正在配置安卓模拟位置权限…", in_guide=True)),
                    ("手机打开开发者选项", "chip-btn", lambda _: self._run_helper_action(open_android_dev_options, "正在手机上打开开发者选项…", in_guide=True)),
                ],
            ))
            and_page.append(self._make_step_card(
                "5", "若个别 App 仍显示真实位置（重要排查）",
                "请先在手机 设置 → 位置信息 → 提高精确度 中关闭「WLAN 扫描」与「蓝牙扫描」，防止 Wi-Fi 将坐标拉回原点。"
                "注意：安卓免 Root 模式下系统会给模拟坐标附加 isMock 标记，微信等自带反模拟风控的 App 可能会主动忽略并回退基站/Wi-Fi 定位；"
                "强检测场景建议优先使用 iPhone，或配合 Root + LSPosed 隐藏模拟模块。",
            ))
            and_scroll.set_child(and_page)
            stack.add_named(and_scroll, "android")

            root.append(stack)

            def switch_tab(btn, name):
                if btn.get_active():
                    stack.set_visible_child_name(name)
                    self._guide_message("")

            tab_ios.connect("toggled", switch_tab, "ios")
            tab_and.connect("toggled", switch_tab, "android")

            bottom = hbox(8)
            refresh_btn = Gtk.Button(label="重新检测设备状态")
            refresh_btn.add_css_class("chip-btn")
            refresh_btn.connect("clicked", lambda _: self._refresh_device())
            bottom.append(refresh_btn)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bottom.append(sp)
            close_btn = Gtk.Button(label="暂不配置，先看地图")
            close_btn.add_css_class("cta-tonal")

            def _finish_guide(_b) -> None:
                self._mark_onboarding_done()
                win.set_visible(False)

            close_btn.connect("clicked", _finish_guide)
            self._guide_done_btn = close_btn
            bottom.append(close_btn)
            root.append(bottom)

            win.set_child(root)
            self._guide_window = win
            self._guide_stack = stack
            self._guide_tab_ios = tab_ios
            self._guide_tab_and = tab_and

        target_tab = preferred_tab or ("android" if self.device_info.get("active_platform") == "android" else "ios")
        if target_tab == "android" and self._guide_tab_and is not None:
            self._guide_tab_and.set_active(True)
        elif self._guide_tab_ios is not None:
            self._guide_tab_ios.set_active(True)
        self._guide_message("")
        self._refresh_guide_diagnostics()
        self._guide_window.present()

    def _on_guide_close(self, win: Gtk.Window) -> bool:
        if win is self._guide_window:
            self._mark_onboarding_done()
        win.set_visible(False)
        return True

    # ---------- Wireless Connection Dialog ----------

    def _wifi_message(self, text: str, warn: bool = False) -> None:
        if self._wifi_feedback is None:
            return
        self._wifi_feedback.set_text(text)
        self._wifi_feedback.set_visible(bool(text))
        if warn:
            self._wifi_feedback.add_css_class("feedback-warn")
        else:
            self._wifi_feedback.remove_css_class("feedback-warn")

    def _run_wifi_action(self, fn, working_msg: str) -> None:
        self._wifi_message(working_msg)

        def done(res, err) -> bool:
            if self.closing:
                return GLib.SOURCE_REMOVE
            if err:
                self._wifi_message(str(err), warn=True)
            elif isinstance(res, dict):
                if res.get("address") and self._wifi_addr_entry is not None:
                    self._wifi_addr_entry.set_text(str(res["address"]))
                self._wifi_message(str(res.get("message") or ("操作完成" if res.get("ok") else "操作失败")), warn=not res.get("ok"))
            self._refresh_device()
            return GLib.SOURCE_REMOVE

        spawn_worker(fn, done)

    def _open_wifi_dialog(self) -> None:
        if self._wifi_window is None:
            win = Gtk.Window(title="局域网无线连接", transient_for=self, modal=True)
            win.add_css_class("xingtu-root")
            win.set_default_size(520, 460)
            win.connect("close-request", self._on_guide_close)

            root = vbox(12)
            root.set_margin_start(18)
            root.set_margin_end(18)
            root.set_margin_top(16)
            root.set_margin_bottom(16)

            header = vbox(2)
            header.append(make_label("局域网无线连接", "brand-title"))
            header.append(make_label("手机与电脑处于同一 Wi-Fi 下即可免数据线控制", "muted-note"))
            root.append(header)

            fb = make_label("", "feedback-banner", wrap=True)
            fb.set_visible(False)
            root.append(fb)
            self._wifi_feedback = fb

            # Android Wireless Card
            and_card = vbox(8)
            and_card.add_css_class("card")
            and_card.append(make_label("Android 安卓无线 ADB", "section-title"))
            and_card.append(make_label("方式一：先用数据线连接安卓手机并授权调试，点下方一键切换为无线连接，成功后即可拔线：", "muted-note", wrap=True))
            and_btns = hbox(8)
            en_and_btn = Gtk.Button(label="USB 一键切为无线连接")
            en_and_btn.add_css_class("cta-primary")

            def _do_and_enable(_b):
                usb_and = next((d for d in (self.device_info.get("devices") or []) if d.get("platform") == "android" and d.get("connection_type") != "wifi"), None)
                ser = str(usb_and.get("serial") or "") if usb_and else ""
                self._run_wifi_action(lambda: enable_android_wifi(ser), "正在将 USB 安卓切换为局域网无线 ADB…")

            en_and_btn.connect("clicked", _do_and_enable)
            disc_btn = Gtk.Button(label="断开无线连接")
            disc_btn.add_css_class("chip-btn")
            disc_btn.connect("clicked", lambda _: self._run_wifi_action(
                lambda: disconnect_android_wifi(self._wifi_addr_entry.get_text().strip() if self._wifi_addr_entry else ""),
                "正在断开安卓无线连接…",
            ))
            and_btns.append(en_and_btn)
            and_btns.append(disc_btn)
            and_card.append(and_btns)

            and_card.append(make_label("方式二：输入手机「开发者选项 → 无线调试」中的 IP:端口（首次免线配对填 6 位配对码）：", "muted-note", wrap=True))
            form_row = hbox(6)
            addr_entry = Gtk.Entry()
            addr_entry.add_css_class("wifi-entry")
            addr_entry.set_hexpand(True)
            addr_entry.set_placeholder_text("IP:端口，如 192.168.1.88:5555")
            pair_entry = Gtk.Entry()
            pair_entry.add_css_class("wifi-entry")
            pair_entry.set_width_chars(10)
            pair_entry.set_placeholder_text("配对码(可选)")
            conn_btn = Gtk.Button(label="连接 / 配对")
            conn_btn.add_css_class("chip-btn")

            def _do_and_connect(_b):
                addr = addr_entry.get_text().strip()
                code = pair_entry.get_text().strip()
                if not addr:
                    self._wifi_message("请先输入手机的 IP:端口（如 192.168.1.88:5555）", warn=True)
                    return
                if code:
                    pair_entry.set_text("")
                self._run_wifi_action(
                    lambda: connect_android_wifi(addr, code),
                    f"正在与 {addr} 无线配对…" if code else f"正在无线连接 {addr}…",
                )

            conn_btn.connect("clicked", _do_and_connect)
            form_row.append(addr_entry)
            form_row.append(pair_entry)
            form_row.append(conn_btn)
            and_card.append(form_row)
            self._wifi_addr_entry = addr_entry
            self._wifi_pair_entry = pair_entry
            root.append(and_card)

            # iPhone Wireless Card
            ios_card = vbox(8)
            ios_card.add_css_class("card")
            ios_card.append(make_label("iPhone (iOS) 局域网无线连接", "section-title"))
            ios_card.append(make_label("先通过数据线临时连接并解锁 iPhone，点下方按钮会同时开启 Wi-Fi 同步并完成免弹窗无线隧道密钥配对。成功后即可拔掉数据线，同 Wi-Fi 下等待 3–6 秒自动无线连接使用。", "muted-note", wrap=True))
            ios_btn = Gtk.Button(label="一键开启 iPhone 无线连接")
            ios_btn.add_css_class("cta-primary")
            ios_btn.set_halign(Gtk.Align.START)

            def _do_ios_wifi(_b):
                ios_dev = next((d for d in (self.device_info.get("devices") or []) if d.get("platform") == "ios"), None)
                ser = str(ios_dev.get("serial") or "") if ios_dev else ""
                self._run_wifi_action(lambda: enable_ios_wifi(ser), "正在为 iPhone 开启局域网 Wi-Fi 连接…")

            ios_btn.connect("clicked", _do_ios_wifi)
            ios_card.append(ios_btn)
            root.append(ios_card)

            bottom = hbox(8)
            ref_btn = Gtk.Button(label="刷新设备列表")
            ref_btn.add_css_class("chip-btn")
            ref_btn.connect("clicked", lambda _: self._refresh_device())
            bottom.append(ref_btn)
            sp = Gtk.Box()
            sp.set_hexpand(True)
            bottom.append(sp)
            close_btn = Gtk.Button(label="关闭")
            close_btn.add_css_class("cta-tonal")
            close_btn.connect("clicked", lambda _: win.set_visible(False))
            bottom.append(close_btn)
            root.append(bottom)

            win.set_child(root)
            self._wifi_window = win

        self._wifi_message("")
        self._wifi_window.present()

    # ---------- In-App Update Checker Dialog ----------

    def _bg_check_updates(self) -> bool:
        if not self.closing:
            spawn_worker(check_for_updates, self._on_update_checked)
        return GLib.SOURCE_REMOVE

    def _on_update_checked(self, info, err) -> bool:
        if self.closing:
            return GLib.SOURCE_REMOVE
        if err or not isinstance(info, dict):
            info = {"ok": False, "has_update": False, "current_version": APP_VERSION, "message": f"检查更新失败：{err}"}
        self.update_info = info
        self._render_update_info()
        return GLib.SOURCE_REMOVE

    def _render_update_info(self) -> None:
        info = self.update_info
        if not isinstance(info, dict):
            return
        has_upd = bool(info.get("has_update"))
        if has_upd:
            self.update_btn.add_css_class("has-update")
            self.update_btn_lbl.set_text("有更新")
        else:
            self.update_btn.remove_css_class("has-update")
            self.update_btn_lbl.set_text("更新")

        if self._update_sub_lbl is not None:
            latest = info.get("latest_version") or ""
            cur = info.get("current_version") or APP_VERSION
            self._update_sub_lbl.set_text(f"当前版本：v{cur} · 最新发布：{latest}" if latest else f"当前版本：v{cur}")
        if self._update_status_lbl is not None:
            self._update_status_lbl.set_text(str(info.get("message") or "检查完成"))
            if not info.get("ok"):
                self._update_status_lbl.add_css_class("feedback-warn")
            else:
                self._update_status_lbl.remove_css_class("feedback-warn")
        if self._update_notes_lbl is not None and self._update_notes_scroll is not None:
            notes = str(info.get("notes") or "").strip()
            self._update_notes_lbl.set_text(notes)
            self._update_notes_scroll.set_visible(bool(notes))
        if self._update_dl_btn is not None:
            url = str(info.get("download_url") or info.get("release_url") or "")
            self._update_dl_btn.set_visible(bool(url) and (has_upd or not info.get("ok")))
        if self._update_recheck_btn is not None:
            self._update_recheck_btn.set_sensitive(True)

    def _check_updates_now(self) -> None:
        if self._update_status_lbl is not None:
            self._update_status_lbl.set_text("正在连接 GitHub Releases 检查更新…")
            self._update_status_lbl.remove_css_class("feedback-warn")
        if self._update_recheck_btn is not None:
            self._update_recheck_btn.set_sensitive(False)
        spawn_worker(check_for_updates, self._on_update_checked)

    def _open_update_dialog(self) -> None:
        if self._update_window is None:
            win = Gtk.Window(title="检查软件更新", transient_for=self, modal=True)
            win.add_css_class("xingtu-root")
            win.set_default_size(480, 360)
            win.connect("close-request", self._on_guide_close)

            root = vbox(12)
            root.set_margin_start(18)
            root.set_margin_end(18)
            root.set_margin_top(16)
            root.set_margin_bottom(16)

            header = vbox(2)
            header.append(make_label("检查软件更新", "brand-title"))
            self._update_sub_lbl = make_label(f"当前版本：v{APP_VERSION}", "muted-note")
            header.append(self._update_sub_lbl)
            root.append(header)

            self._update_status_lbl = make_label("正在查询 GitHub Releases 最新版本…", "feedback-banner", wrap=True)
            root.append(self._update_status_lbl)

            notes_scroll = Gtk.ScrolledWindow()
            notes_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            notes_scroll.set_vexpand(True)
            notes_scroll.set_visible(False)
            self._update_notes_lbl = make_label("", "update-notes", wrap=True)
            self._update_notes_lbl.set_selectable(True)
            notes_scroll.set_child(self._update_notes_lbl)
            self._update_notes_scroll = notes_scroll
            root.append(notes_scroll)

            bottom = hbox(8)
            recheck_btn = Gtk.Button(label="重新检查")
            recheck_btn.add_css_class("chip-btn")
            recheck_btn.connect("clicked", lambda _: self._check_updates_now())
            self._update_recheck_btn = recheck_btn
            bottom.append(recheck_btn)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bottom.append(sp)

            dl_btn = Gtk.Button(label="前往下载最新版本")
            dl_btn.add_css_class("cta-primary")
            dl_btn.set_visible(False)

            def _open_dl(_b):
                url = str((self.update_info or {}).get("download_url") or (self.update_info or {}).get("release_url") or "")
                if url:
                    webbrowser.open(url)

            dl_btn.connect("clicked", _open_dl)
            self._update_dl_btn = dl_btn
            bottom.append(dl_btn)

            close_btn = Gtk.Button(label="关闭")
            close_btn.add_css_class("cta-tonal")
            close_btn.connect("clicked", lambda _: win.set_visible(False))
            bottom.append(close_btn)
            root.append(bottom)

            win.set_child(root)
            self._update_window = win

        if self.update_info is not None:
            self._render_update_info()
        else:
            self._check_updates_now()
        self._update_window.present()

    # ---------- Terms of Use & Sponsor Dialogs ----------

    def _show_first_run_terms(self) -> bool:
        if not self.closing and str(self.prefs.get("terms_accepted_version") or "") != TERMS_VERSION:
            self._open_terms_dialog(mandatory=True)
        return GLib.SOURCE_REMOVE

    def _open_terms_dialog(self, mandatory: bool = False) -> None:
        self._terms_mandatory = mandatory
        if self._terms_window is None:
            win = Gtk.Window(title="使用条款与免责声明", transient_for=self, modal=True)
            win.add_css_class("xingtu-root")
            win.set_default_size(560, 520)

            def _on_terms_close(_w: Gtk.Window) -> bool:
                if self._terms_mandatory:
                    return True  # Must accept or click decline to exit
                win.set_visible(False)
                return True

            win.connect("close-request", _on_terms_close)
            key_ctrl = Gtk.EventControllerKey()
            key_ctrl.connect(
                "key-pressed",
                lambda _c, keyval, _kc, _st: True if (self._terms_mandatory and keyval == Gdk.KEY_Escape) else False,
            )
            win.add_controller(key_ctrl)

            root = vbox(12)
            root.set_margin_start(18)
            root.set_margin_end(18)
            root.set_margin_top(16)
            root.set_margin_bottom(16)

            header = vbox(2)
            header.append(make_label("使用条款与免责声明", "brand-title"))
            self._terms_sub_lbl = make_label(
                "首次使用前请仔细阅读以下条款，同意后即可进入星图定位",
                "muted-note",
                wrap=True,
            )
            header.append(self._terms_sub_lbl)
            root.append(header)

            scroller = Gtk.ScrolledWindow()
            scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroller.set_vexpand(True)
            items = vbox(9)
            items.append(self._make_step_card(
                "1", "仅供学习交流与开发测试",
                "本软件（星图定位）为开源技术工具，仅限用于位置服务开发调试、轨迹算法研究、地图坐标系（WGS-84 / GCJ-02 / BD-09）学习与个人合法技术交流参考。",
                highlight=True,
            ))
            items.append(self._make_step_card(
                "2", "严禁用于任何违法或违规用途",
                "使用者须严格遵守所在国家与地区的法律法规及第三方应用服务协议，严禁将本软件用于虚假打卡、考试/体测作弊、欺诈或任何侵害他人合法权益的行为。",
            ))
            items.append(self._make_step_card(
                "3", "风险与责任由使用者自行承担",
                "本软件按“现状”免费开源提供，不附带任何明示或暗示担保。因使用本软件产生的一切操作后果、账号风险及法律责任均由使用者自行承担，作者不承担任何直接或间接责任。",
            ))
            items.append(self._make_step_card(
                "4", "本地运行与隐私保护",
                "本软件完全在本地设备运行，不收集、不上传任何手机设备标识、定位轨迹或个人隐私数据。",
            ))
            scroller.set_child(items)
            root.append(scroller)

            bottom = hbox(8)
            decline_btn = Gtk.Button(label="不同意并退出")
            decline_btn.add_css_class("cta-danger")

            def _decline(_b) -> None:
                self._terms_mandatory = False
                win.set_visible(False)
                self.close()

            decline_btn.connect("clicked", _decline)
            self._terms_decline_btn = decline_btn
            bottom.append(decline_btn)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bottom.append(sp)

            accept_btn = Gtk.Button(label="我已阅读并同意")
            accept_btn.add_css_class("cta-primary")

            def _accept(_b) -> None:
                first_accept = str(self.prefs.get("terms_accepted_version") or "") != TERMS_VERSION
                self.prefs["terms_accepted_version"] = TERMS_VERSION
                save_prefs(self.prefs)
                self._terms_mandatory = False
                win.set_visible(False)
                if first_accept and not bool(self.prefs.get("onboarding_done")):
                    if not (self.connected and str(self.device_info.get("status_code") or "") == "ready"):
                        GLib.idle_add(self._open_setup_guide)

            accept_btn.connect("clicked", _accept)
            self._terms_accept_btn = accept_btn
            bottom.append(accept_btn)
            root.append(bottom)

            win.set_child(root)
            self._terms_window = win

        self._terms_window.set_deletable(not mandatory)
        if self._terms_sub_lbl is not None:
            self._terms_sub_lbl.set_text(
                "首次使用前请仔细阅读以下条款，同意后即可进入星图定位"
                if mandatory
                else "以下为星图定位开源技术使用条款与免责声明"
            )
        if self._terms_decline_btn is not None:
            self._terms_decline_btn.set_visible(mandatory)
        if self._terms_accept_btn is not None:
            self._terms_accept_btn.set_label("我已阅读并同意" if mandatory else "我已知晓")
        self._terms_window.present()

    def _open_sponsor_dialog(self, auto_context: dict | None = None) -> None:
        if self._sponsor_window is None:
            win = Gtk.Window(title="请我们喝杯奶茶", transient_for=self, modal=True)
            win.add_css_class("xingtu-root")
            win.set_default_size(430, 470)
            win.connect("close-request", self._on_guide_close)

            root = vbox(12)
            root.set_margin_start(18)
            root.set_margin_end(18)
            root.set_margin_top(16)
            root.set_margin_bottom(16)

            header = vbox(2)
            self._sponsor_title_lbl = make_label("请我们喝杯奶茶 ☕", "brand-title")
            self._sponsor_sub_lbl = make_label("如果觉得星图定位做得还不错，欢迎微信赞赏支持一下", "muted-note", wrap=True)
            header.append(self._sponsor_title_lbl)
            header.append(self._sponsor_sub_lbl)
            root.append(header)

            qr_card = vbox(8)
            qr_card.add_css_class("sponsor-qr-card")
            qr_card.set_halign(Gtk.Align.CENTER)
            qr_path = APP_DIR / "sponsor-qr.jpg"
            if qr_path.is_file():
                pic = Gtk.Picture.new_for_filename(str(qr_path))
                pic.set_size_request(240, 240)
                pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                qr_card.append(pic)
            else:
                qr_card.append(make_label("赞赏码图片未找到（sponsor-qr.jpg）", "muted-note"))
            cap = make_label("微信扫一扫 · “觉得好的话，可以请我喝奶茶”", "sponsor-qr-caption")
            cap.set_halign(Gtk.Align.CENTER)
            qr_card.append(cap)
            root.append(qr_card)

            note = make_label(
                "星图定位完全免费且开源，所有功能均无任何付费限制。\n赞赏纯属自愿，每一份鼓励都会成为持续维护与更新的动力，感谢支持！",
                "muted-note",
                wrap=True,
            )
            note.set_justify(Gtk.Justification.CENTER)
            note.set_halign(Gtk.Align.CENTER)
            root.append(note)

            bottom = hbox(8)
            terms_btn = Gtk.Button(label="查看使用条款")
            terms_btn.add_css_class("chip-btn")

            def _view_terms(_b) -> None:
                win.set_visible(False)
                self._open_terms_dialog(mandatory=False)

            terms_btn.connect("clicked", _view_terms)
            self._sponsor_terms_btn = terms_btn
            bottom.append(terms_btn)

            dont_ask_btn = Gtk.Button(label="不再自动弹出")
            dont_ask_btn.add_css_class("chip-btn")

            def _dont_ask(_b) -> None:
                self.prefs["sponsor_prompt_disabled"] = True
                save_prefs(self.prefs)
                win.set_visible(False)
                self._message("已关闭自动赞赏提醒，随时可点击右上角 ☕ 支持我们")

            dont_ask_btn.connect("clicked", _dont_ask)
            self._sponsor_dont_ask_btn = dont_ask_btn
            bottom.append(dont_ask_btn)

            sp = Gtk.Box()
            sp.set_hexpand(True)
            bottom.append(sp)

            close_btn = Gtk.Button(label="关闭")
            close_btn.add_css_class("cta-tonal")
            close_btn.connect("clicked", lambda _: win.set_visible(False))
            self._sponsor_close_btn = close_btn
            bottom.append(close_btn)
            root.append(bottom)

            win.set_child(root)
            self._sponsor_window = win

        if auto_context:
            dist = format_distance(float(auto_context.get("covered_distance_m") or 0.0))
            verb = self._transport_verb(str(auto_context.get("transport_mode") or self.transport_mode))
            if self._sponsor_title_lbl is not None:
                self._sponsor_title_lbl.set_text(f"本次模拟{verb}已顺利完成 🎉")
            if self._sponsor_sub_lbl is not None:
                self._sponsor_sub_lbl.set_text(f"已完成 {dist} 模拟{verb}！如果觉得星图定位好用，欢迎请我们喝杯奶茶 ☕")
            if self._sponsor_terms_btn is not None:
                self._sponsor_terms_btn.set_visible(False)
            if self._sponsor_dont_ask_btn is not None:
                self._sponsor_dont_ask_btn.set_visible(True)
            if self._sponsor_close_btn is not None:
                self._sponsor_close_btn.set_label("下次再说")
        else:
            if self._sponsor_title_lbl is not None:
                self._sponsor_title_lbl.set_text("请我们喝杯奶茶 ☕")
            if self._sponsor_sub_lbl is not None:
                self._sponsor_sub_lbl.set_text("如果觉得星图定位做得还不错，欢迎微信赞赏支持一下")
            if self._sponsor_terms_btn is not None:
                self._sponsor_terms_btn.set_visible(True)
            if self._sponsor_dont_ask_btn is not None:
                self._sponsor_dont_ask_btn.set_visible(False)
            if self._sponsor_close_btn is not None:
                self._sponsor_close_btn.set_label("关闭")

        self._sponsor_window.present()

    def _update_controls(self) -> None:
        enabled = not self.busy and not self.closing
        running_mode = self.simulation.mode == "running"
        route_ready = self.route_track.valid_for_run and not self.snapping_route

        self.pin_start_btn.set_sensitive(enabled and self.selected is not None)
        self.pin_stop_btn.set_sensitive(enabled)
        self.copy_btn.set_sensitive(self.selected is not None)
        self.to_run_btn.set_sensitive(self.selected is not None and not running_mode)

        self.run_start_btn.set_visible(not running_mode)
        self.run_start_btn.set_sensitive(enabled and route_ready)
        self.run_pause_btn.set_visible(running_mode and (self.simulation.runner is None or self.simulation.runner.state != "finished"))
        self.run_pause_btn.set_sensitive(enabled)
        self.run_stop_btn.set_sensitive(enabled)
        self.run_telemetry_card.set_visible(running_mode)
        self.hud_bar.set_visible(running_mode)

        editable = enabled and not running_mode
        self.undo_btn.set_sensitive(editable and bool(self.waypoints))
        self.close_loop_btn.set_sensitive(editable and len(self.waypoints) >= 2)
        self.clear_route_btn.set_sensitive(editable and bool(self.waypoints))
        self.import_gpx_btn.set_sensitive(editable)
        self.export_gpx_btn.set_sensitive(bool(self.route_track.valid_for_run))
        self.snap_switch.set_sensitive(editable)
        for b in self.gen_buttons:
            b.set_sensitive(editable)
        for b in self.transport_buttons.values():
            b.set_sensitive(editable)

    def _on_close(self, *_args) -> bool:
        if self.closing:
            return True
        if self.busy:
            self.close_requested = True
            return True
        self.closing = True
        save_prefs(self.prefs)
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.map.close()
        if not self.needs_restore:
            self.simulation.shutdown()
            return False
        self._update_controls()
        self.set_title("星图定位 · 正在恢复真实定位…")
        spawn_worker(self.simulation.restore, self._restored_on_close)
        return True

    def _restored_on_close(self, cleared, error) -> bool:
        self.simulation.shutdown()
        return self._restored(cleared, error)


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id="local.xingtu.Location")
        self.css_provider = Gtk.CssProvider()

    def do_activate(self) -> None:
        window = self.get_active_window()
        if window is None:
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )
            window = Window(self, self.css_provider)
        window.present()


if __name__ == "__main__":
    GLib.set_prgname("xingtu-location")
    raise SystemExit(Application().run())
