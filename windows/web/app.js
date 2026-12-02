/* Xingtu Location & Running Studio — Windows Frontend */
"use strict";

const $ = (id) => document.getElementById(id);

const MAP_META = {
  amap: { credit: "© 高德地图 AutoNavi (GCJ-02 自动纠偏)", url: "https://www.amap.com", bg: "#eef1f4", gcj: true },
  amap_dark: { credit: "© 高德地图 AutoNavi · 暗夜 (GCJ-02 自动纠偏)", url: "https://www.amap.com", bg: "#12161d", gcj: true },
  dark: { credit: "© OpenStreetMap contributors", url: "https://www.openstreetmap.org/copyright", bg: "#12161d", gcj: false },
  voyager: { credit: "© OpenStreetMap contributors", url: "https://www.openstreetmap.org/copyright", bg: "#eef1f4", gcj: false },
  osm: { credit: "© OpenStreetMap contributors", url: "https://www.openstreetmap.org/copyright", bg: "#eae6de", gcj: false },
  satellite: { credit: "Tiles © Esri", url: "https://www.esri.com", bg: "#0e151a", gcj: false },
};

const TRANSPORT_CFG = {
  run: {
    label: "步行/跑步",
    min: 3.0,
    max: 20.0,
    defaultSpeed: 11.0,
    presets: [
      { label: "步行 5", speed: 5.0 },
      { label: "慢跑 8.5", speed: 8.5 },
      { label: "配速 11", speed: 11.0 },
      { label: "冲刺 15", speed: 15.0 },
    ],
    loops: [
      { label: "400m操场", dist: 400, kind: "oval" },
      { label: "1 km", dist: 1000, kind: "road" },
      { label: "3 km", dist: 3000, kind: "road" },
      { label: "5 km", dist: 5000, kind: "road" },
      { label: "10 km", dist: 10000, kind: "road" },
    ],
  },
  bike: {
    label: "骑行",
    min: 8.0,
    max: 40.0,
    defaultSpeed: 20.0,
    presets: [
      { label: "休闲 14", speed: 14.0 },
      { label: "通勤 20", speed: 20.0 },
      { label: "公路 28", speed: 28.0 },
      { label: "冲刺 36", speed: 36.0 },
    ],
    loops: [
      { label: "3 km", dist: 3000, kind: "road" },
      { label: "5 km", dist: 5000, kind: "road" },
      { label: "10 km", dist: 10000, kind: "road" },
      { label: "20 km", dist: 20000, kind: "road" },
    ],
  },
  drive: {
    label: "驾车",
    min: 15.0,
    max: 120.0,
    defaultSpeed: 50.0,
    presets: [
      { label: "城区 30", speed: 30.0 },
      { label: "主干 50", speed: 50.0 },
      { label: "快速 80", speed: 80.0 },
      { label: "高速 110", speed: 110.0 },
    ],
    loops: [
      { label: "5 km", dist: 5000, kind: "road" },
      { label: "10 km", dist: 10000, kind: "road" },
      { label: "20 km", dist: 20000, kind: "road" },
      { label: "30 km", dist: 30000, kind: "road" },
    ],
  },
};

const TILE_SIZE = 256;

function isGcjStyle(style) {
  return Boolean(MAP_META[style]?.gcj);
}

function outOfChina(lat, lon) {
  return !(lon >= 72.004 && lon <= 137.8347 && lat >= 0.8293 && lat <= 55.8271);
}

function _gcjTransformLat(x, y) {
  let ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(y * Math.PI) + 40.0 * Math.sin((y / 3.0) * Math.PI)) * 2.0) / 3.0;
  ret += ((160.0 * Math.sin((y / 12.0) * Math.PI) + 320.0 * Math.sin((y * Math.PI) / 30.0)) * 2.0) / 3.0;
  return ret;
}

function _gcjTransformLon(x, y) {
  let ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
  ret += ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0;
  ret += ((20.0 * Math.sin(x * Math.PI) + 40.0 * Math.sin((x / 3.0) * Math.PI)) * 2.0) / 3.0;
  ret += ((150.0 * Math.sin((x / 12.0) * Math.PI) + 300.0 * Math.sin((x / 30.0) * Math.PI)) * 2.0) / 3.0;
  return ret;
}

function wgs84ToGcj02(lat, lon) {
  if (outOfChina(lat, lon)) return [lat, lon];
  const a = 6378245.0;
  const ee = 0.00669342162296594323;
  let dlat = _gcjTransformLat(lon - 105.0, lat - 35.0);
  let dlon = _gcjTransformLon(lon - 105.0, lat - 35.0);
  const radLat = (lat / 180.0) * Math.PI;
  let magic = Math.sin(radLat);
  magic = 1 - ee * magic * magic;
  const sqrtMagic = Math.sqrt(magic);
  dlat = (dlat * 180.0) / (((a * (1 - ee)) / (magic * sqrtMagic)) * Math.PI);
  dlon = (dlon * 180.0) / ((a / sqrtMagic) * Math.cos(radLat) * Math.PI);
  return [lat + dlat, lon + dlon];
}

function gcj02ToWgs84(lat, lon) {
  if (outOfChina(lat, lon)) return [lat, lon];
  let wLat = lat;
  let wLon = lon;
  for (let i = 0; i < 5; i++) {
    const [gLat, gLon] = wgs84ToGcj02(wLat, wLon);
    const dLat = gLat - lat;
    const dLon = gLon - lon;
    wLat -= dLat;
    wLon -= dLon;
    if (Math.abs(dLat) < 1e-9 && Math.abs(dLon) < 1e-9) break;
  }
  return [wLat, wLon];
}

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

function project(lat, lon, zoom) {
  const world = TILE_SIZE * Math.pow(2, zoom);
  const clamped = clamp(lat, -85.05112878, 85.05112878);
  const rad = (clamped * Math.PI) / 180;
  const x = ((lon + 180) / 360) * world;
  const y = ((1 - Math.asinh(Math.tan(rad)) / Math.PI) / 2) * world;
  return [x, y];
}

function unproject(x, y, zoom) {
  const world = TILE_SIZE * Math.pow(2, zoom);
  const lat = (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / world))) * 180) / Math.PI;
  const lon = ((x / world) * 360) % 360 - 180;
  return [clamp(lat, -85.0511, 85.0511), lon];
}

function haversineMeters(lat1, lon1, lat2, lon2) {
  const R = 6371000;
  const p1 = (lat1 * Math.PI) / 180;
  const p2 = (lat2 * Math.PI) / 180;
  const dp = ((lat2 - lat1) * Math.PI) / 180;
  const dl = ((lon2 - lon1) * Math.PI) / 180;
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
}

function formatPace(speedKmh) {
  const sec = Math.round(3600 / Math.max(0.5, speedKmh));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}'${String(s).padStart(2, "0")}"/km`;
}

