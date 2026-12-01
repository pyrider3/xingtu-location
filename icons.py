"""Crisp vector SVG icon helpers for the GTK 4 interface."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Gio

SVG_PATHS: dict[str, str] = {
    "search": (
        '<circle cx="11" cy="11" r="7"/>'
        '<path d="m20 20-3.5-3.5"/>'
    ),
    "pin": (
        '<path d="M12 21s-6-5.3-6-10a6 6 0 1 1 12 0c0 4.7-6 10-6 10Z"/>'
        '<circle cx="12" cy="11" r="2.2"/>'
    ),
    "runner": (
        '<circle cx="14.5" cy="4.5" r="1.8"/>'
        '<path d="M7.5 11.5 10.5 9l3.2 1.2 2.8-2.2"/>'
        '<path d="M10.5 9 9 14l4.5 2.2L12 21"/>'
        '<path d="M9 14 5.5 17.5"/>'
        '<path d="M13.5 10.2 16 14l3 1"/>'
    ),
    "play": '<polygon points="7,5 19,12 7,19" fill="currentColor" stroke="none"/>',
    "pause": (
        '<rect x="6.5" y="5" width="3.8" height="14" rx="1" fill="currentColor" stroke="none"/>'
        '<rect x="13.7" y="5" width="3.8" height="14" rx="1" fill="currentColor" stroke="none"/>'
    ),
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" stroke="none"/>',
    "undo": (
        '<path d="M9 14 4 9l5-5"/>'
        '<path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'
    ),
    "loop": (
        '<path d="M17 2l4 4-4 4"/>'
        '<path d="M3 11V9a4 4 0 0 1 4-4h14"/>'
        '<path d="M7 22l-4-4 4-4"/>'
        '<path d="M21 13v2a4 4 0 0 1-4 4H3"/>'
    ),
    "trash": (
        '<path d="M3 6h18"/>'
        '<path d="M8 6V4.5A1.5 1.5 0 0 1 9.5 3h5A1.5 1.5 0 0 1 16 4.5V6"/>'
        '<path d="M19 6l-1 13.5A2 2 0 0 1 16 21H8a2 2 0 0 1-2-1.5L5 6"/>'
    ),
    "upload": (
        '<path d="M12 15V4"/>'
        '<path d="m7.5 8.5 4.5-4.5 4.5 4.5"/>'
        '<path d="M4 16.5v2A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5v-2"/>'
    ),
    "download": (
        '<path d="M12 4v11"/>'
        '<path d="m7.5 10.5 4.5 4.5 4.5-4.5"/>'
        '<path d="M4 16.5v2A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5v-2"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="11" height="11" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "check": '<path d="m5 12.5 4.5 4.5L19 7"/>',
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "target": (
        '<circle cx="12" cy="12" r="7"/>'
        '<circle cx="12" cy="12" r="2.2"/>'
        '<path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>'
    ),
    "moon": '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z"/>',
    "panel_left": (
        '<rect x="3" y="4" width="18" height="16" rx="2.5"/>'
        '<path d="M9 4v16"/>'
    ),
    "sparkles": (
        '<path d="M12 3l1.9 4.7L18.5 9.5l-4.6 1.8L12 16l-1.9-4.7L5.5 9.5l4.6-1.8L12 3Z"/>'
        '<path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z"/>'
    ),
    "iphone": (
        '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/>'
        '<path d="M10.5 5.5h3"/>'
        '<circle cx="12" cy="18.2" r="0.8" fill="currentColor" stroke="none"/>'
    ),
    "help": (
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M9.5 9.5a2.6 2.6 0 0 1 5 .8c0 1.7-2.5 2.1-2.5 3.7"/>'
        '<circle cx="12" cy="17.2" r="0.8" fill="currentColor" stroke="none"/>'
    ),
    "wifi": (
        '<path d="M5 12.6a10 10 0 0 1 14 0"/>'
        '<path d="M8.5 16.1a5 5 0 0 1 7 0"/>'
        '<circle cx="12" cy="19.5" r="1" fill="currentColor" stroke="none"/>'
    ),
    "refresh": (
        '<path d="M21 12a9 9 0 1 1-2.64-6.36"/>'
        '<path d="M21 3v6h-6"/>'
    ),
    "coffee": (
        '<path d="M17 8h1a4 4 0 1 1 0 8h-1"/>'
        '<path d="M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/>'
        '<path d="M6 2v3M10 2v3M14 2v3"/>'
    ),
}

_TEXTURE_CACHE: dict[tuple[str, int, str], Gdk.Texture] = {}


def make_icon_texture(name: str, size: int = 16, color: str = "#e2e8f0") -> Gdk.Texture:
    key = (name, size, color)
    cached = _TEXTURE_CACHE.get(key)
    if cached is not None:
        return cached
    body = SVG_PATHS.get(name, SVG_PATHS["pin"]).replace("currentColor", color)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    ).encode("utf-8")
    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(svg))
    scale_px = size * 2  # Render at 2x for sharp HiDPI output
    pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, scale_px, scale_px, True, None)
    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
    _TEXTURE_CACHE[key] = texture
    return texture


def icon_widget(name: str, size: int = 16, color: str = "#e2e8f0") -> Gtk.Image:
    img = Gtk.Image.new_from_paintable(make_icon_texture(name, size, color))
    img.set_pixel_size(size)
    return img


def set_icon(img: Gtk.Image, name: str, size: int = 16, color: str = "#e2e8f0") -> None:
    img.set_from_paintable(make_icon_texture(name, size, color))
    img.set_pixel_size(size)
