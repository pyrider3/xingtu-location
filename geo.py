"""Coordinate transforms (WGS-84 / GCJ-02 / BD-09), Amap tiles, and dual-engine POI search."""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

USER_AGENT = "XingtuLocationDesktop/4.1"
OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
SAT_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
AMAP_URL = "https://webrd01.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}"

GEOCODER_OSM = "https://nominatim.openstreetmap.org/search"
GEOCODER_ARCGIS = "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
GEOCODER_AMAP = "https://restapi.amap.com/v3/place/text"

GCJ_STYLES = frozenset({"amap", "amap_dark"})

_PI = math.pi
_A = 6378245.0
_EE = 0.00669342162296594323
_X_PI = _PI * 3000.0 / 180.0

_COORD_RE = re.compile(
    r"^\s*([+-]?\d{1,3}(?:\.\d+)?)\s*[°]?\s*[NSns]?\s*[,，\s;/|]+\s*([+-]?\d{1,3}(?:\.\d+)?)\s*[°]?\s*[EWew]?\s*$"
)


def is_gcj_style(style: str) -> bool:
    return style in GCJ_STYLES


def out_of_china(lat: float, lon: float) -> bool:
    return not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * _PI) + 40.0 * math.sin(y / 3.0 * _PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * _PI) + 320.0 * math.sin(y * _PI / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lon(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * _PI) + 20.0 * math.sin(2.0 * x * _PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * _PI) + 40.0 * math.sin(x / 3.0 * _PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * _PI) + 300.0 * math.sin(x / 30.0 * _PI)) * 2.0 / 3.0
    return ret


def wgs84_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    """Convert WGS-84 (GPS) coordinates to GCJ-02 (Amap/Tencent China map tiles)."""
    if out_of_china(lat, lon):
        return lat, lon
    dlat = _transform_lat(lon - 105.0, lat - 35.0)
    dlon = _transform_lon(lon - 105.0, lat - 35.0)
    radlat = lat / 180.0 * _PI
    magic = math.sin(radlat)
    magic = 1.0 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1.0 - _EE)) / (magic * sqrtmagic) * _PI)
    dlon = (dlon * 180.0) / (_A / sqrtmagic * math.cos(radlat) * _PI)
    return lat + dlat, lon + dlon


def gcj02_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    """High-precision iterative inverse conversion from GCJ-02 to WGS-84 (< 0.05 m error)."""
    if out_of_china(lat, lon):
        return lat, lon
    w_lat, w_lon = lat, lon
    for _ in range(5):
        g_lat, g_lon = wgs84_to_gcj02(w_lat, w_lon)
        d_lat = g_lat - lat
        d_lon = g_lon - lon
        w_lat -= d_lat
        w_lon -= d_lon
        if abs(d_lat) < 1e-9 and abs(d_lon) < 1e-9:
            break
    return w_lat, w_lon


def bd09_to_gcj02(lat: float, lon: float) -> tuple[float, float]:
    """Convert Baidu BD-09 coordinates to GCJ-02."""
    x = lon - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * _X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * _X_PI)
    return z * math.sin(theta), z * math.cos(theta)


def bd09_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    g_lat, g_lon = bd09_to_gcj02(lat, lon)
    return gcj02_to_wgs84(g_lat, g_lon)


def parse_direct_coords(query: str) -> list[dict[str, Any]]:
    """Parse raw lat,lon or lon,lat input and return WGS-84 / GCJ-02 / BD-09 corrected options."""
    m = _COORD_RE.match(query)
    if not m:
        return []
    a, b = float(m.group(1)), float(m.group(2))
    # Auto-detect lon,lat order (e.g. Amap/Baidu copy-paste: 116.3975, 39.9087)
    if abs(a) > 90.0 and abs(b) <= 90.0:
        lat, lon = b, a
    elif abs(a) <= 90.0 and abs(b) <= 180.0:
        lat, lon = a, b
    else:
        return []
    if not (-85.0 <= lat <= 85.0 and -180.0 <= lon <= 180.0):
        return []

    results: list[dict[str, Any]] = [
        {"lat": lat, "lon": lon, "name": f"直达坐标 (WGS-84 国际标准) {lat:.5f}, {lon:.5f}"}
    ]
    if not out_of_china(lat, lon):
        g_lat, g_lon = gcj02_to_wgs84(lat, lon)
        b_lat, b_lon = bd09_to_wgs84(lat, lon)
        results.append({
            "lat": g_lat,
            "lon": g_lon,
            "name": f"高德/腾讯坐标纠偏 (GCJ-02→WGS-84) {lat:.5f}, {lon:.5f}",
        })
        results.append({
            "lat": b_lat,
            "lon": b_lon,
            "name": f"百度坐标纠偏 (BD-09→WGS-84) {lat:.5f}, {lon:.5f}",
        })
    return results