function formatDuration(sec) {
  const total = Math.max(0, Math.round(sec));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function formatDistance(meters) {
  if (meters < 1000) return `${Math.round(meters)} m`;
  return `${(meters / 1000).toFixed(2)} km`;
}

async function api(path, body = null) {
  const opts = body === null
    ? { method: "GET" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "操作失败");
  return data;
}

class CanvasMap {
  constructor(canvas, callbacks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.cb = callbacks;
    this.style = "dark";
    this.mode = "pin";
    this.routeEditable = true;
    this.zoom = 13;
    [this.x, this.y] = project(37.86999, 112.54371, this.zoom);

    this.marker = null;
    this.pinPulsing = false;
    this.waypoints = [];
    this.routePath = [];
    this.completedPath = [];
    this.remainingPath = [];
    this.milestones = [];

    this.runnerActive = false;
    this.runnerPaused = false;
    this.runnerTarget = null;
    this.runnerDisplay = null;
    this.runnerPrev = null;
    this.runnerAnimStart = 0;

    this.flyFrom = null;
    this.flyTo = null;
    this.flyStart = 0;

    this.tiles = new Map();
    this.loading = new Set();
    this.failed = new Map();

    this.dragMode = null;
    this.dragWpIdx = -1;
    this.dragMoved = false;
    this.dragOrigin = [0, 0];
    this.dragMapStart = [0, 0];
    this.hoverWpIdx = -1;

    this._bindEvents();
    this._resize();
    window.addEventListener("resize", () => this._resize());
    requestAnimationFrame((ts) => this._frame(ts));
  }

  _resize() {
    const dpr = window.devicePixelRatio || 1;
    const rect = this.canvas.getBoundingClientRect();
    this.width = Math.max(1, rect.width);
    this.height = Math.max(1, rect.height);
    this.canvas.width = Math.round(this.width * dpr);
    this.canvas.height = Math.round(this.height * dpr);
    this.dpr = dpr;
  }

  _bindEvents() {
    this.canvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      this.canvas.setPointerCapture(e.pointerId);
      this.flyTo = null;
      this.dragOrigin = [e.clientX, e.clientY];
      this.dragMapStart = [this.x, this.y];
      this.dragMoved = false;

      const hit = this.routeEditable ? this._hitWaypoint(e.clientX, e.clientY) : -1;
      if (hit >= 0) {
        this.dragMode = "waypoint";
        this.dragWpIdx = hit;
      } else {
        this.dragMode = "pan";
        this.dragWpIdx = -1;
      }
      this.canvas.style.cursor = "grabbing";
    });

    this.canvas.addEventListener("pointermove", (e) => {
      if (!this.dragMode) {
        const hit = this.routeEditable ? this._hitWaypoint(e.clientX, e.clientY) : -1;
        if (hit !== this.hoverWpIdx) {
          this.hoverWpIdx = hit;
          this.canvas.style.cursor = hit >= 0 ? "grab" : (this.mode === "run" && this.routeEditable ? "crosshair" : "grab");
        }
        return;
      }
      const dx = e.clientX - this.dragOrigin[0];
      const dy = e.clientY - this.dragOrigin[1];
      if (Math.hypot(dx, dy) >= 4) this.dragMoved = true;
      if (!this.dragMoved) return;

      if (this.dragMode === "pan") {
        this.x = this.dragMapStart[0] - dx;
        this.y = this.dragMapStart[1] - dy;
        this._normalize();
      } else if (this.dragMode === "waypoint") {
        const geo = this._screenToGeo(e.clientX, e.clientY);
        if (geo) this.cb.onWaypointDrag(this.dragWpIdx, geo[0], geo[1], false);
      }
    });

    this.canvas.addEventListener("pointerup", (e) => {
      if (e.button !== 0 || !this.dragMode) return;
      const mode = this.dragMode;
      const idx = this.dragWpIdx;
      const moved = this.dragMoved;
      this.dragMode = null;
      this.dragWpIdx = -1;
      this.canvas.style.cursor = this.hoverWpIdx >= 0 ? "grab" : (this.mode === "run" && this.routeEditable ? "crosshair" : "grab");

      if (mode === "waypoint" && moved) {
        const geo = this._screenToGeo(e.clientX, e.clientY);
        if (geo) this.cb.onWaypointDrag(idx, geo[0], geo[1], true);
        return;
      }
      if (!moved) {
        const geo = this._screenToGeo(this.dragOrigin[0], this.dragOrigin[1]);
        if (!geo) return;
        if (this.mode === "run" && this.routeEditable) this.cb.onWaypointAdd(geo[0], geo[1]);
        else if (this.mode === "pin") this.cb.onPick(geo[0], geo[1]);
      }
    });

    this.canvas.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      if (this.mode === "run" && this.routeEditable) {
        const hit = this._hitWaypoint(e.clientX, e.clientY, 18);
        if (hit >= 0) this.cb.onWaypointRemove(hit);
      }
    });

    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      if (!e.deltaY) return;
      this.changeZoom(e.deltaY < 0 ? 1 : -1, e.clientX, e.clientY);
    }, { passive: false });
  }

  _normalize() {
    const world = TILE_SIZE * Math.pow(2, this.zoom);
    this.x = ((this.x % world) + world) % world;
    this.y = clamp(this.y, 0, world);
  }

  _toDisplay(lat, lon) {
    return isGcjStyle(this.style) ? wgs84ToGcj02(lat, lon) : [lat, lon];
  }

  _fromDisplay(lat, lon) {
    return isGcjStyle(this.style) ? gcj02ToWgs84(lat, lon) : [lat, lon];
  }

  getCenterWgs84() {
    const [dLat, dLon] = unproject(this.x, this.y, this.zoom);
    return this._fromDisplay(dLat, dLon);
  }

  setStyle(nextStyle) {
    if (!MAP_META[nextStyle] || nextStyle === this.style) return;
    const oldGcj = isGcjStyle(this.style);
    const newGcj = isGcjStyle(nextStyle);
    if (oldGcj !== newGcj) {
      const [cLat, cLon] = this.getCenterWgs84();
      this.style = nextStyle;
      const [dLat, dLon] = this._toDisplay(cLat, cLon);
      [this.x, this.y] = project(dLat, dLon, this.zoom);
      this._normalize();
      this.flyTo = null;
    } else {
      this.style = nextStyle;
    }
    this.failed.clear();
  }

  _geoToScreen(lat, lon) {
    const [dLat, dLon] = this._toDisplay(lat, lon);
    const [px, py] = project(dLat, dLon, this.zoom);
    const world = TILE_SIZE * Math.pow(2, this.zoom);
    const sx = this.width / 2 + (((px - this.x + world / 2) % world + world) % world) - world / 2;
    const sy = this.height / 2 + (py - this.y);
    return [sx, sy];
  }

  _screenToGeo(sx, sy) {
    const wx = this.x + (sx - this.width / 2);
    const wy = this.y + (sy - this.height / 2);
    const world = TILE_SIZE * Math.pow(2, this.zoom);
    if (wy < 0 || wy > world) return null;
    const [dLat, dLon] = unproject(wx, wy, this.zoom);
    return this._fromDisplay(dLat, dLon);
  }

  _hitWaypoint(sx, sy, radius = 15) {
    if (this.mode !== "run" || !this.waypoints.length) return -1;
    let best = -1;
    let bestDist = radius;
    this.waypoints.forEach(([lat, lon], i) => {
      const [wx, wy] = this._geoToScreen(lat, lon);
      const d = Math.hypot(sx - wx, sy - wy);
      if (d <= bestDist) { bestDist = d; best = i; }
    });
    return best;
  }

  centerOn(lat, lon, zoom = null, animate = true, leftInset = 0) {
    const oldZoom = this.zoom;
    const targetZoom = zoom === null ? oldZoom : clamp(Math.round(zoom), 2, 19);
    const [dLat, dLon] = this._toDisplay(lat, lon);
    const [tx0, ty] = project(dLat, dLon, targetZoom);
    const tx = tx0 - leftInset / 2;
    if (!animate || Math.abs(targetZoom - oldZoom) > 4) {
      this.zoom = targetZoom;
      this.x = tx;
      this.y = ty;
      this._normalize();
      this.flyTo = null;
      return;
    }
    if (targetZoom !== oldZoom) {
      const scale = Math.pow(2, targetZoom - oldZoom);
      this.x *= scale;
      this.y *= scale;
      this.zoom = targetZoom;
      this._normalize();
    }
    const world = TILE_SIZE * Math.pow(2, targetZoom);
    const dx = (((tx - this.x + world / 2) % world + world) % world) - world / 2;
    this.flyFrom = [this.x, this.y, targetZoom];
    this.flyTo = [this.x + dx, ty, targetZoom];
    this.flyStart = performance.now();
  }

  fitPoints(pts, leftInset = 0) {
    if (!pts.length) return;
    if (pts.length === 1) { this.centerOn(pts[0][0], pts[0][1], 15, true, leftInset); return; }
    let minLat = 90, maxLat = -90, minLon = 180, maxLon = -180;
    for (const [lat, lon] of pts) {
      const [dLat, dLon] = this._toDisplay(lat, lon);
      minLat = Math.min(minLat, dLat); maxLat = Math.max(maxLat, dLat);
      minLon = Math.min(minLon, dLon); maxLon = Math.max(maxLon, dLon);
    }
    const cLat = (minLat + maxLat) / 2;
    const cLon = (minLon + maxLon) / 2;
    const availW = Math.max(300, this.width - leftInset - 80);
    const availH = Math.max(240, this.height - 160);
    let bestZ = 14;
    for (let z = 17; z >= 4; z--) {
      const [x1, y1] = project(maxLat, minLon, z);
      const [x2, y2] = project(minLat, maxLon, z);
      if (Math.abs(x2 - x1) <= availW * 0.78 && Math.abs(y2 - y1) <= availH * 0.78) {
        bestZ = z;
        break;
      }
    }
    this.zoom = bestZ;
    const [tx, ty] = project(cLat, cLon, bestZ);
    this.x = tx - leftInset / 2;
    this.y = ty;
    this._normalize();
    this.flyTo = null;
  }

  changeZoom(delta, px = null, py = null) {
    this.flyTo = null;
    const next = clamp(this.zoom + delta, 2, 19);
    if (next === this.zoom) return;
    const dx = px === null ? 0 : px - this.width / 2;
    const dy = py === null ? 0 : py - this.height / 2;
    const factor = Math.pow(2, next - this.zoom);
    this.x = (this.x + dx) * factor - dx;
    this.y = (this.y + dy) * factor - dy;
    this.zoom = next;
    this._normalize();
  }

  setRunnerState(active, paused, lat, lon, bearing, completed, remaining) {
    this.runnerActive = active;
    this.runnerPaused = paused;
    this.completedPath = completed || [];
    this.remainingPath = remaining || [];
    if (!active || lat === null || lon === null) {
      this.runnerTarget = null;
      this.runnerDisplay = null;
      this.runnerPrev = null;
      return;
    }
    if (!this.runnerDisplay) {
      this.runnerDisplay = [lat, lon, bearing];
      this.runnerPrev = [lat, lon, bearing];
    } else {
      this.runnerPrev = [...this.runnerDisplay];
    }
    this.runnerTarget = [lat, lon, bearing];
    this.runnerAnimStart = performance.now();
  }

  _fetchTile(key) {
    if (this.loading.has(key)) return;
    this.loading.add(key);
    const [style, z, x, y] = key.split(":");
    const img = new Image();
    img.onload = () => {
      this.loading.delete(key);
      this.tiles.set(key, img);
      if (this.tiles.size > 400) {
        const firstKey = this.tiles.keys().next().value;
        this.tiles.delete(firstKey);
      }
    };
    img.onerror = () => {
      this.loading.delete(key);
      this.failed.set(key, performance.now() + 16000);
    };
    img.src = `/tiles/${style}/${z}/${x}/${y}.png`;
  }

  _drawFallbackTile(ctx, style, z, tx, ty, dx, dy) {
    for (const dz of [1, 2]) {
      const pz = z - dz;
      if (pz < 2) break;
      const scale = 1 << dz;
      const pkey = `${style}:${pz}:${tx >> dz}:${ty >> dz}`;
      const parent = this.tiles.get(pkey);
      if (parent) {
        const srcSize = TILE_SIZE / scale;
        const sx = (tx % scale) * srcSize;
        const sy = (ty % scale) * srcSize;
        ctx.drawImage(parent, sx, sy, srcSize, srcSize, dx, dy, TILE_SIZE, TILE_SIZE);
        return true;
      }
    }
    return false;
  }

  _frame(now) {
    if (this.flyTo && this.flyFrom) {
      const t = Math.min(1, (now - this.flyStart) / 360);
      const eased = 1 - Math.pow(1 - t, 3);
      this.zoom = this.flyTo[2];
      this.x = this.flyFrom[0] + (this.flyTo[0] - this.flyFrom[0]) * eased;
      this.y = this.flyFrom[1] + (this.flyTo[1] - this.flyFrom[1]) * eased;
      this._normalize();
      if (t >= 1) this.flyTo = null;
    }

    if (this.runnerActive && this.runnerTarget && !this.runnerPaused && this.runnerPrev) {
      const t = Math.min(1, (now - this.runnerAnimStart) / 920);
      const [lat0, lon0, b0] = this.runnerPrev;
      const [lat1, lon1, b1] = this.runnerTarget;
      const diff = (((b1 - b0 + 540) % 360) - 180);
      this.runnerDisplay = [lat0 + (lat1 - lat0) * t, lon0 + (lon1 - lon0) * t, (b0 + diff * t + 360) % 360];
    }

    this._render(now);
    requestAnimationFrame((ts) => this._frame(ts));
  }

  _render(now) {
    const ctx = this.ctx;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = (MAP_META[this.style] || MAP_META.dark).bg;
    ctx.fillRect(0, 0, this.width, this.height);

    const originX = this.x - this.width / 2;
    const originY = this.y - this.height / 2;
    const cols = 1 << this.zoom;
    const yStart = Math.max(0, Math.floor(originY / TILE_SIZE));
    const yEnd = Math.min(cols, Math.ceil((originY + this.height) / TILE_SIZE));
    const xStart = Math.floor(originX / TILE_SIZE);
    const xEnd = Math.ceil((originX + this.width) / TILE_SIZE);

    const waiting = [];
    for (const [k, until] of this.failed.entries()) {
      if (until <= now) this.failed.delete(k);
    }

    for (let ty = yStart; ty < yEnd; ty++) {
      for (let tx = xStart; tx < xEnd; tx++) {
        const wx = ((tx % cols) + cols) % cols;
        const key = `${this.style}:${this.zoom}:${wx}:${ty}`;
        const dx = Math.round(tx * TILE_SIZE - originX);
        const dy = Math.round(ty * TILE_SIZE - originY);
        const tile = this.tiles.get(key);
        if (tile) {
          ctx.drawImage(tile, dx, dy, TILE_SIZE, TILE_SIZE);
        } else {
          this._drawFallbackTile(ctx, this.style, this.zoom, wx, ty, dx, dy);
          if (!this.failed.has(key) && !this.loading.has(key)) {
            const dist = (dx + 128 - this.width / 2) ** 2 + (dy + 128 - this.height / 2) ** 2;
            waiting.push([dist, key]);
          }
        }
      }
    }
    waiting.sort((a, b) => a[0] - b[0]);
    for (const [, key] of waiting) {
      if (this.loading.size >= 8) break;
      this._fetchTile(key);
    }

    if (this.mode === "run") this._drawRoute(ctx, now);
    else if (this.marker) this._drawPin(ctx, this.marker[0], this.marker[1], now);

    this._drawScaleBar(ctx);
  }

  _drawPin(ctx, lat, lon, now) {
    const [sx, sy] = this._geoToScreen(lat, lon);
    if (this.pinPulsing) {
      const p = ((now / 1000) * 0.9) % 1;
      ctx.beginPath();
      ctx.arc(sx, sy, 12 + p * 26, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(16, 185, 129, ${0.42 * (1 - p)})`;
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(sx, sy, 18, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(16, 185, 129, 0.22)";
    ctx.fill();

    ctx.beginPath();
    ctx.arc(sx, sy, 9.5, 0, Math.PI * 2);
    ctx.fillStyle = "#10b981";
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(sx, sy, 3.2, 0, Math.PI * 2);
    ctx.fillStyle = "#ffffff";
    ctx.fill();
  }

  _strokePolyline(ctx, pts) {
    if (pts.length < 2) return;
    ctx.beginPath();
    pts.forEach(([lat, lon], idx) => {
      const [sx, sy] = this._geoToScreen(lat, lon);
      if (idx === 0) ctx.moveTo(sx, sy);
      else ctx.lineTo(sx, sy);
    });
  }

  _drawRoute(ctx, now) {
    const isDarkMap = this.style === "dark" || this.style === "amap_dark" || this.style === "satellite";
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    if (this.runnerActive && (this.completedPath.length || this.remainingPath.length)) {
      if (this.remainingPath.length >= 2) {
        this._strokePolyline(ctx, this.remainingPath);
        ctx.lineWidth = 6.5;
        ctx.strokeStyle = "rgba(10, 20, 30, 0.35)";
        ctx.stroke();
        ctx.setLineDash([8, 7]);
        ctx.lineWidth = 3.8;
        ctx.strokeStyle = isDarkMap ? "rgba(143, 168, 199, 0.85)" : "rgba(100, 116, 139, 0.72)";
        ctx.stroke();
        ctx.setLineDash([]);
      }
      if (this.completedPath.length >= 2) {
        this._strokePolyline(ctx, this.completedPath);
        ctx.lineWidth = 11;
        ctx.strokeStyle = "rgba(16, 199, 148, 0.26)";
        ctx.stroke();
        ctx.lineWidth = 4.8;
        ctx.strokeStyle = "#14d49e";
        ctx.stroke();
      }
    } else if (this.routePath.length >= 2) {
      this._strokePolyline(ctx, this.routePath);
      ctx.lineWidth = 11;
      ctx.strokeStyle = "rgba(16, 185, 129, 0.22)";
      ctx.stroke();
      ctx.lineWidth = 7;
      ctx.strokeStyle = "rgba(8, 36, 28, 0.45)";
      ctx.stroke();
      ctx.lineWidth = 4.2;
      ctx.strokeStyle = "#17c78f";
      ctx.stroke();
      this._drawArrows(ctx, this.routePath);
    }

    // Milestones (dedup screen overlap)
    const drawn = [];
    for (const [lat, lon, label] of this.milestones) {
      const [sx, sy] = this._geoToScreen(lat, lon);
      if (drawn.some(([px, py]) => Math.hypot(sx - px, sy - py) < 40)) continue;
      drawn.push([sx, sy]);
      this._drawPillLabel(ctx, sx, sy, label, isDarkMap);
    }

    // Waypoints
    const total = this.waypoints.length;
    const isClosed = total >= 3 && haversineMeters(...this.waypoints[0], ...this.waypoints[total - 1]) < 8;
    this.waypoints.forEach(([lat, lon], idx) => {
      if (isClosed && idx === total - 1) return;
      const [sx, sy] = this._geoToScreen(lat, lon);
      const hovered = idx === this.hoverWpIdx;
      if (idx === 0) this._drawBadge(ctx, sx, sy, "起", "#10b981", hovered);
      else if (idx === total - 1 && !isClosed) this._drawBadge(ctx, sx, sy, "终", "#f06347", hovered);
      else {
        if (hovered) {
          ctx.beginPath();
          ctx.arc(sx, sy, 13, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
          ctx.fill();
        }
        ctx.beginPath();
        ctx.arc(sx, sy, hovered ? 7.5 : 5.5, 0, Math.PI * 2);
        ctx.fillStyle = "#f8fafc";
        ctx.fill();
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = "#10b981";
        ctx.stroke();
      }
    });

    if (this.runnerActive && this.runnerDisplay) {
      this._drawRunner(ctx, ...this.runnerDisplay, now);
    }
  }

  _drawArrows(ctx, pts) {
    let acc = 0;
    let prev = this._geoToScreen(...pts[0]);
    for (let i = 1; i < pts.length; i++) {
      const cur = this._geoToScreen(...pts[i]);
      const dx = cur[0] - prev[0];
      const dy = cur[1] - prev[1];
      const len = Math.hypot(dx, dy);
      if (len < 0.1) continue;
      acc += len;
      if (acc >= 92) {
        acc = 0;
        ctx.save();
        ctx.translate((prev[0] + cur[0]) / 2, (prev[1] + cur[1]) / 2);
        ctx.rotate(Math.atan2(dy, dx));
        ctx.beginPath();
        ctx.moveTo(-3.5, -3.5);
        ctx.lineTo(3, 0);
        ctx.lineTo(-3.5, 3.5);
        ctx.lineWidth = 1.8;
        ctx.strokeStyle = "rgba(255,255,255,0.9)";
        ctx.stroke();
        ctx.restore();
      }
      prev = cur;
    }
  }

  _drawPillLabel(ctx, x, y, text, dark) {
    ctx.font = "700 10.5px 'Segoe UI', 'Microsoft YaHei UI', sans-serif";
    const w = ctx.measureText(text).width + 12;
    const h = 18;
    ctx.beginPath();
    ctx.roundRect(x - w / 2, y - h / 2, w, h, 9);
    ctx.fillStyle = dark ? "rgba(16, 22, 32, 0.92)" : "rgba(255, 255, 255, 0.95)";
    ctx.fill();
    ctx.lineWidth = 1;
    ctx.strokeStyle = "rgba(16, 185, 129, 0.72)";
    ctx.stroke();
    ctx.fillStyle = dark ? "#ebf5f2" : "#1a2633";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, x, y + 0.5);
  }

  _drawBadge(ctx, x, y, text, color, hovered) {
    if (hovered) {
      ctx.beginPath();
      ctx.arc(x, y, 18, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(x, y, hovered ? 12.5 : 11, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 2.2;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();

    ctx.font = "700 10.5px 'Segoe UI', 'Microsoft YaHei UI', sans-serif";
    ctx.fillStyle = "#ffffff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, x, y + 0.5);
  }

  _drawRunner(ctx, lat, lon, bearingDeg, now) {
    const [sx, sy] = this._geoToScreen(lat, lon);
    if (!this.runnerPaused) {
      const p = ((now / 1000) * 1.1) % 1;
      ctx.beginPath();
      ctx.arc(sx, sy, 12 + p * 26, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(34, 211, 238, ${0.42 * (1 - p)})`;
      ctx.fill();
    }
    const ang = (bearingDeg * Math.PI) / 180 - Math.PI / 2;
    const spread = (28 * Math.PI) / 180;
    const grad = ctx.createRadialGradient(sx, sy, 4, sx, sy, 34);
    grad.addColorStop(0, "rgba(34, 211, 238, 0.48)");
    grad.addColorStop(1, "rgba(34, 211, 238, 0)");
    ctx.beginPath();
    ctx.moveTo(sx, sy);
    ctx.arc(sx, sy, 34, ang - spread, ang + spread);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    ctx.arc(sx, sy, 9.5, 0, Math.PI * 2);
    ctx.fillStyle = this.runnerPaused ? "#f59e0b" : "#0ab8d9";
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();
  }

  _drawScaleBar(ctx) {
    const [cLat] = this.getCenterWgs84();
    const mPerPx = (156543.03392 * Math.cos((cLat * Math.PI) / 180)) / Math.pow(2, this.zoom);
    const targetM = mPerPx * 90;
    if (targetM <= 0) return;
    const steps = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000];
    const chosen = steps.find((s) => s >= targetM * 0.65) || steps[steps.length - 1];
    const pxLen = clamp(chosen / Math.max(1e-6, mPerPx), 32, 140);
    const label = chosen >= 1000 ? `${chosen / 1000} km` : `${chosen} m`;
    const dark = this.style === "dark" || this.style === "amap_dark" || this.style === "satellite";

    const x2 = this.width - 74;
    const x1 = x2 - pxLen;
    const y = this.height - 48;
    ctx.beginPath();
    ctx.moveTo(x1, y - 5);
    ctx.lineTo(x1, y);
    ctx.lineTo(x2, y);
    ctx.lineTo(x2, y - 5);
    ctx.lineWidth = 2;
    ctx.strokeStyle = dark ? "rgba(255,255,255,0.85)" : "rgba(26,36,50,0.8)";
    ctx.stroke();

    ctx.font = "700 10.5px 'Segoe UI', 'Microsoft YaHei UI', sans-serif";
    ctx.fillStyle = dark ? "rgba(255,255,255,0.88)" : "rgba(26,36,50,0.85)";
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.fillText(label, (x1 + x2) / 2, y - 4);
  }
}

/* ---------- App State & UI Controller ---------- */

const TERMS_VERSION = "1";

const appState = {
  mode: "pin",
  selected: null,
  waypoints: [],
  routePath: [],
  totalDistanceM: 0,
  milestones: [],
  simMode: "idle",
  simPhase: "idle",
  searchProvider: "cn",
  transportMode: "run",
  speedKmh: 11.0,
  loopMode: "loop",
  snapToRoad: false,
  naturalVariation: true,
  lapLaneOffset: true,
  occasionalPause: false,
  targetDistanceM: 0,
  targetDurationS: 0,
  autoRestoreOnTarget: true,
  followRunner: true,
  termsAccepted: false,
  onboardingDone: false,
  dockCollapsed: false,
  busy: false,
  appVersion: "4.1.0",
  updateInfo: null,
};

let map = null;
let routeSyncSeq = 0;

function transportVerb(mode = appState.transportMode) {
  if (mode === "bike") return "骑行";
  if (mode === "drive") return "驾车";
  return "跑步";
}

function showFeedback(text, warn = false) {
  const el = $("feedback-banner");
  el.textContent = text;
  el.hidden = !text;
  el.classList.toggle("warn", Boolean(warn));
}

function updateContextHint() {
  const note = $("map-note");
  const verb = transportVerb();
  if (appState.mode === "pin") note.textContent = "点击地图任意位置选择传送坐标";
  else if (appState.simMode === "running") note.textContent = `模拟${verb}进行中 · 可实时拖动左侧速度滑块`;
  else note.textContent = `点击地图添加${verb}节点 · 拖动节点微调 · 右键删除`;
}

function dockInset() {
  return appState.dockCollapsed ? 0 : 410;
}

function setColorScheme(mode) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const sysDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const resolved = mode === "dark" || mode === "light" ? mode : (sysDark ? "dark" : "light");
  meta.content = mode === "dark" || mode === "light" ? mode : "light dark";
  try {
    if (mode === "dark" || mode === "light") localStorage.setItem("color-scheme", mode);
    else localStorage.removeItem("color-scheme");
  } catch (e) {}
  return resolved;
}

function toggleColorScheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const sysDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const currentlyDark = meta.content === "dark" || (meta.content !== "light" && sysDark);
  const target = currentlyDark ? "light" : "dark";
  const nextPref = (target === "dark") === sysDark ? "system" : target;
  setColorScheme(nextPref);
  api("/api/prefs", { color_scheme: nextPref }).catch(() => {});
}

function syncSliderVars(slider) {
  slider.style.setProperty("--attr-min", slider.min || 3);
  slider.style.setProperty("--attr-max", slider.max || 20);
  slider.style.setProperty("--control-value", slider.value);
}

function setMode(mode) {
  appState.mode = mode;
  $("mode-pin-btn").classList.toggle("active", mode === "pin");
  $("mode-pin-btn").setAttribute("aria-selected", String(mode === "pin"));
  $("mode-run-btn").classList.toggle("active", mode === "run");
  $("mode-run-btn").setAttribute("aria-selected", String(mode === "run"));
  $("panel-pin").hidden = mode !== "pin";
  $("panel-run").hidden = mode !== "run";
  $("cta-pin").hidden = mode !== "pin";
  $("cta-run").hidden = mode !== "run";
  map.mode = mode;
  updateContextHint();
  updateControls();
}

function setMapStyle(style) {
  if (!MAP_META[style]) return;
  map.setStyle(style);
  document.querySelectorAll("[data-map-style]").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.mapStyle === style));
  });
  const link = $("attribution-link");
  link.textContent = MAP_META[style].credit;
  link.href = MAP_META[style].url;
}

function setSearchProvider(provider, persist = false) {
  appState.searchProvider = provider === "osm" ? "osm" : "cn";
  const btn = $("search-provider-btn");
  if (btn) {
    btn.textContent = appState.searchProvider === "cn" ? "国内" : "OSM";
    btn.title = appState.searchProvider === "cn"
      ? "当前：国内中文 POI 搜索（点击切换为 OSM 全球）"
      : "当前：OSM 全球搜索（点击切换为国内中文 POI）";
  }
  if (persist) {
    api("/api/prefs", { search_provider: appState.searchProvider }).catch(() => {});
  }
}

function selectPin(place, center = false) {
  appState.selected = place;
  $("pin-place-name").textContent = place.name;
  $("pin-coords").textContent = `${place.lat.toFixed(5)}, ${place.lon.toFixed(5)}`;
  map.marker = [place.lat, place.lon];
  if (center) {
    map.centerOn(place.lat, place.lon, 15, true, dockInset());
    $("search-results").hidden = true;
  }
  showFeedback("");
  updateControls();
}

function renderHistory(history) {
  const list = $("recents-list");
  list.replaceChildren();
  if (!history.length) {
    const empty = document.createElement("div");
    empty.className = "muted-note";
    empty.textContent = "开始定位后，常用地点会保存在这里";
    list.append(empty);
    return;
  }
  history.forEach((place, idx) => {
    const row = document.createElement("div");
    row.className = "recent-item";

    const pick = document.createElement("button");
    pick.className = "recent-pick";
    pick.type = "button";
    pick.title = place.name;
    const title = document.createElement("strong");
    title.textContent = place.name;
    const coords = document.createElement("small");
    coords.textContent = `${place.lat.toFixed(5)}, ${place.lon.toFixed(5)}`;
    pick.append(title, coords);
    pick.onclick = () => selectPin(place, true);

    const del = document.createElement("button");
    del.className = "icon-btn";
    del.type = "button";
    del.title = "删除此记录";
    del.setAttribute("aria-label", `删除 ${place.name}`);
    del.innerHTML = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>';
    del.onclick = async () => {
      try {
        const res = await api("/api/history/delete", { index: idx });
        renderHistory(res.history);
      } catch (e) {
        showFeedback(e.message, true);
      }
    };
    row.append(pick, del);
    list.append(row);
  });
}