def _normalize_places(records: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    for entry in records:
        lat, lon = entry.get("lat"), entry.get("lon")
        if type(lat) not in (int, float) or type(lon) not in (int, float):
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        key = (round(float(lat) * 2000), round(float(lon) * 2000))
        if key in seen:
            continue
        seen.add(key)
        name = str(entry.get("name") or "地图选点").strip()
        result.append({"lat": float(lat), "lon": float(lon), "name": name})
        if len(result) >= limit:
            break
    return result


class PlaceSearch:
    """Dual-engine place search supporting direct coords, Chinese POI (Amap/ArcGIS CN), and OSM Nominatim."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._last_osm_request = float("-inf")
        self._lock = threading.Lock()

    def search(self, query: str, provider: str = "cn", amap_key: str = "") -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []

        direct = parse_direct_coords(q)
        if direct:
            return direct

        prov = "osm" if provider == "osm" else "cn"
        key_val = (amap_key or os.environ.get("XINGTU_AMAP_KEY", "")).strip()
        cache_key = (f"{prov}:{'key' if key_val else 'free'}", q.casefold())
        with self._lock:
            if cache_key in self._cache:
                return list(self._cache[cache_key])

        places: list[dict[str, Any]] = []
        if prov == "cn":
            if key_val:
                try:
                    places = self._search_amap_official(q, key_val)
                except Exception:
                    places = []
            if not places:
                try:
                    places = self._search_arcgis_cn(q)
                except Exception:
                    places = []
            if len(places) < 3:
                try:
                    places.extend(self._search_nominatim(q, cn_bias=True))
                except Exception:
                    pass
        else:
            places = self._search_nominatim(q, cn_bias=False)

        normalized = _normalize_places(places, limit=6)
        with self._lock:
            self._cache[cache_key] = normalized
        return list(normalized)

    def _search_amap_official(self, query: str, api_key: str) -> list[dict[str, Any]]:
        params = urlencode({"keywords": query, "offset": 6, "page": 1, "extensions": "base", "key": api_key})
        req = Request(f"{GEOCODER_AMAP}?{params}", headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=8) as resp:
            payload = json.load(resp)
        if payload.get("status") != "1":
            return []
        out: list[dict[str, Any]] = []
        for poi in payload.get("pois") or []:
            loc = str(poi.get("location") or "")
            if "," not in loc:
                continue
            lon_s, lat_s = loc.split(",", 1)
            w_lat, w_lon = gcj02_to_wgs84(float(lat_s), float(lon_s))
            name = str(poi.get("name") or "").strip()
            addr = str(poi.get("address") or poi.get("adname") or poi.get("cityname") or "").strip()
            label = f"{name} · {addr}" if (addr and addr not in name) else name
            out.append({"lat": w_lat, "lon": w_lon, "name": label or "高德地点"})
        return out

    def _search_arcgis_cn(self, query: str) -> list[dict[str, Any]]:
        params = urlencode({
            "SingleLine": query,
            "f": "pjson",
            "maxLocations": 6,
            "outFields": "Match_addr,PlaceName,City,Region",
            "langCode": "ZH",
        })
        req = Request(f"{GEOCODER_ARCGIS}?{params}", headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=8) as resp:
            payload = json.load(resp)
        out: list[dict[str, Any]] = []
        for cand in payload.get("candidates") or []:
            loc = cand.get("location") or {}
            if "x" not in loc or "y" not in loc:
                continue
            attrs = cand.get("attributes") or {}
            place = str(attrs.get("PlaceName") or "").strip()
            match_addr = str(attrs.get("Match_addr") or cand.get("address") or "").strip()
            city = str(attrs.get("City") or attrs.get("Region") or "").strip()
            if place and match_addr and place not in match_addr:
                label = f"{place} · {match_addr}"
            else:
                label = match_addr or place
            if city and city not in label:
                label = f"{label} ({city})"
            out.append({"lat": float(loc["y"]), "lon": float(loc["x"]), "name": label or query})
        return out

    def _search_nominatim(self, query: str, cn_bias: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            wait_s = max(0.0, 1.0 - (time.monotonic() - self._last_osm_request))
            if wait_s > 0:
                time.sleep(wait_s)
            self._last_osm_request = time.monotonic()

        q_params: dict[str, Any] = {"format": "json", "limit": 5, "q": query, "accept-language": "zh-CN"}
        if cn_bias:
            q_params["countrycodes"] = "cn"
        req = Request(f"{GEOCODER_OSM}?{urlencode(q_params)}", headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=10) as resp:
            matches = json.load(resp)
        return [
            {"lat": float(p["lat"]), "lon": float(p["lon"]), "name": str(p.get("display_name") or query)}
            for p in matches
            if isinstance(p, dict) and "lat" in p and "lon" in p
        ]