function applyRouteData(data, fit = false) {
  appState.waypoints = data.waypoints || [];
  appState.routePath = data.route_path || [];
  appState.totalDistanceM = data.total_distance_m || 0;
  appState.milestones = data.milestones || [];
  map.waypoints = appState.waypoints;
  map.routePath = appState.routePath;
  map.milestones = appState.milestones;
  refreshRouteMetrics();
  updateControls();
  if (fit && appState.routePath.length) {
    map.fitPoints(appState.routePath, dockInset());
  }
}

async function syncRouteToBackend(fit = false, snapOverride = null) {
  const seq = ++routeSyncSeq;
  const snap = snapOverride === null ? appState.snapToRoad : snapOverride;
  if (appState.waypoints.length < 2 || !snap) {
    const data = await api("/api/route/set", {
      waypoints: appState.waypoints,
      snap: false,
      transport_mode: appState.transportMode,
    });
    if (seq === routeSyncSeq) applyRouteData(data, fit);
    return;
  }
  const data = await api("/api/route/set", {
    waypoints: appState.waypoints,
    snap: true,
    transport_mode: appState.transportMode,
  });
  if (seq !== routeSyncSeq) return;
  applyRouteData(data, fit);
  if (data.warn) showFeedback(data.warn, true);
  else showFeedback("");
}

function refreshRouteMetrics() {
  $("route-dist").textContent = formatDistance(appState.totalDistanceM);
  const eta = appState.totalDistanceM > 0 ? appState.totalDistanceM / Math.max(0.5, appState.speedKmh / 3.6) : 0;
  $("route-eta").textContent = formatDuration(eta);
  $("route-pts").textContent = String(appState.waypoints.length);
}

async function generateLoopByBtn(btn) {
  if (appState.simMode === "running") return;
  const dist = Number(btn.dataset.dist);
  const kind = btn.dataset.kind;
  const [lat, lon] = appState.waypoints[0] ||
    (appState.selected ? [appState.selected.lat, appState.selected.lon] : map.getCenterWgs84());
  showFeedback(kind === "oval" ? "正在生成标准操场跑道…" : `正在沿路网生成 ${formatDistance(dist)} 环线…`);
  try {
    const res = await api("/api/route/generate", {
      lat,
      lon,
      distance_m: dist,
      kind,
      transport_mode: appState.transportMode,
    });
    applyRouteData(res, true);
    if (kind === "oval") showFeedback(`已生成 ${formatDistance(res.total_distance_m)} 操场跑道`);
    else showFeedback(
      res.snapped ? `已生成贴合道路环线（${formatDistance(res.total_distance_m)}）`
                  : `离线模式：已生成几何环线（${formatDistance(res.total_distance_m)}）`,
      !res.snapped
    );
  } catch (e) {
    showFeedback(`环线生成失败：${e.message}`, true);
  }
}

function applyTransportMode(mode, { resetSpeed = false, persist = false, resnap = false } = {}) {
  const next = TRANSPORT_CFG[mode] ? mode : "run";
  const cfg = TRANSPORT_CFG[next];
  appState.transportMode = next;

  document.querySelectorAll(".transport-btn").forEach((b) => {
    const active = b.dataset.transport === next;
    b.classList.toggle("active", active);
    b.setAttribute("aria-pressed", String(active));
  });

  const slider = $("speed-slider");
  slider.min = String(cfg.min);
  slider.max = String(cfg.max);
  slider.step = next === "drive" ? "1" : "0.1";

  // Rebuild preset speed chips
  const presetRow = $("preset-row");
  presetRow.replaceChildren();
  cfg.presets.forEach((p) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip-btn speed-chip";
    btn.dataset.speed = String(p.speed);
    btn.textContent = p.label;
    btn.onclick = () => updateSpeedUI(p.speed, true);
    presetRow.append(btn);
  });

  // Rebuild quick loop buttons
  const genRow = $("gen-row");
  genRow.replaceChildren();
  const editable = !appState.busy && appState.simMode !== "running";
  cfg.loops.forEach((lp) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip-btn gen-btn";
    btn.dataset.dist = String(lp.dist);
    btn.dataset.kind = lp.kind;
    btn.textContent = lp.label;
    btn.disabled = !editable;
    btn.onclick = () => generateLoopByBtn(btn);
    genRow.append(btn);
  });

  const startSpan = $("run-start-btn")?.querySelector("span");
  if (startSpan) startSpan.textContent = `开始模拟${transportVerb(next)}`;

  const nextSpeed = resetSpeed ? cfg.defaultSpeed : clamp(appState.speedKmh, cfg.min, cfg.max);
  updateSpeedUI(nextSpeed, persist);
  updateContextHint();

  if (persist) {
    api("/api/prefs", { transport_mode: next, speed_kmh: appState.speedKmh }).catch(() => {});
  }
  if (resnap && appState.waypoints.length >= 2 && appState.snapToRoad && appState.simMode !== "running") {
    syncRouteToBackend(false);
  }
}

function updateSpeedUI(kmh, pushToBackend = true) {
  const cfg = TRANSPORT_CFG[appState.transportMode] || TRANSPORT_CFG.run;
  appState.speedKmh = clamp(Number(kmh), cfg.min, cfg.max);
  const slider = $("speed-slider");
  slider.value = appState.speedKmh.toFixed(1);
  slider.setAttribute("aria-valuetext", `${appState.speedKmh.toFixed(1)} 公里每小时`);
  syncSliderVars(slider);
  if (appState.transportMode === "run") {
    $("speed-label").textContent = `${appState.speedKmh.toFixed(1)} km/h`;
    $("pace-label").textContent = formatPace(appState.speedKmh);
  } else {
    $("speed-label").textContent = `${cfg.label}模式 · ${formatPace(appState.speedKmh)}`;
    $("pace-label").textContent = `${appState.speedKmh.toFixed(1)} km/h`;
  }
  document.querySelectorAll(".speed-chip").forEach((btn) => {
    btn.classList.toggle("active-chip", Math.abs(Number(btn.dataset.speed) - appState.speedKmh) < 0.25);
  });
  refreshRouteMetrics();
  if (pushToBackend) {
    api("/api/run/options", { speed_kmh: appState.speedKmh }).catch(() => {});
  }
}

function syncTargetInputs(distM, durS, pushToBackend = false) {
  appState.targetDistanceM = Math.max(0, Number(distM) || 0);
  appState.targetDurationS = Math.max(0, Number(durS) || 0);
  const kmVal = appState.targetDistanceM > 0 ? Number((appState.targetDistanceM / 1000).toFixed(2)) : 0;
  const minVal = appState.targetDurationS > 0 ? Math.round(appState.targetDurationS / 60) : 0;
  $("target-dist-input").value = String(kmVal);
  $("target-min-input").value = String(minVal);
  document.querySelectorAll(".goal-preset").forEach((b) => {
    const bKm = Number(b.dataset.goalKm || 0);
    const bMin = Number(b.dataset.goalMin || 0);
    const active = Math.abs(bKm - kmVal) < 0.05 && bMin === minVal;
    b.classList.toggle("active-chip", active);
  });
  if (pushToBackend) {
    api("/api/run/options", {
      target_distance_m: appState.targetDistanceM,
      target_duration_s: appState.targetDurationS,
    }).catch(() => {});
  }
}

function applyRunTelemetry(snap, completed, remaining) {
  const isRunning = Boolean(snap);
  $("run-telemetry-card").hidden = !isRunning;
  $("live-hud").hidden = !isRunning;
  if (!snap) {
    map.setRunnerState(false, false, null, null, 0, [], []);
    return;
  }
  map.setRunnerState(true, snap.state !== "running" || Boolean(snap.micro_pause), snap.lat, snap.lon, snap.bearing_deg, completed, remaining);
  if (appState.followRunner && snap.state === "running") {
    map.centerOn(snap.lat, snap.lon, null, true, dockInset());
  }

  const verb = transportVerb(snap.transport_mode || appState.transportMode);
  const labelMap = {
    running: snap.micro_pause ? `⏸ 模拟等灯/停顿` : `● 模拟${verb}中`,
    paused: `⏸ 已暂停${verb}`,
    finished: snap.finish_reason ? `✓ ${snap.finish_reason}` : "✓ 已到达终点",
  };
  const statusText = labelMap[snap.state] || `实时${verb}遥测`;
  $("run-state-badge").textContent = statusText;
  const hasGoal = (snap.target_distance_m || 0) > 0 || (snap.target_duration_s || 0) > 0;
  const progressRatio = hasGoal ? (snap.target_progress || 0) : (snap.progress || 0);
  $("run-lap-badge").textContent = hasGoal
    ? `目标 ${Math.round(progressRatio * 100)}% · 第 ${snap.lap} 圈`
    : `第 ${snap.lap} 圈`;
  $("run-progress-fill").style.inlineSize = `${Math.round(clamp(progressRatio, 0, 1) * 100)}%`;
  $("tele-dist").textContent = formatDistance(snap.covered_distance_m);
  $("tele-time").textContent = formatDuration(snap.elapsed_s);
  $("tele-pace").textContent = snap.pace_text;
  $("tele-eta").textContent = formatDuration(snap.eta_s);

  $("hud-status-lbl").textContent = `${statusText} · 第 ${snap.lap} 圈`;
  const targetSuffix = (snap.target_distance_m || 0) > 0
    ? ` / 目标 ${formatDistance(snap.target_distance_m)}`
    : ` / ${formatDistance(snap.total_distance_m)}`;
  $("hud-metrics-lbl").textContent =
    `${formatDistance(snap.covered_distance_m)}${targetSuffix} · ${snap.pace_text} · ${formatDuration(snap.elapsed_s)}`;

  const paused = snap.state === "paused";
  const finished = snap.state === "finished";
  $("run-pause-btn").hidden = finished;
  $("hud-pause-btn").hidden = finished;
  const playSvg = '<polygon points="7,5 19,12 7,19" fill="currentColor" stroke="none"/>';
  const pauseSvg = '<rect x="6.5" y="5" width="3.8" height="14" rx="1" fill="currentColor" stroke="none"/><rect x="13.7" y="5" width="3.8" height="14" rx="1" fill="currentColor" stroke="none"/>';
  $("run-pause-icon").innerHTML = paused ? playSvg : pauseSvg;
  $("run-pause-lbl").textContent = paused ? `继续${verb}` : `暂停${verb}`;
  $("hud-pause-icon").innerHTML = paused ? playSvg : pauseSvg;
}

let lastDeviceState = null;
let guideTab = "ios";
let setupActionKey = "";
let helperActionBusy = false;

/* Modern Web Guidance: discrete display transition & top-layer exit fallback */
let _supportsDisplayTransition;
function canTransitionDisplay() {
  if (_supportsDisplayTransition !== undefined) return _supportsDisplayTransition;
  if (!window.CSS?.supports?.("transition-behavior", "allow-discrete") || !document.body) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText = "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = "none";
  _supportsDisplayTransition = getComputedStyle(probe).display === "block";
  probe.remove();
  return _supportsDisplayTransition;
}

function supportsTopLayerExit() {
  return Boolean(window.CSS?.supports?.("overlay", "auto")) && canTransitionDisplay();
}

async function closeTopLayer(dialog) {
  if (!dialog.open) return;
  if (!supportsTopLayerExit()) {
    dialog.setAttribute("data-closing", "");
    const animations = dialog.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 400)),
      ]);
    }
    if (!dialog.hasAttribute("data-closing")) return;
    dialog.removeAttribute("data-closing");
  }
  dialog.close();
}

function showGuideFeedback(text, warn = false) {
  const el = $("guide-feedback");
  if (!el) return;
  el.textContent = text;
  el.hidden = !text;
  el.classList.toggle("warn", Boolean(warn));
}

function setGuideTab(tab) {
  guideTab = tab === "android" ? "android" : "ios";
  $("guide-tab-ios").classList.toggle("active", guideTab === "ios");
  $("guide-tab-ios").setAttribute("aria-selected", String(guideTab === "ios"));
  $("guide-tab-android").classList.toggle("active", guideTab === "android");
  $("guide-tab-android").setAttribute("aria-selected", String(guideTab === "android"));
  $("guide-panel-ios").hidden = guideTab !== "ios";
  $("guide-panel-android").hidden = guideTab !== "android";
}

function openSetupGuide(preferredTab = null) {
  const dialog = $("setup-guide-dialog");
  if (!dialog) return;
  if (preferredTab) {
    setGuideTab(preferredTab);
  } else if (lastDeviceState?.active_platform === "android") {
    setGuideTab("android");
  } else {
    setGuideTab("ios");
  }
  showGuideFeedback("");
  renderGuideDiagnostics(lastDeviceState);
  if (!dialog.open) dialog.showModal();
}

function makeDiagPill(text, cls = "") {
  const span = document.createElement("span");
  span.className = `diag-pill${cls ? " " + cls : ""}`;
  span.textContent = text;
  return span;
}

function setStepDone(stepId, done) {
  const el = $(stepId);
  if (!el) return;
  el.classList.toggle("step-done", Boolean(done));
  const num = el.querySelector(".step-num");
  if (num) {
    num.textContent = done ? "✓" : (num.dataset.step || "");
  }
}

let lastDriverStage = "idle";

function renderDriverInstall(di) {
  if (!di || typeof di !== "object") return;
  const box = $("driver-progress-box");
  const fill = $("driver-progress-fill");
  const text = $("driver-progress-text");
  const cancelBtn = $("driver-cancel-btn");
  const installBtn = $("guide-ios-install-driver-btn");
  if (!box) return;

  const active = Boolean(di.running) || di.stage === "done" || di.stage === "error" || di.stage === "cancelled";
  box.hidden = !active;
  if (fill) fill.style.inlineSize = `${Math.round(clamp(Number(di.progress || 0), 0, 1) * 100)}%`;
  if (text) text.textContent = di.message || "";
  if (cancelBtn) cancelBtn.hidden = !(di.running && di.can_cancel);
  if (installBtn) {
    installBtn.disabled = Boolean(di.running);
    if (di.running) installBtn.textContent = "正在自动下载并安装驱动…";
    else if (lastDeviceState && !lastDeviceState.ios_driver_missing) installBtn.textContent = "✓ Apple 驱动已就绪（可点此修复）";
    else installBtn.textContent = "一键联网下载并安装 Apple 驱动";
  }

  if (di.stage !== lastDriverStage) {
    lastDriverStage = di.stage;
    if (di.stage === "done" && di.message) {
      showGuideFeedback(di.message, false);
    } else if ((di.stage === "error" || di.stage === "cancelled") && di.message) {
      showGuideFeedback(di.message, true);
    }
  }
}

async function startAppleDriverInstall() {
  openSetupGuide("ios");
  showGuideFeedback("正在准备从 Apple 官方联网下载并安装 USB 驱动…");
  try {
    const res = await api("/api/driver/install_apple", {});
    renderDriverInstall(res);
  } catch (e) {
    showGuideFeedback(`启动驱动安装失败：${e.message}`, true);
  }
}

function renderGuideDiagnostics(state) {
  const iosBox = $("ios-status-pills");
  const andBox = $("android-status-pills");
  if (!iosBox || !andBox) return;
  iosBox.replaceChildren();
  andBox.replaceChildren();

  const devices = state?.devices || [];
  const iosDev = devices.find((d) => d.platform === "ios") || null;
  const andDev = devices.find((d) => d.platform === "android") || null;

  const iosDriverOk = !state?.ios_driver_missing;
  const iosPairedOk = Boolean(iosDev && iosDev.paired);
  const iosDevModeOk = Boolean(iosDev && (!iosDev.has_dev_mode || iosDev.dev_mode_enabled === true));

  if (!iosDriverOk) {
    iosBox.append(makeDiagPill("✗ 缺少 Apple 驱动（点步骤 1 一键安装）", "warn"));
  } else {
    iosBox.append(makeDiagPill("✓ Apple 驱动就绪", "ok"));
  }

  if (!iosDev) {
    iosBox.append(makeDiagPill("未检测到 iPhone"));
  } else {
    iosBox.append(makeDiagPill(`✓ 已接入 ${iosDev.name || "iPhone"}`, "ok"));
    if (iosDev.paired) {
      iosBox.append(makeDiagPill("✓ 已信任此电脑", "ok"));
    } else {
      iosBox.append(makeDiagPill("✗ 待信任此电脑", "warn"));
    }
    if (iosDev.has_dev_mode) {
      if (iosDev.dev_mode_enabled === true) {
        iosBox.append(makeDiagPill("✓ 开发者模式已开启", "ok"));
      } else if (iosDev.dev_mode_enabled === false) {
        iosBox.append(makeDiagPill("✗ 开发者模式未开启", "warn"));
      }
    }
  }

  setStepDone("guide-ios-step1", iosDriverOk);
  setStepDone("guide-ios-step2", iosPairedOk);
  setStepDone("guide-ios-step3", iosPairedOk && iosDevModeOk);
  $("guide-ios-step1")?.classList.toggle("highlight-step", !iosDriverOk);
  $("guide-ios-step3")?.classList.toggle("highlight-step", iosDriverOk && iosPairedOk && !iosDevModeOk);

  const andAdbOk = Boolean(state?.adb_available);
  const andConnectedOk = Boolean(andDev && andDev.status_code !== "android_unauthorized");
  const andReadyOk = Boolean(andDev && andDev.status_code === "ready");

  if (andAdbOk) {
    andBox.append(makeDiagPill("✓ 内置 ADB 就绪", "ok"));
  } else {
    andBox.append(makeDiagPill("✗ 未找到 ADB", "warn"));
  }
  if (!andDev) {
    andBox.append(makeDiagPill("未检测到安卓设备"));
  } else if (andDev.status_code === "android_unauthorized") {
    andBox.append(makeDiagPill("✗ 等待手机点击允许 USB 调试", "warn"));
  } else {
    andBox.append(makeDiagPill(`✓ 已接入 ${andDev.name || "Android"}`, "ok"));
    if (andDev.helper_mock_allowed) {
      andBox.append(makeDiagPill("✓ 星图定位助手已授权", "ok"));
    } else if (andDev.status_code === "ready" && andDev.mock_mode === "cmd_location") {
      andBox.append(makeDiagPill("✓ 原生直连已就绪", "ok"));
    } else if (andDev.helper_installed) {
      andBox.append(makeDiagPill("✗ 已装助手，待在开发者选项选中", "warn"));
    } else {
      andBox.append(makeDiagPill("✗ 需安装并授权星图定位助手", "warn"));
    }
  }

  setStepDone("guide-and-step1", andAdbOk);
  setStepDone("guide-and-step2", andConnectedOk);
  setStepDone("guide-and-step3", andReadyOk);

  const anyReady = Boolean(state?.connected && state?.status_code === "ready");
  const readyBanner = $("guide-ready-banner");
  if (readyBanner) readyBanner.hidden = !anyReady;
  const doneBtn = $("guide-done-btn");
  if (doneBtn) {
    doneBtn.textContent = anyReady ? "🎉 开始使用星图定位" : "暂不配置，先看地图";
    doneBtn.className = anyReady ? "cta-primary compact-cta" : "cta-tonal compact-close";
  }

  if (state?.driver_install) {
    renderDriverInstall(state.driver_install);
  }
}

async function runHelperAction(endpoint, workingMsg, inGuide = false) {
  if (helperActionBusy) return;
  helperActionBusy = true;
  const targetSerial = lastDeviceState?.active_device?.serial || "";
  if (inGuide) showGuideFeedback(workingMsg);
  else showFeedback(workingMsg);
  try {
    const res = await api(endpoint, { serial: targetSerial });
    const msg = res.message || (res.ok ? "操作完成" : "操作未完成");
    const isWarn = !res.ok || res.needs_manual_select || res.status_code === "dev_mode_off";
    if (inGuide) showGuideFeedback(msg, isWarn);
    else showFeedback(msg, isWarn);
    await pollState();
  } catch (e) {
    if (inGuide) showGuideFeedback(e.message, true);
    else showFeedback(e.message, true);
  } finally {
    helperActionBusy = false;
  }
}

function renderSetupBanner(state) {
  const card = $("setup-action-card");
  if (!card) return;
  const code = state.error_code || state.status_code || "";
  let key = "";
  let title = "";
  let desc = "";
  let actions = [];

  if (code === "dev_mode_off") {
    key = "dev_mode_off";
    title = "iPhone 尚未开启「开发者模式」（首次使用必做）";
    desc = "Apple 默认隐藏该选项。点下方按钮即可在手机设置里显示它，再前往 设置 → 隐私与安全性 → 开发者模式 开启并重启。";
    actions = [
      {
        label: "一键显示开发者模式",
        cls: "cta-primary compact-cta",
        onClick: () => runHelperAction("/api/ios/reveal_dev_mode", "正在向 iPhone 发送显示「开发者模式」请求…"),
      },
      { label: "查看图文步骤", cls: "chip-btn", onClick: () => openSetupGuide("ios") },
    ];
  } else if (code === "needs_trust" || code === "device_locked") {
    key = code;
    title = code === "device_locked" ? "请先解锁 iPhone 屏幕" : "请解锁 iPhone 并点击「信任此电脑」";
    desc = "首次连接已自动向手机发送信任请求，请在 iPhone 屏幕点击「信任」并输入锁屏密码；若未弹窗或刚点过信任没反应，点下方按钮重试。";
    actions = [
      {
        label: "触发信任弹窗",
        cls: "cta-primary compact-cta",
        onClick: () => runHelperAction("/api/ios/pair", "正在等待 iPhone 信任并输入锁屏密码（最长 45 秒）…"),
      },
      { label: "查看步骤", cls: "chip-btn", onClick: () => openSetupGuide("ios") },
    ];
  } else if (code === "ddi_error") {
    key = "ddi_error:" + (state.detail || "");
    title = "首次挂载 iOS 开发者镜像失败（需联网）";
    desc = state.detail || "全新 iPhone 首次使用需自动下载开发者镜像并经 Apple 服务器签名，请确保电脑网络可访问 GitHub / Apple（必要时开启代理）后重试。";
    actions = [
      { label: "刷新检测", cls: "cta-primary compact-cta", onClick: () => runHelperAction("/api/device/refresh", "正在重新检测 iPhone 状态…") },
      { label: "查看步骤", cls: "chip-btn", onClick: () => openSetupGuide("ios") },
    ];
  } else if (code === "ios_error") {
    key = "ios_error:" + (state.detail || state.hint || "");
    title = "连接 iPhone 响应异常";
    desc = state.detail || state.hint || "请确认 iPhone 已解锁屏幕；若刚点击「信任」请等待 3 秒后点下方重试或重新插拔数据线。";
    actions = [
      {
        label: "重新触发信任",
        cls: "cta-primary compact-cta",
        onClick: () => runHelperAction("/api/ios/pair", "正在重新与 iPhone 配对信任…"),
      },
      { label: "刷新检测", cls: "chip-btn", onClick: () => runHelperAction("/api/device/refresh", "正在重新检测设备…") },
    ];
  } else if (code === "driver_missing" && !state.connected) {
    key = "driver_missing";
    title = "未检测到 Apple 驱动（安卓手机无需此驱动）";
    desc = "点下方按钮即可由软件自动从 Apple 官方联网下载并仅安装轻量 USB 驱动，装完直接可用。";
    actions = [
      { label: "一键联网安装 Apple 驱动", cls: "cta-primary compact-cta", onClick: () => startAppleDriverInstall() },
      { label: "3 步新手向导", cls: "chip-btn", onClick: () => openSetupGuide("ios") },
    ];
  } else if (code === "android_unauthorized") {
    key = "android_unauthorized";
    title = "请在安卓手机屏幕点击「允许 USB 调试」";
    desc = "解锁手机并在弹出窗口勾选「一律允许此计算机进行调试」后点允许。";
    actions = [
      { label: "刷新检测", cls: "chip-btn", onClick: () => runHelperAction("/api/device/refresh", "正在重新检测设备…") },
      { label: "安卓连接步骤", cls: "chip-btn", onClick: () => openSetupGuide("android") },
    ];
  } else if (code === "android_location_off") {
    key = "android_location_off";
    title = "安卓手机「位置信息（定位服务）」开关未开启";
    desc = "请下拉手机控制中心打开「位置信息 / GPS」总开关后重试。";
    actions = [
      { label: "刷新检测", cls: "cta-primary compact-cta", onClick: () => runHelperAction("/api/device/refresh", "正在重新检测设备…") },
    ];
  } else if (code === "ios_wifi_needs_rp_pair") {
    key = "ios_wifi_needs_rp_pair";
    title = `已在局域网发现 ${state.device_name || "iPhone"}，需完成一次无线密钥配对`;
    desc = "iOS 17+ 无线控制需要先在插线状态下执行一次免弹窗密钥交换：请短暂插上数据线并解锁手机，再点下方按钮，成功后即可永久拔线无线使用。";
    actions = [
      { label: "打开无线配对", cls: "cta-primary compact-cta", onClick: () => openWifiDialog() },
    ];
  } else if (code === "android_need_mock_app") {
    const dev = state.active_device || {};
    key = `android_need_mock_app:${dev.oem_family || ""}:${dev.helper_installed ? 1 : 0}:${state.detail || ""}`;
    title = dev.helper_installed ? "请在手机开发者选项选中「星图定位助手」" : "需要为安卓手机安装并授权「星图定位助手」";
    desc = state.detail || state.hint || "国产安卓（小米 HyperOS / vivo OriginOS 等）必须安装并在「开发者选项 → 选择模拟位置信息应用」选中「星图定位助手」才能真正修改定位。";
    actions = [
      {
        label: dev.helper_installed ? "手机打开开发者选项" : "一键配置安卓定位助手",
        cls: "cta-primary compact-cta",
        onClick: dev.helper_installed
          ? () => runHelperAction("/api/android/open_dev_options", "正在手机上打开开发者选项…")
          : () => runHelperAction("/api/android/setup", "正在为安卓手机安装并配置星图定位助手…"),
      },
      {
        label: dev.helper_installed ? "重新安装/授权助手" : "手机打开开发者选项",
        cls: "chip-btn",
        onClick: dev.helper_installed
          ? () => runHelperAction("/api/android/setup", "正在重新安装并配置星图定位助手…")
          : () => runHelperAction("/api/android/open_dev_options", "正在手机上打开开发者选项…"),
      },
    ];
  }

  if (!key) {
    setupActionKey = "";
    card.hidden = true;
    return;
  }
  card.hidden = false;
  if (key === setupActionKey) return;
  setupActionKey = key;
  $("setup-action-title").textContent = title;
  $("setup-action-desc").textContent = desc;
  const btnRow = $("setup-action-btns");
  btnRow.replaceChildren();
  actions.forEach((act) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = act.cls;
    b.textContent = act.label;
    b.onclick = act.onClick;
    btnRow.append(b);
  });
}

function renderDeviceSwitcher(state) {
  const box = $("device-switcher");
  if (!box) return;
  const devices = state.devices || [];
  if (devices.length < 2) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  box.replaceChildren();
  const activeSerial = state.active_device?.serial || "";
  devices.forEach((d) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "dev-chip" + (d.serial === activeSerial ? " active" : "");
    const tag = d.platform === "android" ? "Android" : "iOS";
    const conn = d.connection_type === "wifi" ? " Wi-Fi" : "";
    btn.textContent = `${tag}${conn} · ${d.name || tag}`;
    btn.onclick = async () => {
      try {
        await api("/api/device/select", { platform: d.platform, serial: d.serial });
        await pollState();
      } catch (e) {
        showFeedback(e.message, true);
      }
    };
    box.append(btn);
  });
}

function updateDeviceStatus(state) {
  lastDeviceState = state;
  if (state.app_version) appState.appVersion = state.app_version;
  if (state.update_info) renderUpdateInfo(state.update_info);

  const dot = $("status-dot");
  dot.className = "status-dot";

  const plat = state.active_platform || "none";
  const isWifi = state.active_device?.connection_type === "wifi";
  const badge = $("platform-badge");
  if (badge) {
    const pText = plat === "ios" ? "iOS" : (plat === "android" ? "Android" : "双端");
    badge.textContent = isWifi ? `${pText} Wi-Fi` : pText;
  }

  if (state.connected) {
    const platTag = plat === "android" ? "Android" : "iOS";
    const connTag = isWifi ? " [Wi-Fi]" : "";
    $("device-title").textContent = `已连接${connTag} · ${state.device_name || platTag}`;
  } else if (state.driver_missing) {
    $("device-title").textContent = "未检测到手机（缺少 Apple 驱动）";
  } else {
    $("device-title").textContent = "未检测到手机";
  }

  const isAndroidSim = (state.sim_platform || plat) === "android";
  const verb = transportVerb();
  if (state.phase === "connecting") {
    dot.classList.add("retrying");
    $("device-sub").textContent = state.detail || (isAndroidSim ? "正在建立 Android 模拟定位通道…" : "正在建立 iOS 开发者定位隧道…");
  } else if (state.phase === "retrying") {
    dot.classList.add("retrying");
    $("device-sub").textContent = state.detail || "连接中断，正在自动重连…";
  } else if (state.phase === "sending") {
    if (state.mode === "running") {
      dot.classList.add("running");
      $("device-sub").textContent = state.detail ? `模拟${verb}同步中 · ${state.detail}` : `模拟${verb}同步中 · 实时每秒更新`;
    } else {
      dot.classList.add("connected");
      $("device-sub").textContent = state.detail ? `模拟定位维持中 · ${state.detail}` : "模拟定位维持中 · 自动保活";
    }
  } else if ([
    "dev_mode_off", "needs_trust", "device_locked", "ddi_error", "ios_error",
    "ios_wifi_needs_rp_pair", "android_unauthorized", "android_need_mock_app",
    "android_location_off", "android_error",
  ].includes(state.status_code)) {
    dot.classList.add("retrying");
    $("device-sub").textContent = state.hint || "请按上方提示完成首次配置";
  } else if (state.driver_missing) {
    dot.classList.add("retrying");
    $("device-sub").textContent = state.hint || "连接 iPhone 需安装 Apple Devices 或 iTunes";
  } else if (state.connected) {
    dot.classList.add("connected");
    $("device-sub").textContent = state.hint || (isWifi ? "Wi-Fi 无线就绪 · 点击开始即可模拟" : "USB 就绪 · 点击开始即可模拟");
  } else {
    $("device-sub").textContent = state.hint || "支持 iPhone 与 Android · 支持 USB 或局域网无线连接";
  }

  renderSetupBanner(state);
  renderDeviceSwitcher(state);
  if ($("setup-guide-dialog")?.open) {
    renderGuideDiagnostics(state);
  } else if (state.driver_install) {
    renderDriverInstall(state.driver_install);
  }
}

function updateControls() {
  const running = appState.simMode === "running";
  const routeReady = appState.routePath.length >= 2 && appState.totalDistanceM >= 5;
  map.routeEditable = !running && !appState.busy;
  map.pinPulsing = appState.simMode === "static" && appState.simPhase === "sending";

  $("pin-start-btn").disabled = appState.busy || !appState.selected;
  $("pin-stop-btn").disabled = appState.busy;
  $("copy-coords-btn").disabled = !appState.selected;
  $("to-run-btn").disabled = !appState.selected || running;

  $("run-start-btn").hidden = running;
  $("run-start-btn").disabled = appState.busy || !routeReady;
  $("run-pause-btn").hidden = !running;
  $("run-pause-btn").disabled = appState.busy;
  $("run-stop-btn").disabled = appState.busy;

  const editable = !appState.busy && !running;
  $("undo-wp-btn").disabled = !editable || !appState.waypoints.length;
  $("close-loop-btn").disabled = !editable || appState.waypoints.length < 2;
  $("clear-route-btn").disabled = !editable || !appState.waypoints.length;
  $("import-gpx-btn").disabled = !editable;
  $("export-gpx-btn").disabled = !routeReady;
  $("snap-switch").disabled = !editable;
  document.querySelectorAll(".gen-btn").forEach((b) => { b.disabled = !editable; });
  document.querySelectorAll(".transport-btn").forEach((b) => { b.disabled = !editable; });
}

function showWifiFeedback(text, warn = false) {
  const el = $("wifi-feedback");
  if (!el) return;
  el.textContent = text;
  el.hidden = !text;
  el.classList.toggle("warn", Boolean(warn));
}

function openWifiDialog() {
  const dialog = $("wifi-dialog");
  if (!dialog) return;
  showWifiFeedback("");
  if (!dialog.open) dialog.showModal();
}

function renderUpdateInfo(info) {
  if (!info || typeof info !== "object") return;
  appState.updateInfo = info;
  const dot = $("update-dot");
  if (dot) dot.hidden = !info.has_update;

  const sub = $("update-version-sub");
  if (sub) {
    sub.textContent = info.latest_version
      ? `当前版本：v${info.current_version || appState.appVersion} · 最新发布：${info.latest_version}`
      : `当前版本：v${info.current_version || appState.appVersion}`;
  }
  const box = $("update-status-box");
  if (box) {
    box.textContent = info.message || "检查完成";
    box.classList.toggle("warn", !info.ok);
  }
  const notesBox = $("update-notes-box");
  if (notesBox) {
    const notes = (info.notes || "").trim();
    notesBox.textContent = notes;
    notesBox.hidden = !notes;
  }
  const dlBtn = $("update-download-btn");
  if (dlBtn) {
    const url = info.download_url || info.release_url || "";
    dlBtn.dataset.url = url;
    dlBtn.hidden = !url || (!info.has_update && info.ok);
    if (info.has_update) dlBtn.textContent = "前往下载最新版本";
  }
}

async function checkUpdatesNow() {
  const box = $("update-status-box");
  const btn = $("update-recheck-btn");
  if (box) {
    box.textContent = "正在连接 GitHub Releases 检查更新…";
    box.classList.remove("warn");
  }
  if (btn) btn.disabled = true;
  try {
    const info = await api("/api/update/check", {});
    renderUpdateInfo(info);
  } catch (e) {
    if (box) {
      box.textContent = `检查更新失败：${e.message}`;
      box.classList.add("warn");
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function openUpdateDialog() {
  const dialog = $("update-dialog");
  if (!dialog) return;
  if (!dialog.open) dialog.showModal();
  if (appState.updateInfo) renderUpdateInfo(appState.updateInfo);
  else checkUpdatesNow();
}

function openTermsDialog(mandatory = false) {
  const dialog = $("terms-dialog");
  if (!dialog) return;
  dialog.dataset.mandatory = mandatory ? "true" : "false";
  dialog.setAttribute("closedby", mandatory ? "none" : "any");
  $("terms-close-x").hidden = mandatory;
  $("terms-decline-btn").hidden = !mandatory;
  $("terms-declined-note").hidden = true;
  $("terms-accept-btn").textContent = mandatory ? "我已阅读并同意" : "我已知晓";
  $("terms-subtitle").textContent = mandatory
    ? "首次使用前请仔细阅读以下条款，同意后即可进入星图定位"
    : "以下为星图定位开源技术使用条款与免责声明";
  if (!dialog.open) dialog.showModal();
}

function openSponsorDialog(autoContext = null) {
  const dialog = $("sponsor-dialog");
  if (!dialog) return;
  if (autoContext && document.querySelector("dialog[open]")) return;
  const titleEl = $("sponsor-dialog-title");
  const subEl = $("sponsor-dialog-subtitle");
  const termsBtn = $("sponsor-terms-btn");
  const dontAskBtn = $("sponsor-dont-ask-btn");
  const closeBtn = $("sponsor-close-btn");
  if (autoContext) {
    const dist = formatDistance(Number(autoContext.covered_distance_m || 0));
    const verb = transportVerb(autoContext.transport_mode || appState.transportMode);
    if (titleEl) titleEl.textContent = `本次模拟${verb}已顺利完成 🎉`;
    if (subEl) subEl.textContent = `已完成 ${dist} 模拟${verb}！如果觉得星图定位好用，欢迎请我们喝杯奶茶 ☕`;
    if (termsBtn) termsBtn.hidden = true;
    if (dontAskBtn) dontAskBtn.hidden = false;
    if (closeBtn) closeBtn.textContent = "下次再说";
  } else {
    if (titleEl) titleEl.textContent = "请我们喝杯奶茶 ☕";
    if (subEl) subEl.textContent = "如果觉得星图定位做得还不错，欢迎微信赞赏支持一下";
    if (termsBtn) termsBtn.hidden = false;
    if (dontAskBtn) dontAskBtn.hidden = true;
    if (closeBtn) closeBtn.textContent = "关闭";
  }
  if (!dialog.open) dialog.showModal();
}

function wireModalDialog(dialog, { lightDismiss = true } = {}) {
  if (!dialog) return;
  dialog.addEventListener("close", () => {
    dialog.returnValue = "";
  });
  dialog.addEventListener("cancel", (event) => {
    if (dialog.dataset.mandatory === "true") {
      event.preventDefault();
      return;
    }
    if (!supportsTopLayerExit()) {
      event.preventDefault();
      closeTopLayer(dialog);
    }
  });
  // Fallback for engines without native <dialog closedby="any">
  if (lightDismiss && !("closedBy" in HTMLDialogElement.prototype)) {
    const isOutside = (e) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => { pressedOutside = isOutside(e); });
    dialog.addEventListener("pointerup", (e) => {
      if (dialog.dataset.mandatory === "true") return;
      if (pressedOutside && isOutside(e)) closeTopLayer(dialog);
    });
  }
}

async function pollState() {
  try {
    const s = await api("/api/state");
    appState.simMode = s.mode;
    appState.simPhase = s.phase;
    updateDeviceStatus(s);
    applyRunTelemetry(s.run_snapshot, s.completed_path, s.remaining_path);
    if (s.finish_notice) {
      showFeedback(s.finish_notice, false);
    }
    if (s.sponsor_prompt) {
      const promptData = s.sponsor_prompt;
      setTimeout(() => openSponsorDialog(promptData), 900);
    }
    updateControls();
    updateContextHint();
  } catch (e) {
    $("device-title").textContent = "后台服务未连接";
  }
}

async function init() {
  map = new CanvasMap($("map-canvas"), {
    onPick: async (lat, lon) => {
      selectPin({ lat, lon, name: "地图选点" }, false);
      if (appState.simMode === "static" && !appState.busy) {
        try {
          const res = await api("/api/pin/start", appState.selected);
          renderHistory(res.history);
        } catch (e) {
          showFeedback(e.message, true);
        }
      }
    },
    onWaypointAdd: (lat, lon) => {
      appState.waypoints.push([lat, lon]);
      map.waypoints = appState.waypoints;
      syncRouteToBackend(false);
    },
    onWaypointDrag: (idx, lat, lon, finished) => {
      if (idx < 0 || idx >= appState.waypoints.length) return;
      const wasClosed = appState.waypoints.length >= 3 &&
        haversineMeters(...appState.waypoints[0], ...appState.waypoints[appState.waypoints.length - 1]) < 8;
      appState.waypoints[idx] = [lat, lon];
      if (wasClosed && idx === 0) appState.waypoints[appState.waypoints.length - 1] = [lat, lon];
      if (!finished) {
        map.waypoints = appState.waypoints;
        map.routePath = appState.waypoints;
        return;
      }
      syncRouteToBackend(false);
    },
    onWaypointRemove: (idx) => {
      if (idx < 0 || idx >= appState.waypoints.length) return;
      appState.waypoints.splice(idx, 1);
      syncRouteToBackend(false);
    },
  });

  // Load initial state
  const state = await api("/api/state");
  const prefs = state.prefs || {};
  setColorScheme(prefs.color_scheme || "system");
  setMapStyle(prefs.map_style || "amap_dark");
  setSearchProvider(prefs.search_provider || "cn", false);

  appState.snapToRoad = Boolean(prefs.snap_to_road);
  appState.naturalVariation = prefs.natural_variation !== false;
  appState.lapLaneOffset = prefs.lap_lane_offset !== false;
  appState.occasionalPause = Boolean(prefs.occasional_pause);
  appState.autoRestoreOnTarget = prefs.auto_restore_on_target !== false;
  appState.followRunner = prefs.follow_runner !== false;
  appState.loopMode = prefs.loop_mode || "loop";
  appState.speedKmh = Number(prefs.speed_kmh || 11.0);

  $("snap-switch").checked = appState.snapToRoad;
  $("natural-switch").checked = appState.naturalVariation;
  $("lap-offset-switch").checked = appState.lapLaneOffset;
  $("occ-pause-switch").checked = appState.occasionalPause;
  $("auto-restore-switch").checked = appState.autoRestoreOnTarget;
  $("follow-switch").checked = appState.followRunner;

  document.querySelectorAll(".loop-btn").forEach((b) => {
    const active = b.dataset.loop === appState.loopMode;
    b.classList.toggle("active", active);
    b.setAttribute("aria-pressed", String(active));
  });

  applyTransportMode(prefs.transport_mode || "run", { resetSpeed: false, persist: false, resnap: false });
  syncTargetInputs(prefs.target_distance_m || 0, prefs.target_duration_s || 0, false);

  renderHistory(state.history || []);
  if (state.history && state.history.length) {
    const first = state.history[0];
    map.centerOn(first.lat, first.lon, 14, false, dockInset());
    selectPin(first, false);
  } else {
    map.centerOn(37.86999, 112.54371, 13, false, dockInset());
  }
  if (state.route_path && state.route_path.length) applyRouteData(state, false);
  updateDeviceStatus(state);
  updateControls();

  // Wire UI Events
  $("mode-pin-btn").onclick = () => setMode("pin");
  $("mode-run-btn").onclick = () => setMode("run");
  $("theme-toggle-btn").onclick = toggleColorScheme;

  const setCollapsed = (collapsed) => {
    appState.dockCollapsed = collapsed;
    $("studio-dock").hidden = collapsed;
    $("expand-dock-btn").hidden = !collapsed;
    $("map-note").classList.toggle("dock-collapsed", collapsed);
    $("live-hud").classList.toggle("dock-collapsed", collapsed);
  };
  $("collapse-dock-btn").onclick = () => setCollapsed(true);
  $("expand-dock-btn").onclick = () => setCollapsed(false);

  document.querySelectorAll("[data-map-style]").forEach((btn) => {
    btn.onclick = () => {
      const style = btn.dataset.mapStyle;
      setMapStyle(style);
      api("/api/prefs", { map_style: style }).catch(() => {});
    };
  });

  $("zoom-in-btn").onclick = () => map.changeZoom(1);
  $("zoom-out-btn").onclick = () => map.changeZoom(-1);
  $("recenter-btn").onclick = () => {
    if (appState.mode === "run") {
      if (map.runnerActive && map.runnerDisplay) {
        map.centerOn(map.runnerDisplay[0], map.runnerDisplay[1], Math.max(15, map.zoom), true, dockInset());
        return;
      }
      if (appState.routePath.length) { map.fitPoints(appState.routePath, dockInset()); return; }
    }
    if (appState.selected) map.centerOn(appState.selected.lat, appState.selected.lon, Math.max(14, map.zoom), true, dockInset());
  };

  // Search + Provider toggle
  $("search-provider-btn").onclick = () => {
    setSearchProvider(appState.searchProvider === "cn" ? "osm" : "cn", true);
  };

  $("search-form").onsubmit = async (e) => {
    e.preventDefault();
    const query = $("search-input").value.trim();
    if (!query) return;
    $("search-btn").disabled = true;
    const card = $("search-results");
    card.hidden = false;
    card.innerHTML = '<div class="muted-note">正在搜索地点…</div>';
    try {
      const { places } = await api("/api/search", { query, provider: appState.searchProvider });
      card.replaceChildren();
      if (!places || !places.length) {
        card.innerHTML = '<div class="muted-note">没有找到匹配的地点，可切换搜索源或直接输入「纬度,经度」</div>';
        return;
      }
      const head = document.createElement("div");
      head.className = "search-res-head";
      head.innerHTML = `<span class="metric-label">搜索结果（${appState.searchProvider === "cn" ? "国内" : "OSM"}）</span>`;
      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "icon-btn";
      closeBtn.innerHTML = '<svg class="icon" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>';
      closeBtn.onclick = () => { card.hidden = true; };
      head.append(closeBtn);
      card.append(head);

      places.forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "search-result-btn";
        btn.textContent = p.name;
        btn.title = `${p.name} (${p.lat.toFixed(5)}, ${p.lon.toFixed(5)})`;
        btn.onclick = () => {
          selectPin(p, true);
          $("search-input").value = p.name;
        };
        card.append(btn);
      });
    } catch (err) {
      card.innerHTML = '<div class="muted-note">搜索失败，请检查网络连接</div>';
    } finally {
      $("search-btn").disabled = false;
    }
  };

  $("copy-coords-btn").onclick = async () => {
    if (!appState.selected) return;
    const text = `${appState.selected.lat.toFixed(6)}, ${appState.selected.lon.toFixed(6)}`;
    try { await navigator.clipboard.writeText(text); } catch (e) {}
    $("copy-coords-lbl").textContent = "已复制";
    setTimeout(() => { $("copy-coords-lbl").textContent = "复制坐标"; }, 1400);
  };

  $("to-run-btn").onclick = () => {
    if (!appState.selected || appState.simMode === "running") return;
    appState.waypoints = [[appState.selected.lat, appState.selected.lon]];
    syncRouteToBackend(false);
    setMode("run");
    map.centerOn(appState.selected.lat, appState.selected.lon, Math.max(15, map.zoom), true, dockInset());
  };

  // Pin Start
  $("pin-start-btn").onclick = async () => {
    if (!appState.selected || appState.busy) return;
    appState.busy = true;
    updateControls();
    showFeedback("正在启动模拟定位…");
    try {
      const res = await api("/api/pin/start", appState.selected);
      renderHistory(res.history);
      showFeedback("");
      await pollState();
    } catch (e) {
      showFeedback(`无法启动模拟定位：${e.message}`, true);
    } finally {
      appState.busy = false;
      updateControls();
    }
  };

  // Transport Mode Selector
  document.querySelectorAll(".transport-btn").forEach((btn) => {
    btn.onclick = () => {
      if (appState.simMode === "running") return;
      const mode = btn.dataset.transport;
      if (mode === appState.transportMode) return;
      applyTransportMode(mode, { resetSpeed: true, persist: true, resnap: true });
    };
  });

  // Route Tools
  $("undo-wp-btn").onclick = () => { appState.waypoints.pop(); syncRouteToBackend(false); };
  $("close-loop-btn").onclick = () => {
    if (appState.waypoints.length < 2) return;
    const first = appState.waypoints[0];
    const last = appState.waypoints[appState.waypoints.length - 1];
    if (haversineMeters(...first, ...last) >= 8) {
      appState.waypoints.push([...first]);
      syncRouteToBackend(false);
    }
  };
  $("clear-route-btn").onclick = () => { appState.waypoints = []; syncRouteToBackend(false); };
  $("snap-switch").onchange = (e) => {
    appState.snapToRoad = e.target.checked;
    api("/api/prefs", { snap_to_road: appState.snapToRoad }).catch(() => {});
    if (appState.waypoints.length >= 2) syncRouteToBackend(false);
  };

  // GPX Import / Export (supports native pywebview dialog or HTML5 fallback)
  $("import-gpx-btn").onclick = async () => {
    if (window.pywebview?.api?.open_gpx_dialog) {
      try {
        const res = await window.pywebview.api.open_gpx_dialog();
        if (res) {
          applyRouteData(res, true);
          showFeedback(`已导入 GPX 路线（${formatDistance(res.total_distance_m)}）`);
        }
      } catch (e) {
        showFeedback(`GPX 导入失败：${e}`, true);
      }
      return;
    }
    $("gpx-file-input").click();
  };

  $("gpx-file-input").onchange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    try {
      const text = await file.text();
      const res = await api("/api/route/import_gpx", { gpx_text: text });
      applyRouteData(res, true);
      showFeedback(`已导入 GPX 路线（${formatDistance(res.total_distance_m)}）`);
    } catch (err) {
      showFeedback(`GPX 导入失败：${err.message}`, true);
    }
  };

  $("export-gpx-btn").onclick = async () => {
    try {
      const { filename, gpx_text } = await api("/api/route/export_gpx", {});
      if (window.pywebview?.api?.save_gpx_dialog) {
        const res = await window.pywebview.api.save_gpx_dialog(gpx_text);
        if (res?.saved) showFeedback("GPX 路线已导出");
        return;
      }
      const blob = new Blob([gpx_text], { type: "application/gpx+xml" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename || "xingtu-run.gpx";
      a.click();
      URL.revokeObjectURL(url);
      showFeedback("GPX 路线已导出");
    } catch (e) {
      showFeedback(`导出失败：${e.message}`, true);
    }
  };

  // Pace, Targets & Realism Controls
  $("speed-slider").oninput = (e) => updateSpeedUI(e.target.value, true);

  document.querySelectorAll(".loop-btn").forEach((btn) => {
    btn.onclick = () => {
      appState.loopMode = btn.dataset.loop;
      document.querySelectorAll(".loop-btn").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-pressed", String(active));
      });
      api("/api/run/options", { loop_mode: appState.loopMode }).catch(() => {});
    };
  });

  const handleGoalChange = () => {
    const km = Math.max(0, Number($("target-dist-input").value) || 0);
    const mins = Math.max(0, Number($("target-min-input").value) || 0);
    syncTargetInputs(km * 1000, mins * 60, true);
  };
  $("target-dist-input").onchange = handleGoalChange;
  $("target-min-input").onchange = handleGoalChange;
  document.querySelectorAll(".goal-preset").forEach((btn) => {
    btn.onclick = () => {
      const km = Number(btn.dataset.goalKm || 0);
      const mins = Number(btn.dataset.goalMin || 0);
      syncTargetInputs(km * 1000, mins * 60, true);
    };
  });

  $("auto-restore-switch").onchange = (e) => {
    appState.autoRestoreOnTarget = e.target.checked;
    api("/api/run/options", { auto_restore_on_target: appState.autoRestoreOnTarget }).catch(() => {});
  };
  $("natural-switch").onchange = (e) => {
    appState.naturalVariation = e.target.checked;
    api("/api/run/options", { natural_variation: appState.naturalVariation }).catch(() => {});
  };
  $("lap-offset-switch").onchange = (e) => {
    appState.lapLaneOffset = e.target.checked;
    api("/api/run/options", { lap_lane_offset: appState.lapLaneOffset }).catch(() => {});
  };
  $("occ-pause-switch").onchange = (e) => {
    appState.occasionalPause = e.target.checked;
    api("/api/run/options", { occasional_pause: appState.occasionalPause }).catch(() => {});
  };
  $("follow-switch").onchange = (e) => {
    appState.followRunner = e.target.checked;
    api("/api/prefs", { follow_runner: appState.followRunner }).catch(() => {});
  };

  // Run Start / Pause / Stop
  $("run-start-btn").onclick = async () => {
    if (appState.busy) return;
    appState.busy = true;
    updateControls();
    showFeedback(`正在启动模拟${transportVerb()}…`);
    try {
      await api("/api/run/start", {
        speed_kmh: appState.speedKmh,
        loop_mode: appState.loopMode,
        natural_variation: appState.naturalVariation,
        transport_mode: appState.transportMode,
        target_distance_m: appState.targetDistanceM,
        target_duration_s: appState.targetDurationS,
        auto_restore_on_target: appState.autoRestoreOnTarget,
        lap_lane_offset: appState.lapLaneOffset,
        occasional_pause: appState.occasionalPause,
      });
      showFeedback("");
      await pollState();
    } catch (e) {
      showFeedback(`无法启动模拟${transportVerb()}：${e.message}`, true);
    } finally {
      appState.busy = false;
      updateControls();
    }
  };

  const togglePause = async () => {
    const paused = $("run-pause-lbl").textContent.includes("继续");
    try {
      await api(paused ? "/api/run/resume" : "/api/run/pause", {});
      await pollState();
    } catch (e) {
      showFeedback(e.message, true);
    }
  };
  $("run-pause-btn").onclick = togglePause;
  $("hud-pause-btn").onclick = togglePause;

  const stopAll = async () => {
    if (appState.busy) return;
    appState.busy = true;
    updateControls();
    showFeedback("正在停止模拟并恢复真实定位…");
    try {
      const res = await api("/api/stop", {});
      const isAndroid = lastDeviceState?.sim_platform === "android" || lastDeviceState?.active_platform === "android";
      showFeedback(
        res.cleared
          ? (isAndroid ? "已恢复 Android 真实定位" : "已恢复 iPhone 真实定位")
          : (isAndroid ? "已停止模拟；如位置未刷新请开关一次手机定位" : "已停止模拟；若手机定位未恢复请重启 iPhone"),
        !res.cleared
      );
      await pollState();
    } catch (e) {
      showFeedback(e.message, true);
    } finally {
      appState.busy = false;
      updateControls();
    }
  };
  $("pin-stop-btn").onclick = stopAll;
  $("run-stop-btn").onclick = stopAll;
  $("hud-stop-btn").onclick = stopAll;

  // Setup Guide Modal wiring
  const guideDialog = $("setup-guide-dialog");
  const markOnboardingDone = () => {
    if (!appState.onboardingDone) {
      appState.onboardingDone = true;
      api("/api/prefs", { onboarding_done: true }).catch(() => {});
    }
  };
  const closeGuide = () => {
    markOnboardingDone();
    closeTopLayer(guideDialog);
  };
  $("guide-open-btn").onclick = () => openSetupGuide();
  $("footer-guide-btn").onclick = () => openSetupGuide();
  $("guide-close-x").onclick = closeGuide;
  $("guide-done-btn").onclick = closeGuide;
  document.querySelectorAll("[data-guide-tab]").forEach((btn) => {
    btn.onclick = () => {
      setGuideTab(btn.dataset.guideTab);
      showGuideFeedback("");
    };
  });
  $("guide-ios-install-driver-btn").onclick = () => startAppleDriverInstall();
  $("guide-ios-store-btn").onclick = async () => {
    try {
      await api("/api/driver/open_store", {});
      showGuideFeedback("已尝试打开 Microsoft Store（Apple Devices），安装完成后点击下方重新检测即可。");
    } catch (e) {
      showGuideFeedback(e.message, true);
    }
  };
  $("driver-cancel-btn").onclick = async () => {
    try {
      const res = await api("/api/driver/cancel", {});
      renderDriverInstall(res);
    } catch (e) {}
  };
  $("guide-ios-pair-btn").onclick = () =>
    runHelperAction("/api/ios/pair", "正在触发 iPhone 信任弹窗，请在手机屏幕点击信任…", true);
  $("guide-ios-reveal-btn").onclick = () =>
    runHelperAction("/api/ios/reveal_dev_mode", "正在通过 AMFI 在 iPhone 设置中显示「开发者模式」…", true);
  $("guide-android-setup-btn").onclick = () =>
    runHelperAction("/api/android/setup", "正在安装并配置星图安卓定位助手…", true);
  $("guide-android-dev-btn").onclick = () =>
    runHelperAction("/api/android/open_dev_options", "正在手机上打开开发者选项…", true);
  $("guide-refresh-btn").onclick = () =>
    runHelperAction("/api/device/refresh", "正在重新检测已连接的 iPhone / Android 设备…", true);
  if (guideDialog) {
    guideDialog.addEventListener("close", markOnboardingDone);
  }
  wireModalDialog(guideDialog);

  // Wireless Connection Modal wiring
  const wifiDialog = $("wifi-dialog");
  $("wifi-open-btn").onclick = () => openWifiDialog();
  $("wifi-close-x").onclick = () => closeTopLayer(wifiDialog);
  $("wifi-and-enable-btn").onclick = async () => {
    const usbAnd = (lastDeviceState?.devices || []).find((d) => d.platform === "android" && d.connection_type !== "wifi");
    showWifiFeedback("正在将 USB 安卓切换为局域网无线 ADB…");
    try {
      const res = await api("/api/android/enable_wifi", { serial: usbAnd?.serial || "" });
      if (res.address) $("wifi-and-addr").value = res.address;
      showWifiFeedback(res.message || (res.ok ? "已开启无线连接" : "开启失败"), !res.ok);
      await pollState();
    } catch (e) {
      showWifiFeedback(e.message, true);
    }
  };
  $("wifi-and-disconnect-btn").onclick = async () => {
    const addr = $("wifi-and-addr").value.trim();
    showWifiFeedback("正在断开安卓无线连接…");
    try {
      const res = await api("/api/android/disconnect_wifi", { address: addr });
      showWifiFeedback(res.message || "已断开无线连接", !res.ok);
      await pollState();
    } catch (e) {
      showWifiFeedback(e.message, true);
    }
  };
  $("wifi-and-connect-btn").onclick = async () => {
    const addr = $("wifi-and-addr").value.trim();
    const pairCode = $("wifi-and-pair").value.trim();
    if (!addr) {
      showWifiFeedback("请先输入手机的 IP:端口（如 192.168.1.88:5555）", true);
      return;
    }
    showWifiFeedback(pairCode ? `正在与 ${addr} 无线配对…` : `正在无线连接 ${addr}…`);
    try {
      const res = await api("/api/android/connect_wifi", { address: addr, pair_code: pairCode });
      if (res.ok && pairCode) $("wifi-and-pair").value = "";
      showWifiFeedback(res.message || (res.ok ? "无线连接成功" : "无线连接失败"), !res.ok);
      await pollState();
    } catch (e) {
      showWifiFeedback(e.message, true);
    }
  };
  $("wifi-ios-enable-btn").onclick = async () => {
    const iosDev = (lastDeviceState?.devices || []).find((d) => d.platform === "ios");
    showWifiFeedback("正在为 iPhone 开启局域网 Wi-Fi 连接…");
    try {
      const res = await api("/api/ios/enable_wifi", { serial: iosDev?.serial || "" });
      showWifiFeedback(res.message || (res.ok ? "已开启 iPhone Wi-Fi 无线连接" : "开启失败"), !res.ok);
      await pollState();
    } catch (e) {
      showWifiFeedback(e.message, true);
    }
  };
  $("wifi-refresh-btn").onclick = async () => {
    showWifiFeedback("正在刷新 USB 与局域网设备列表…");
    try {
      const info = await api("/api/device/refresh", {});
      updateDeviceStatus(info);
      const count = (info.devices || []).length;
      showWifiFeedback(count ? `当前共检测到 ${count} 台设备（${(info.devices || []).map((d) => `${d.name || d.platform}${d.connection_type === "wifi" ? "[Wi-Fi]" : "[USB]"}`).join("、")}）` : "当前未检测到可用设备", count === 0);
    } catch (e) {
      showWifiFeedback(e.message, true);
    }
  };
  wireModalDialog(wifiDialog);

  // Check Updates Modal wiring
  const updateDialog = $("update-dialog");
  $("update-open-btn").onclick = () => openUpdateDialog();
  $("update-close-x").onclick = () => closeTopLayer(updateDialog);
  $("update-recheck-btn").onclick = () => checkUpdatesNow();
  $("update-download-btn").onclick = async () => {
    const url = $("update-download-btn").dataset.url;
    if (!url) return;
    try {
      await api("/api/open_url", { url });
    } catch (e) {
      window.open(url, "_blank", "noopener");
    }
  };
  wireModalDialog(updateDialog);

  // Sponsor / Buy Me a Coffee Modal wiring
  const sponsorDialog = $("sponsor-dialog");
  $("sponsor-open-btn").onclick = () => openSponsorDialog(null);
  $("sponsor-close-x").onclick = () => closeTopLayer(sponsorDialog);
  $("sponsor-terms-btn").onclick = () => {
    closeTopLayer(sponsorDialog).then(() => openTermsDialog(false));
  };
  $("sponsor-dont-ask-btn").onclick = async () => {
    try {
      await api("/api/prefs", { sponsor_prompt_disabled: true });
    } catch (e) {}
    await closeTopLayer(sponsorDialog);
    showFeedback("已关闭自动赞赏提醒，随时可点击右上角 ☕ 支持我们");
  };
  wireModalDialog(sponsorDialog);

  // Terms of Use Modal wiring (mandatory on first launch)
  const termsDialog = $("terms-dialog");
  $("terms-close-x").onclick = () => {
    if (termsDialog.dataset.mandatory !== "true") closeTopLayer(termsDialog);
  };
  $("terms-accept-btn").onclick = async () => {
    const firstAccept = !appState.termsAccepted;
    if (firstAccept) {
      appState.termsAccepted = true;
      try {
        await api("/api/prefs", { terms_accepted_version: TERMS_VERSION });
      } catch (e) {}
    }
    termsDialog.dataset.mandatory = "false";
    await closeTopLayer(termsDialog);
    if (firstAccept && !appState.onboardingDone && !(lastDeviceState?.connected && lastDeviceState?.status_code === "ready")) {
      openSetupGuide();
    }
  };
  $("terms-decline-btn").onclick = async () => {
    $("terms-declined-note").hidden = false;
    try {
      await api("/api/quit", {});
    } catch (e) {}
    if (window.pywebview?.api?.quit_app) {
      try {
        await window.pywebview.api.quit_app();
      } catch (e) {}
    }
    try { window.close(); } catch (e) {}
  };
  wireModalDialog(termsDialog);

  appState.termsAccepted = prefs.terms_accepted_version === TERMS_VERSION;
  appState.onboardingDone = Boolean(prefs.onboarding_done);
  if (!appState.termsAccepted) {
    openTermsDialog(true);
  } else if (!appState.onboardingDone && !(state.connected && state.status_code === "ready")) {
    openSetupGuide();
  }

  setInterval(pollState, 900);
}

init();
