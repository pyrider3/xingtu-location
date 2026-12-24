"""Cross-platform Android USB mock-location engine via ADB (Helper APK + native Android 12+ cmd location)."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HELPER_PACKAGE = "com.xingtu.mockhelper"
HELPER_ACTIVITY = f"{HELPER_PACKAGE}/.MainActivity"
HELPER_SERVICE = f"{HELPER_PACKAGE}/.MockLocationService"
SHELL_DAEMON_CLASS = f"{HELPER_PACKAGE}.ShellMockDaemon"
SHELL_DAEMON_REMOTE_APK = "/data/local/tmp/xingtu-helper.apk"
HELPER_MIN_VERSION_CODE = 4
HELPER_PORT = 19876
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PROP_CACHE: dict[str, dict[str, Any]] = {}
_SHELL_MOCK_CACHE: dict[str, bool] = {}

_STRICT_OEM_MAP: dict[str, str] = {
    "xiaomi": "xiaomi",
    "redmi": "xiaomi",
    "poco": "xiaomi",
    "blackshark": "xiaomi",
    "vivo": "vivo",
    "iqoo": "vivo",
    "oppo": "oppo",
    "oneplus": "oppo",
    "realme": "oppo",
    "huawei": "huawei",
    "honor": "huawei",
    "meizu": "meizu",
    "nubia": "nubia",
    "zte": "nubia",
}


def detect_oem_family(brand: str = "", manufacturer: str = "") -> str:
    """Return canonical Chinese OEM family ('xiaomi', 'vivo', 'oppo', 'huawei', ...) or '' for stock/AOSP."""
    for raw in (brand, manufacturer):
        low = str(raw or "").strip().lower()
        if not low:
            continue
        if low in _STRICT_OEM_MAP:
            return _STRICT_OEM_MAP[low]
        for key, fam in _STRICT_OEM_MAP.items():
            if key in low:
                return fam
    return ""


def _has_cmd_error(text: str) -> bool:
    low = (text or "").lower()
    return any(
        tok in low
        for tok in (
            "exception",
            "securityexception",
            "illegalargument",
            "permission denied",
            "not allowed",
            "error:",
            "unknown command",
            "does not exist",
            "failed",
        )
    )


def _base_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs.append(exe_dir)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
    here = Path(__file__).resolve().parent
    dirs.append(here)
    dirs.append(here / "windows")
    return dirs


def _sub_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        env = os.environ.copy()
        env.setdefault("ADB_LIBUSB", "0")
        return {"creationflags": _CREATE_NO_WINDOW, "env": env}
    return {}


def resolve_adb() -> Path | None:
    """Locate bundled or system adb binary."""
    env_adb = os.environ.get("XINGTU_ADB")
    exe = "adb.exe" if sys.platform == "win32" else "adb"
    candidates: list[Path | None] = [Path(env_adb) if env_adb else None]
    for root in _base_dirs():
        candidates.extend([
            root / "platform-tools" / exe,
            root / "windows" / "platform-tools" / exe,
            root / "_internal" / "platform-tools" / exe,
            root / exe,
        ])
    for cand in candidates:
        if cand is not None and cand.is_file():
            return cand

    which = shutil.which("adb")
    if which:
        return Path(which)

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            sdk_adb = Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
            if sdk_adb.is_file():
                return sdk_adb
    else:
        sdk_adb = Path.home() / "Android" / "Sdk" / "platform-tools" / "adb"
        if sdk_adb.is_file():
            return sdk_adb
    return None


def resolve_helper_apk() -> Path | None:
    """Locate bundled xingtu-android-helper.apk if present."""
    env_apk = os.environ.get("XINGTU_ANDROID_APK")
    candidates: list[Path | None] = [Path(env_apk) if env_apk else None]
    for root in _base_dirs():
        candidates.extend([
            root / "assets" / "xingtu-android-helper.apk",
            root / "windows" / "assets" / "xingtu-android-helper.apk",
            root / "_internal" / "assets" / "xingtu-android-helper.apk",
            root / "android-helper" / "dist" / "xingtu-android-helper.apk",
            root / "xingtu-android-helper.apk",
        ])
    for cand in candidates:
        if cand is not None and cand.is_file():
            return cand
    return None


def _run_adb(
    args: list[str],
    serial: str | None = None,
    timeout: float = 5.0,
) -> subprocess.CompletedProcess[str]:
    adb = resolve_adb()
    if adb is None:
        raise RuntimeError("未找到 ADB 工具（请安装 android-tools 或使用含内置 ADB 的 Windows 安装包）")
    cmd = [str(adb)]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **_sub_kwargs(),
    )


def _get_device_props(serial: str) -> dict[str, Any]:
    cached = _PROP_CACHE.get(serial)
    if cached is not None:
        return cached
    info: dict[str, Any] = {
        "name": "Android 手机",
        "android_version": "",
        "sdk": 0,
        "brand": "",
        "manufacturer": "",
        "oem_family": "",
        "strict_oem": False,
    }
    try:
        res = _run_adb(
            [
                "shell",
                (
                    "getprop ro.product.marketname; echo '|';"
                    "getprop ro.product.model; echo '|';"
                    "getprop ro.product.brand; echo '|';"
                    "getprop ro.product.manufacturer; echo '|';"
                    "getprop ro.build.version.release; echo '|';"
                    "getprop ro.build.version.sdk"
                ),
            ],
            serial=serial,
            timeout=3.0,
        )
        parts = [p.strip() for p in res.stdout.split("|")]
        if len(parts) >= 6:
            market, model, brand, mfr, rel, sdk_s = parts[:6]
            name = market or model or brand or "Android 手机"
            if brand and not market and brand.lower() not in name.lower():
                name = f"{brand} {name}"
            info["name"] = name.strip()
            info["brand"] = brand.strip().lower()
            info["manufacturer"] = mfr.strip().lower()
            oem = detect_oem_family(info["brand"], info["manufacturer"])
            info["oem_family"] = oem
            info["strict_oem"] = bool(oem)
            info["android_version"] = rel.strip()
            try:
                info["sdk"] = int(sdk_s.strip())
            except ValueError:
                info["sdk"] = 0
            _PROP_CACHE[serial] = info
    except Exception:
        pass
    return info


def _parse_appops_allowed(raw_text: str) -> bool:
    low = (raw_text or "").lower()
    if "allow" not in low:
        return False
    # Reject explicit deny/ignore/errored lines (e.g., "MOCK_LOCATION: ignore" or "Uid mode: ignore")
    if any(bad in low for bad in ("deny", "ignore", "errored", "default")):
        # Allow only if an explicit package/uid mock_location line says allow and is not overridden by ignore/deny
        lines = [ln.strip() for ln in low.splitlines() if ln.strip()]
        has_allow = any(("allow" in ln) and ("ignore" not in ln) and ("deny" not in ln) and ("errored" not in ln) for ln in lines)
        has_block = any(("deny" in ln) or ("ignore" in ln) or ("errored" in ln) for ln in lines)
        return has_allow and not has_block
    return True


def _inspect_mock_caps(serial: str) -> tuple[bool, bool, bool]:
    """Return (helper_installed, helper_mock_allowed, shell_mock_allowed)."""
    try:
        res = _run_adb(
            [
                "shell",
                (
                    f"pm path {HELPER_PACKAGE} 2>/dev/null; echo '---';"
                    f"appops get {HELPER_PACKAGE} android:mock_location 2>/dev/null; echo '---';"
                    "appops get 2000 android:mock_location 2>/dev/null"
                ),
            ],
            serial=serial,
            timeout=3.5,
        )
        sections = res.stdout.split("---")
        installed = "package:" in (sections[0] if len(sections) > 0 else "")
        helper_ops = sections[1] if len(sections) > 1 else ""
        shell_ops = sections[2] if len(sections) > 2 else ""
        helper_allowed = installed and _parse_appops_allowed(helper_ops)
        shell_allowed = _parse_appops_allowed(shell_ops)
        return installed, helper_allowed, shell_allowed
    except Exception:
        return False, False, False


def _oem_setup_hint(oem_family: str, ver_tag: str, conn_tag: str, installed: bool) -> str:
    if installed:
        return f"{ver_tag}{conn_tag} · 已装助手，请在手机「开发者选项 → 选择模拟位置信息应用」选中「星图定位助手」"
    if oem_family == "xiaomi":
        return f"{ver_tag}{conn_tag} · 小米/红米需先在开发者选项开启「USB 安装」，再点「一键配置安卓定位助手」"
    if oem_family == "vivo":
        return f"{ver_tag}{conn_tag} · vivo/iQOO 请点「一键配置安卓定位助手」，安装后在开发者选项选中它"
    if oem_family == "oppo":
        return f"{ver_tag}{conn_tag} · OPPO/一加/真我请点「一键配置安卓定位助手」并在开发者选项选中它"
    if oem_family == "huawei":
        return f"{ver_tag}{conn_tag} · 华为/荣耀请点「一键配置安卓定位助手」并在开发者选项选中它"
    return f"{ver_tag}{conn_tag} · 需配置模拟位置应用：点击上方「一键配置安卓定位助手」"


_LOC_COORD_RE = re.compile(
    r"Location\[(?P<prov>[a-zA-Z0-9_]+)\s+(?P<lat>-?\d+(?:\.\d+)?)\s*,\s*(?P<lon>-?\d+(?:\.\d+)?)"
)


def parse_location_verification(
    raw_output: str,
    target_lat: float,
    target_lon: float,
    active_providers: list[str] | None = None,
) -> dict[str, Any]:
    """Parse batched location_mode + scan flags + dumpsys location output to verify real on-device effect."""
    parts = raw_output.split("===SEP===")
    loc_mode = parts[0].strip() if len(parts) > 0 else ""
    wifi_scan = parts[1].strip() if len(parts) > 1 else ""
    ble_scan = parts[2].strip() if len(parts) > 2 else ""
    dumpsys_txt = parts[3] if len(parts) > 3 else ""

    if loc_mode == "0":
        return {
            "ok": False,
            "error_code": "android_location_off",
            "message": "手机「位置信息（定位服务）」总开关未开启！请下拉手机控制中心打开定位开关后再试。",
        }

    scan_on = (wifi_scan == "1") or (ble_scan == "1")
    low_dump = dumpsys_txt.lower()
    dump_accessible = (
        len(dumpsys_txt.strip()) >= 120
        and ("permission denial" not in low_dump)
        and ("provider" in low_dump or "location" in low_dump)
    )

    matched_providers: list[str] = []
    seen_coords: list[tuple[str, float, float]] = []
    has_mock_marker = any(
        tok in low_dump
        for tok in (
            "[mock]",
            " mock]",
            " mock ",
            "mock=true",
            "ismock=true",
            "test provider",
            "testprovider",
            "mockprovider",
            "mocklocationprovider",
            HELPER_PACKAGE,
        )
    )

    if dump_accessible:
        for m in _LOC_COORD_RE.finditer(dumpsys_txt):
            prov = m.group("prov").lower()
            try:
                lat = float(m.group("lat"))
                lon = float(m.group("lon"))
            except ValueError:
                continue
            seen_coords.append((prov, lat, lon))
            if abs(lat - target_lat) <= 0.15 and abs(lon - target_lon) <= 0.15:
                if prov not in matched_providers:
                    matched_providers.append(prov)

        # If dumpsys is readable and contains real provider entries, yet NEITHER mock markers NOR target coords appear:
        if not matched_providers and not has_mock_marker:
            return {
                "ok": False,
                "error_code": "android_need_mock_app",
                "message": (
                    "检测到手机系统未应用模拟坐标（常见于小米 HyperOS / vivo OriginOS 拦截或未选模拟位置应用）："
                    "请确认已在「开发者选项 → 选择模拟位置信息应用」中选中「星图定位助手」，并允许助手后台无限制运行后重试。"
                ),
            }

    prov_list = matched_providers or list(active_providers or [])
    prov_tag = "/".join(prov_list) if prov_list else "gps"
    detail = f"已生效（{prov_tag}）"
    if scan_on:
        detail += " · 建议关闭手机「位置信息 → WLAN/蓝牙扫描」防止室内跳回真实位置"
    elif prov_list == ["gps"]:
        detail += " · 仅 GPS 通道生效，室内建议关闭「WLAN/蓝牙扫描」"

    return {
        "ok": True,
        "verified": bool(matched_providers or has_mock_marker or not dump_accessible),
        "matched_providers": matched_providers,
        "scan_on": scan_on,
        "detail": detail,
    }


def verify_android_mock_location(
    serial: str,
    target_lat: float,
    target_lon: float,
    active_providers: list[str] | None = None,
) -> dict[str, Any]:
    """Run a quick batched ADB check verifying location_mode, scan toggles, and dumpsys location."""
    try:
        res = _run_adb(
            [
                "shell",
                (
                    "settings get secure location_mode 2>/dev/null; echo '===SEP===';"
                    "settings get global wifi_scan_always_enabled 2>/dev/null; echo '===SEP===';"
                    "settings get global ble_scan_always_enabled 2>/dev/null; echo '===SEP===';"
                    "dumpsys location 2>/dev/null | head -n 450"
                ),
            ],
            serial=serial,
            timeout=4.5,
        )
        return parse_location_verification(
            res.stdout,
            target_lat,
            target_lon,
            active_providers=active_providers,
        )
    except Exception:
        prov_tag = "/".join(active_providers or ["gps"])
        return {"ok": True, "verified": False, "matched_providers": [], "scan_on": False, "detail": f"已写入（{prov_tag}）"}


def probe_android_devices() -> dict[str, Any]:
    """Probe attached Android USB devices via ADB with readiness & mock-location diagnostics."""
    adb = resolve_adb()
    apk = resolve_helper_apk()
    result: dict[str, Any] = {
        "adb_available": adb is not None,
        "adb_path": str(adb) if adb else "",
        "helper_apk_available": apk is not None,
        "devices": [],
    }
    if adb is None:
        return result

    try:
        proc = _run_adb(["devices", "-l"], timeout=4.0)
    except Exception:
        return result

    lines = proc.stdout.splitlines()
    for line in lines[1:]:
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        tokens = line.split()
        if len(tokens) < 2:
            continue
        serial, state = tokens[0], tokens[1]
        is_wifi = (":" in serial) or ("._adb-tls-" in serial)
        conn_type = "wifi" if is_wifi else "usb"
        if state == "unauthorized":
            result["devices"].append({
                "connected": True,
                "platform": "android",
                "connection_type": conn_type,
                "serial": serial,
                "state": "unauthorized",
                "name": "Android 设备（待授权）",
                "android_version": "",
                "sdk": 0,
                "helper_installed": False,
                "helper_mock_allowed": False,
                "supports_cmd_location": False,
                "mock_mode": "needs_setup",
                "status_code": "android_unauthorized",
                "hint": "请在手机屏幕弹窗勾选「一律允许」并点击「允许 USB 调试」",
            })
            continue

        if state != "device":
            result["devices"].append({
                "connected": True,
                "platform": "android",
                "connection_type": conn_type,
                "serial": serial,
                "state": state,
                "name": f"Android 设备（{state}）",
                "android_version": "",
                "sdk": 0,
                "helper_installed": False,
                "helper_mock_allowed": False,
                "supports_cmd_location": False,
                "mock_mode": "needs_setup",
                "status_code": "android_offline",
                "hint": "设备离线，请重新插拔数据线或重连无线调试",
            })
            continue

        props = _get_device_props(serial)
        sdk = int(props.get("sdk", 0) or 0)
        ver = str(props.get("android_version", "") or "")
        oem_family = str(props.get("oem_family", "") or "")
        strict_oem = bool(props.get("strict_oem", False))
        installed, helper_allowed, shell_allowed = _inspect_mock_caps(serial)
        supports_cmd = sdk >= 31 and ((not strict_oem) or (oem_family == "vivo"))
        if supports_cmd and oem_family == "vivo" and not shell_allowed:
            cached_ok = _SHELL_MOCK_CACHE.get(serial)
            if cached_ok is None:
                try:
                    r_ops = _run_adb(
                        ["shell", "appops", "set", "2000", "android:mock_location", "allow"],
                        serial=serial,
                        timeout=4.0,
                    )
                    ops_out = (r_ops.stderr + " " + r_ops.stdout).strip()
                    if r_ops.returncode == 0 and not _has_cmd_error(ops_out):
                        _, _, shell_allowed = _inspect_mock_caps(serial)
                        _SHELL_MOCK_CACHE[serial] = shell_allowed
                    else:
                        _SHELL_MOCK_CACHE[serial] = False
                except Exception:
                    _SHELL_MOCK_CACHE[serial] = False
            elif cached_ok:
                shell_allowed = True

        conn_tag = "Wi-Fi 无线" if is_wifi else "USB"
        ver_tag = f"Android {ver} · " if ver else ""

        if oem_family == "vivo" and supports_cmd and shell_allowed:
            mock_mode = "cmd_location"
            status_code = "ready"
            hint = f"{ver_tag}{conn_tag} · 原生直连已就绪（vivo 防冻结模式）"
        elif helper_allowed:
            mock_mode = "helper_apk"
            status_code = "ready"
            hint = f"{ver_tag}{conn_tag} · 定位助手已就绪"
        elif supports_cmd and shell_allowed:
            mock_mode = "cmd_location"
            status_code = "ready"
            hint = f"{ver_tag}{conn_tag} · 原生直连已就绪"
        else:
            mock_mode = "needs_setup"
            status_code = "android_need_mock_app"
            hint = _oem_setup_hint(oem_family, ver_tag, conn_tag, installed)

        result["devices"].append({
            "connected": True,
            "platform": "android",
            "connection_type": conn_type,
            "serial": serial,
            "state": "device",
            "name": props.get("name", "Android 手机"),
            "android_version": ver,
            "sdk": sdk,
            "oem_family": oem_family,
            "strict_oem": strict_oem,
            "helper_installed": installed,
            "helper_mock_allowed": helper_allowed,
            "supports_cmd_location": supports_cmd,
            "mock_mode": mock_mode,
            "status_code": status_code,
            "hint": hint,
        })

    return result


def get_android_wifi_ip(serial: str) -> str:
    """Return the LAN IPv4 address of an Android device over wlan0."""
    import re as _re

    for cmd in (
        ["shell", "ip", "route"],
        ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
    ):
        try:
            res = _run_adb(cmd, serial=serial, timeout=4.0)
            text = res.stdout
            # Look for 'src 192.168.x.x' or 'inet 192.168.x.x/24'
            for pat in (r"\bsrc\s+(\d{1,3}(?:\.\d{1,3}){3})\b", r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})/"):
                for m in _re.finditer(pat, text):
                    ip = m.group(1)
                    if not ip.startswith(("127.", "169.254.", "0.")):
                        return ip
        except Exception:
            continue
    return ""


def enable_android_wifi(serial: str | None = None, port: int = 5555) -> dict[str, Any]:
    """Switch a USB-connected Android device to ADB over Wi-Fi (tcpip 5555) and connect wirelessly."""
    if resolve_adb() is None:
        return {"ok": False, "message": "未找到 ADB 工具，无法开启安卓无线连接"}
    probe = probe_android_devices()
    usb_target = None
    for dev in probe.get("devices", []):
        if dev.get("state") != "device":
            continue
        ser = str(dev.get("serial", ""))
        is_usb = (":" not in ser) and ("._adb-tls-" not in ser)
        if serial and ser == serial and is_usb:
            usb_target = ser
            break
        if not serial and is_usb:
            usb_target = ser
            break
    if not usb_target:
        return {
            "ok": False,
            "message": "请先用数据线连接安卓手机并允许 USB 调试，再点击「一键切为无线连接」；或直接输入手机无线调试 IP:端口。",
        }

    ip = get_android_wifi_ip(usb_target)
    if not ip:
        return {
            "ok": False,
            "message": "未检测到手机 Wi-Fi 地址：请先将安卓手机与电脑连接到同一个 Wi-Fi 局域网。",
        }

    try:
        r_tcp = _run_adb(["tcpip", str(port)], serial=usb_target, timeout=8.0)
        if r_tcp.returncode != 0:
            err = (r_tcp.stderr + " " + r_tcp.stdout).strip()
            return {"ok": False, "message": f"开启无线 ADB 端口失败：{err}"}
        time.sleep(1.3)
        addr = f"{ip}:{port}"
        r_conn = _run_adb(["connect", addr], timeout=8.0)
        out = (r_conn.stdout + " " + r_conn.stderr).strip()
        if "connected to" in out.lower():
            return {
                "ok": True,
                "address": addr,
                "ip": ip,
                "message": f"安卓局域网无线连接已就绪（{addr}）！现在可以直接拔掉数据线继续使用。",
            }
        return {"ok": False, "message": f"连接 {addr} 失败（请确认手机和电脑在同一局域网且未开启 AP 隔离）：{out}"}
    except Exception as exc:
        return {"ok": False, "message": f"开启无线连接出错：{exc}"}


def connect_android_wifi(address: str, pair_code: str = "") -> dict[str, Any]:
    """Connect (or pair on Android 11+ Wireless Debugging) to an Android device over LAN Wi-Fi."""
    if resolve_adb() is None:
        return {"ok": False, "message": "未找到 ADB 工具"}
    addr = address.strip()
    if not addr:
        return {"ok": False, "message": "请输入安卓手机的 IP:端口（如 192.168.1.88:5555）"}
    code = pair_code.strip()

    try:
        if code:
            if ":" not in addr:
                return {"ok": False, "message": "无线配对需要同时填写 IP 和配对端口（如 192.168.1.88:37123）"}
            r_pair = _run_adb(["pair", addr, code], timeout=12.0)
            out = (r_pair.stdout + " " + r_pair.stderr).strip()
            if r_pair.returncode == 0 and "successfully paired" in out.lower():
                return {
                    "ok": True,
                    "paired": True,
                    "message": "无线调试配对成功！请将手机「无线调试」页面显示的连接 IP:端口 填入上方（留空配对码）点连接即可。",
                }
            return {"ok": False, "message": f"无线配对失败：{out or '请检查配对端口和 6 位配对码'}"}

        if ":" not in addr:
            addr = f"{addr}:5555"
        r_conn = _run_adb(["connect", addr], timeout=10.0)
        out = (r_conn.stdout + " " + r_conn.stderr).strip()
        if "connected to" in out.lower():
            return {"ok": True, "address": addr, "message": f"已通过无线局域网连接到 {addr}！"}
        return {"ok": False, "message": f"连接 {addr} 失败：{out or '请确认手机已开启无线调试且在同一局域网'}"}
    except Exception as exc:
        return {"ok": False, "message": f"无线连接异常：{exc}"}


def disconnect_android_wifi(address: str = "") -> dict[str, Any]:
    """Disconnect one or all wireless ADB connections."""
    if resolve_adb() is None:
        return {"ok": False, "message": "未找到 ADB 工具"}
    try:
        args = ["disconnect", address.strip()] if address.strip() else ["disconnect"]
        res = _run_adb(args, timeout=6.0)
        out = (res.stdout + " " + res.stderr).strip()
        return {"ok": res.returncode == 0, "message": f"已断开安卓无线连接{('：' + out) if out else ''}"}
    except Exception as exc:
        return {"ok": False, "message": f"断开无线连接失败：{exc}"}


def open_android_dev_options(serial: str | None = None) -> dict[str, Any]:
    """Open Developer Options directly on the connected Android phone."""
    try:
        target = serial or _first_online_serial()
        if not target:
            return {"ok": False, "message": "未检测到已授权的安卓设备，请先开启 USB 调试并点击允许"}
        res = _run_adb(
            ["shell", "am", "start", "-a", "android.settings.APPLICATION_DEVELOPMENT_SETTINGS"],
            serial=target,
            timeout=6.0,
        )
        if res.returncode == 0 and "error" not in (res.stderr + res.stdout).lower():
            return {
                "ok": True,
                "message": "已在安卓手机打开「开发者选项」，请找到「选择模拟位置信息应用」并选择「星图定位助手」。",
            }
        return {"ok": False, "message": "无法自动跳转，请手动进入手机 设置 → 开发者选项 → 选择模拟位置信息应用。"}
    except Exception as exc:
        return {"ok": False, "message": f"打开开发者选项失败：{exc}"}


def _first_online_serial() -> str | None:
    probe = probe_android_devices()
    for dev in probe.get("devices", []):
        if dev.get("state") == "device":
            return str(dev["serial"])
    return None


def setup_android_device(serial: str | None = None) -> dict[str, Any]:
    """Install xingtu-android-helper.apk (if bundled) and configure mock_location permission."""
    adb = resolve_adb()
    if adb is None:
        return {
            "ok": False,
            "ready": False,
            "message": "未找到 ADB 工具：Linux 请安装 android-tools；Windows 请重新下载完整安装包。",
        }

    probe = probe_android_devices()
    target_dev = None
    for dev in probe.get("devices", []):
        if serial and dev.get("serial") == serial:
            target_dev = dev
            break
        if not serial and dev.get("state") == "device":
            target_dev = dev
            break
    if target_dev is None:
        for dev in probe.get("devices", []):
            if dev.get("state") == "unauthorized":
                return {
                    "ok": False,
                    "ready": False,
                    "message": "请在安卓手机弹窗勾选「一律允许」并点击「允许 USB 调试」，再点此按钮。",
                }
        return {
            "ok": False,
            "ready": False,
            "message": "未检测到安卓设备：请先在手机开启「开发者选项 → USB 调试」并连接数据线。",
        }

    dev_serial = str(target_dev["serial"])
    oem_family = str(target_dev.get("oem_family", "") or "")
    sdk = int(target_dev.get("sdk", 0) or 0)
    if oem_family == "vivo" and sdk >= 31:
        try:
            res = _run_adb(["shell", "appops", "set", "2000", "android:mock_location", "allow"], serial=dev_serial, timeout=5.0)
            _, _, shell_allowed = _inspect_mock_caps(dev_serial)
            if res.returncode == 0 and shell_allowed:
                _SHELL_MOCK_CACHE[dev_serial] = True
                return {
                    "ok": True,
                    "ready": True,
                    "needs_manual_select": False,
                    "message": "已开启 vivo 原生直连模拟位置权限（绕过 OriginOS 后台冻结），现在可以直接开始模拟！",
                }
        except Exception:
            pass
    apk = resolve_helper_apk()

    if apk is not None:
        already_installed, _, _ = _inspect_mock_caps(dev_serial)
        installed_ver = _installed_helper_version(dev_serial) if already_installed else 0
        need_install = (not already_installed) or (installed_ver < HELPER_MIN_VERSION_CODE)

        # Install or update helper APK WITHOUT '-g' (INSTALL_GRANT_ALL_REQUESTED_PERMISSIONS):
        # Xiaomi HyperOS / MIUI & some Chinese OEMs throw SecurityException on '-g' unless
        # "USB 调试（安全设置）" is enabled; runtime permissions are granted best-effort afterwards.
        if need_install:
            try:
                inst = _run_adb(["install", "-r", str(apk)], serial=dev_serial, timeout=35.0)
                combined = (inst.stdout + "\n" + inst.stderr).strip()
                if inst.returncode != 0 and (
                    "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in combined
                    or "INSTALL_FAILED_VERSION_DOWNGRADE" in combined
                ):
                    _run_adb(["uninstall", HELPER_PACKAGE], serial=dev_serial, timeout=15.0)
                    inst = _run_adb(["install", str(apk)], serial=dev_serial, timeout=35.0)
                    combined = (inst.stdout + "\n" + inst.stderr).strip()
                if inst.returncode != 0 and "Success" not in combined:
                    # OEM ROMs (Xiaomi HyperOS / vivo OriginOS / OPPO ColorOS) may block USB install
                    if any(
                        k in combined
                        for k in (
                            "USER_RESTRICTED",
                            "INSTALL_CANCELED_BY_USER",
                            "VERIFICATION_FAILURE",
                            "INSTALL_GRANT_RUNTIME_PERMISSIONS",
                        )
                    ):
                        if oem_family == "xiaomi":
                            msg = (
                                "小米 HyperOS 拦截了 USB 安装：请在手机 开发者选项 中开启「USB 安装」（需登录小米账号）"
                                "并关闭「监控 ADB 安装应用」，或在手机弹窗点「继续安装」，然后重试。"
                            )
                        elif oem_family == "vivo":
                            msg = (
                                "vivo OriginOS 拦截了 USB 安装：请在手机弹窗中点击「继续安装」（若需密码请验证 vivo 账号），"
                                "或把 xingtu-android-helper.apk 传到手机手动安装，然后重试。"
                            )
                        else:
                            msg = (
                                "手机拦截了 USB 安装：请在手机 开发者选项 中开启「USB 安装」"
                                "或点击手机屏幕上的「继续安装」，然后重试。"
                            )
                        return {"ok": False, "ready": False, "message": msg}
                    return {"ok": False, "ready": False, "message": f"安装星图定位助手失败：{combined or '请检查手机确认弹窗'}"}
            except Exception as exc:
                return {"ok": False, "ready": False, "message": f"安装定位助手超时或出错：{exc}"}

        # Grant runtime permissions and background exemption quietly (prevents OEM freezer from halting mock ticks)
        for perm in (
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
            "android.permission.ACCESS_BACKGROUND_LOCATION",
            "android.permission.POST_NOTIFICATIONS",
        ):
            try:
                _run_adb(["shell", "pm", "grant", HELPER_PACKAGE, perm], serial=dev_serial, timeout=4.0)
            except Exception:
                pass
        for bg_cmd in (
            ["shell", "dumpsys", "deviceidle", "whitelist", f"+{HELPER_PACKAGE}"],
            ["shell", "appops", "set", HELPER_PACKAGE, "RUN_IN_BACKGROUND", "allow"],
            ["shell", "appops", "set", HELPER_PACKAGE, "RUN_ANY_IN_BACKGROUND", "allow"],
        ):
            try:
                _run_adb(bg_cmd, serial=dev_serial, timeout=4.0)
            except Exception:
                pass

        # Attempt automatic mock_location appops grant (succeeds on AOSP or when Xiaomi USB Security Settings is enabled)
        try:
            _run_adb(["shell", "appops", "set", HELPER_PACKAGE, "android:mock_location", "allow"], serial=dev_serial, timeout=5.0)
        except Exception:
            pass

        _, helper_allowed, _ = _inspect_mock_caps(dev_serial)
        if helper_allowed:
            return {
                "ok": True,
                "ready": True,
                "needs_manual_select": False,
                "message": "星图安卓定位助手已安装并自动授权模拟位置，现在可以直接开始定位或模拟跑步！",
            }

        # OEM ROM blocked shell appops; open Developer Options directly on phone!
        open_android_dev_options(dev_serial)
        return {
            "ok": True,
            "ready": False,
            "needs_manual_select": True,
            "message": (
                "已安装「星图定位助手」并在手机打开开发者选项！\n"
                "请在手机中滑到「选择模拟位置信息应用」并选中「星图定位助手」（建议顺便关闭「位置信息 → WLAN/蓝牙扫描」），回到电脑端即可开始模拟。"
            ),
        }

    # No bundled helper APK available: try Android 12+ native shell appops
    sdk = int(target_dev.get("sdk", 0) or 0)
    if sdk >= 31:
        res = _run_adb(["shell", "appops", "set", "2000", "android:mock_location", "allow"], serial=dev_serial, timeout=5.0)
        _, _, shell_allowed = _inspect_mock_caps(dev_serial)
        if res.returncode == 0 and shell_allowed:
            return {
                "ok": True,
                "ready": True,
                "needs_manual_select": False,
                "message": "已开启 Android 原生 ADB 模拟位置权限，可直接开始模拟！",
            }
        return {
            "ok": False,
            "ready": False,
            "message": (
                "手机系统限制了免安装 ADB 模拟权限（小米/OPPO/vivo 常见）："
                "请开启「USB 调试（安全设置）」，或从 GitHub Releases 下载安装 xingtu-android-helper.apk。"
            ),
        }

    return {
        "ok": False,
        "ready": False,
        "message": "Android 11 及以下系统需要安装星图定位助手 APK（可从 GitHub Releases 下载 xingtu-android-helper.apk）。",
    }


for _s in (sys.stdout, sys.stderr, sys.stdin):
    if _s is not None and hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def emit(payload: dict[str, Any]) -> None:
    if sys.stdout is None:
        return
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _installed_helper_version(serial: str) -> int:
    try:
        res = _run_adb(["shell", f"dumpsys package {HELPER_PACKAGE} | grep -m1 versionCode="], serial=serial, timeout=3.5)
        for token in res.stdout.split():
            if token.startswith("versionCode="):
                return int(token.split("=", 1)[1].strip())
    except Exception:
        pass
    return 0


class AndroidSession:
    """Manages an active mock-location session on one Android device (Helper APK TCP or cmd location)."""

    def __init__(self, serial: str):
        self.serial = serial
        self.engine = ""  # "shell_daemon" | "helper_apk" | "cmd_location"
        self.local_port: int | None = None
        self.sock: socket.socket | None = None
        self._rfile = None
        self._shell_proc: subprocess.Popen[str] | None = None
        self._shell_lines: queue.Queue[str | None] | None = None
        self._cmd_providers: list[str] = []
        self._cmd_tick: int = 0
        self.active_providers: list[str] = []
        self.verified = False
        self.verify_detail = ""

    def connect(self) -> None:
        props = _get_device_props(self.serial)
        sdk = int(props.get("sdk", 0) or 0)
        oem_family = str(props.get("oem_family", "") or "")
        strict_oem = bool(props.get("strict_oem", False))

        # On Android 12+ (especially vivo/iQOO OriginOS 6 with persist.vivo.support.freeze_fgapp=true),
        # launching ShellMockDaemon via `app_process` under uid 2000 (com.android.shell) gives BOTH:
        # 1. Total immunity to OriginOS fast_freezer (shell process, never frozen).
        # 2. Full android.location.Location injection (satellites, altitude, speed, bearing, accuracies)
        #    at 300ms ticks so strict map/running SDKs (Amap/Tencent/Keep) accept the GPS fix.
        if sdk >= 31 and ((oem_family == "vivo") or (not strict_oem)):
            try:
                self._connect_shell_daemon()
                self.engine = "shell_daemon"
                _SHELL_MOCK_CACHE[self.serial] = True
                return
            except Exception:
                self.close()
                if oem_family == "vivo":
                    # Fall back to helper_apk or cmd_location below
                    pass

        installed, helper_allowed, shell_allowed = _inspect_mock_caps(self.serial)
        apk = resolve_helper_apk()

        # Auto-install or auto-upgrade helper APK if bundled and missing/outdated/unallowed
        need_upgrade = installed and _installed_helper_version(self.serial) < HELPER_MIN_VERSION_CODE
        setup_res: dict[str, Any] | None = None
        if (not helper_allowed or need_upgrade) and apk is not None:
            setup_res = setup_android_device(self.serial)
            if setup_res.get("ready"):
                installed, helper_allowed = True, True
            else:
                # Re-check in case APK was already authorized and only upgrade failed
                installed, helper_allowed, shell_allowed = _inspect_mock_caps(self.serial)

        if installed and helper_allowed:
            self._connect_helper()
            self.engine = "helper_apk"
            return

        # NEVER silently swallow Xiaomi / vivo / OPPO / Honor setup failures into flaky cmd_location!
        if setup_res is not None and (strict_oem or setup_res.get("needs_manual_select") or not shell_allowed):
            raise RuntimeError(
                str(setup_res.get("message") or "请在安卓手机「开发者选项 → 选择模拟位置信息应用」中选中「星图定位助手」")
            )

        if sdk >= 31 and not strict_oem:
            try:
                self._connect_cmd_location()
                self.engine = "cmd_location"
                return
            except Exception as cmd_exc:
                if installed:
                    raise RuntimeError(
                        "请在安卓手机「开发者选项 → 选择模拟位置信息应用」中选中「星图定位助手」"
                    ) from cmd_exc
                raise cmd_exc

        if installed:
            raise RuntimeError("请在安卓手机「开发者选项 → 选择模拟位置信息应用」中选中「星图定位助手」")
        raise RuntimeError("安卓设备需要配置模拟位置应用：请点击「一键配置安卓定位助手」")

    def _try_ping_helper(self, attempts: int = 8) -> tuple[bool, Exception | None]:
        assert self.local_port is not None
        last_err: Exception | None = None
        for _ in range(attempts):
            s: socket.socket | None = None
            rf = None
            try:
                s = socket.create_connection(("127.0.0.1", self.local_port), timeout=2.5)
                s.settimeout(3.0)
                rf = s.makefile("r", encoding="utf-8", errors="replace")
                s.sendall(b"PING\n")
                resp = rf.readline().strip()
                if resp.startswith("OK"):
                    self.sock = s
                    self._rfile = rf
                    return True, None
            except Exception as exc:
                last_err = exc
            if rf is not None:
                try:
                    rf.close()
                except Exception:
                    pass
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
            time.sleep(0.25)
        return False, last_err

    def _connect_helper(self) -> None:
        # Ensure OEM battery freezer does not pause 300ms mock ticks when switching apps
        try:
            _run_adb(["shell", "dumpsys", "deviceidle", "whitelist", f"+{HELPER_PACKAGE}"], serial=self.serial, timeout=3.5)
        except Exception:
            pass
        # Start foreground service on device
        start_args = [
            "shell", "am", "start-foreground-service",
            "-n", HELPER_SERVICE,
            "-a", f"{HELPER_PACKAGE}.START_BRIDGE",
        ]
        res = _run_adb(start_args, serial=self.serial, timeout=6.0)
        if res.returncode != 0 or _has_cmd_error(res.stdout + " " + res.stderr):
            _run_adb(
                ["shell", "am", "startservice", "-n", HELPER_SERVICE, "-a", f"{HELPER_PACKAGE}.START_BRIDGE"],
                serial=self.serial,
                timeout=6.0,
            )

        # Forward ephemeral local port -> device 127.0.0.1:19876
        fwd = _run_adb(["forward", "tcp:0", f"tcp:{HELPER_PORT}"], serial=self.serial, timeout=5.0)
        if fwd.returncode != 0 or not fwd.stdout.strip().isdigit():
            raise RuntimeError(f"ADB 端口转发失败：{fwd.stderr.strip() or fwd.stdout.strip()}")
        self.local_port = int(fwd.stdout.strip())

        ok, last_err = self._try_ping_helper(attempts=8)
        if ok:
            return

        # Xiaomi HyperOS / vivo OriginOS often block background service starts when Autostart is off.
        # Launching MainActivity briefly starts MockLocationService from foreground with full FGS eligibility!
        try:
            _run_adb(
                ["shell", "am", "start", "-n", HELPER_ACTIVITY],
                serial=self.serial,
                timeout=6.0,
            )
        except Exception:
            pass

        ok2, last_err2 = self._try_ping_helper(attempts=14)
        if ok2:
            return

        raise RuntimeError(
            f"无法连接手机端「星图定位助手」服务（{last_err2 or last_err}）：请在手机上手动点开一次「星图定位助手」App 并允许后台运行后重试"
        )

    def _read_shell_line(self, timeout: float = 4.0) -> str:
        q = self._shell_lines
        if q is None:
            raise RuntimeError("壳层定位守护进程未连接")
        try:
            line = q.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("壳层定位守护进程响应超时") from exc
        if line is None:
            raise RuntimeError("壳层定位守护进程已退出")
        return line.strip()

    def _connect_shell_daemon(self) -> None:
        adb = resolve_adb()
        apk = resolve_helper_apk()
        if adb is None or apk is None:
            raise RuntimeError("缺少 ADB 或助手 APK，无法启动壳层守护进程")

        # Stop any stale/frozen helper APK process and grant uid 2000 mock_location
        try:
            _run_adb(["shell", "am", "force-stop", HELPER_PACKAGE], serial=self.serial, timeout=3.5)
        except Exception:
            pass
        res_ops = _run_adb(
            ["shell", "appops", "set", "2000", "android:mock_location", "allow"],
            serial=self.serial,
            timeout=5.0,
        )
        ops_out = (res_ops.stderr + " " + res_ops.stdout).strip()
        if res_ops.returncode != 0 or _has_cmd_error(ops_out):
            raise RuntimeError(f"系统禁止 uid 2000 模拟位置权限：{ops_out or 'SecurityException'}")

        # Stage APK in /data/local/tmp (read-only 0444 for Android 14+ ART safety) if missing or changed
        local_size = apk.stat().st_size
        need_push = True
        try:
            st = _run_adb(
                ["shell", f"stat -c %s {SHELL_DAEMON_REMOTE_APK} 2>/dev/null"],
                serial=self.serial,
                timeout=3.5,
            )
            if st.returncode == 0 and st.stdout.strip().isdigit() and int(st.stdout.strip()) == local_size:
                need_push = False
        except Exception:
            pass
        if need_push:
            _run_adb(["shell", f"rm -f {SHELL_DAEMON_REMOTE_APK}"], serial=self.serial, timeout=3.5)
            push = _run_adb(["push", str(apk), SHELL_DAEMON_REMOTE_APK], serial=self.serial, timeout=15.0)
            if push.returncode != 0:
                raise RuntimeError(f"推送壳层定位引擎失败：{push.stderr.strip() or push.stdout.strip()}")
            _run_adb(["shell", f"chmod 444 {SHELL_DAEMON_REMOTE_APK}"], serial=self.serial, timeout=3.5)

        cmd = [
            str(adb),
            "-s",
            self.serial,
            "shell",
            f"CLASSPATH={SHELL_DAEMON_REMOTE_APK} app_process /system/bin {SHELL_DAEMON_CLASS}",
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **_sub_kwargs(),
        )
        q: queue.Queue[str | None] = queue.Queue()

        def _pump() -> None:
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    q.put(raw)
            except Exception:
                pass
            finally:
                q.put(None)

        threading.Thread(target=_pump, daemon=True, name="android-shell-daemon-io").start()
        self._shell_proc = proc
        self._shell_lines = q

        # Wait for READY line (skip any benign ART/linker warning lines before READY)
        deadline = time.monotonic() + 6.0
        ready = False
        last_line = ""
        while time.monotonic() < deadline:
            rem = max(0.2, deadline - time.monotonic())
            line = self._read_shell_line(timeout=rem)
            last_line = line
            if line.startswith("READY"):
                ready = True
                break
            if line.startswith("FATAL") or "ClassNotFoundException" in line or "Aborted" in line:
                raise RuntimeError(f"壳层定位守护进程启动失败：{line}")
        if not ready:
            raise RuntimeError(f"壳层定位守护进程未就绪：{last_line}")

        assert proc.stdin is not None
        proc.stdin.write("PING\n")
        proc.stdin.flush()
        pong = self._read_shell_line(timeout=3.5)
        if not pong.startswith("OK"):
            raise RuntimeError(f"壳层定位守护进程握手失败：{pong}")

    def _connect_cmd_location(self) -> None:
        # Stop any stale/frozen helper APK process so its mock providers don't conflict with uid 2000
        try:
            _run_adb(["shell", "am", "force-stop", HELPER_PACKAGE], serial=self.serial, timeout=3.5)
        except Exception:
            pass
        res_ops = _run_adb(["shell", "appops", "set", "2000", "android:mock_location", "allow"], serial=self.serial, timeout=5.0)
        ops_out = (res_ops.stderr + " " + res_ops.stdout).strip()
        if res_ops.returncode != 0 or _has_cmd_error(ops_out):
            raise RuntimeError(
                f"系统禁止 ADB 自动授权模拟位置（{ops_out or 'SecurityException'}）："
                "请点击「一键配置安卓定位助手」，或在开发者选项开启「USB调试（安全设置）」"
            )
        added: list[str] = []
        last_err = ""
        for provider in ("gps", "network", "fused"):
            _run_adb(["shell", "cmd", "location", "providers", "remove-test-provider", provider], serial=self.serial, timeout=4.0)
            r = _run_adb(
                [
                    "shell", "cmd", "location", "providers", "add-test-provider",
                    provider, "--supportsSpeed", "--supportsBearing", "--supportsAltitude",
                ],
                serial=self.serial,
                timeout=4.0,
            )
            combined = (r.stdout + " " + r.stderr).strip()
            if r.returncode != 0 or _has_cmd_error(combined):
                # Retry without optional flags for strict Android 12 builds
                r = _run_adb(
                    ["shell", "cmd", "location", "providers", "add-test-provider", provider],
                    serial=self.serial,
                    timeout=4.0,
                )
                combined = (r.stdout + " " + r.stderr).strip()
            if (r.returncode == 0 and not _has_cmd_error(combined)) or "already exists" in combined.lower():
                en = _run_adb(
                    ["shell", "cmd", "location", "providers", "set-test-provider-enabled", provider, "true"],
                    serial=self.serial,
                    timeout=4.0,
                )
                en_out = (en.stdout + " " + en.stderr).strip()
                if en.returncode == 0 and not _has_cmd_error(en_out):
                    added.append(provider)
                else:
                    last_err = en_out
            else:
                last_err = combined

        if not added:
            raise RuntimeError(
                f"系统拒绝注册模拟定位通道（{last_err or '需要定位助手'}）：请点击「一键配置安卓定位助手」"
            )
        self._cmd_providers = added
        self.active_providers = list(added)

    def set_location(self, lat: float, lon: float, speed_mps: float = 0.0, bearing_deg: float = 0.0) -> None:
        if self.engine == "shell_daemon":
            proc = self._shell_proc
            if proc is None or proc.stdin is None or proc.poll() is not None:
                raise RuntimeError("壳层定位守护进程连接已断开")
            cmd = f"SET {lat:.7f} {lon:.7f} {max(0.0, speed_mps):.2f} {bearing_deg % 360.0:.1f} 3.0\n"
            proc.stdin.write(cmd)
            proc.stdin.flush()
            resp = self._read_shell_line(timeout=4.0)
            if not resp.startswith("OK"):
                raise RuntimeError(f"壳层定位写入失败：{resp or '连接中断'}")
            parts = resp.split(None, 1)
            if len(parts) > 1 and parts[1]:
                self.active_providers = [p.strip() for p in parts[1].split(",") if p.strip()]
            return

        if self.engine == "helper_apk":
            if self.sock is None or self._rfile is None:
                raise RuntimeError("定位助手连接已断开")
            cmd = f"SET {lat:.7f} {lon:.7f} {max(0.0, speed_mps):.2f} {bearing_deg % 360.0:.1f} 3.2\n"
            self.sock.sendall(cmd.encode("utf-8"))
            resp = self._rfile.readline().strip()
            if not resp.startswith("OK"):
                if "MOCK_PERMISSION_DENIED" in resp:
                    raise RuntimeError("请在安卓手机「开发者选项 → 选择模拟位置信息应用」中选中「星图定位助手」")
                raise RuntimeError(f"安卓定位助手写入失败：{resp or '连接中断'}")
            parts = resp.split(None, 1)
            if len(parts) > 1 and parts[1]:
                self.active_providers = [p.strip() for p in parts[1].split(",") if p.strip()]
            return

        if self.engine == "cmd_location":
            providers = self._cmd_providers or ["gps"]
            self._cmd_tick = (self._cmd_tick + 1) & 0x7FFFFFFF
            jlat = ((self._cmd_tick % 3) - 1) * 0.0000008
            jlon = (((self._cmd_tick // 3) % 3) - 1) * 0.0000008
            acc = max(1.8, 3.2 + ((self._cmd_tick % 5) - 2) * 0.25)
            # Batch all providers into a single adb shell invocation for ~120ms latency & low USB load
            # Omit --time so Android stamps the phone's own clock (avoids PC-vs-phone clock skew)
            batch_cmd = "; ".join(
                f"cmd location providers set-test-provider-location {p} --location {lat + jlat:.7f},{lon + jlon:.7f} --accuracy {acc:.2f}"
                for p in providers
            )
            r = _run_adb(["shell", batch_cmd], serial=self.serial, timeout=4.5)
            combined = (r.stdout + " " + r.stderr).strip()
            if r.returncode == 0 and not _has_cmd_error(combined):
                return

            # Fallback per-provider (and re-register once if ROM evicted test providers)
            ok_any = False
            last_err = combined
            for provider in providers:
                rp = _run_adb(
                    [
                        "shell", "cmd", "location", "providers", "set-test-provider-location",
                        provider,
                        "--location", f"{lat + jlat:.7f},{lon + jlon:.7f}",
                        "--accuracy", f"{acc:.2f}",
                    ],
                    serial=self.serial,
                    timeout=4.0,
                )
                c2 = (rp.stdout + " " + rp.stderr).strip()
                if rp.returncode == 0 and not _has_cmd_error(c2):
                    ok_any = True
                else:
                    last_err = c2
            if not ok_any:
                raise RuntimeError(f"写入安卓模拟坐标失败：{last_err or '设备已断开'}")

    def verify_applied(self, lat: float, lon: float) -> dict[str, Any]:
        """Verify via dumpsys location + location_mode that Android genuinely accepted the mock coordinate."""
        res = verify_android_mock_location(
            self.serial,
            lat,
            lon,
            active_providers=self.active_providers,
        )
        if not res.get("ok"):
            raise RuntimeError(str(res.get("message") or "检测到安卓系统未应用模拟定位"))
        self.verified = True
        self.verify_detail = str(res.get("detail") or "")
        return res

    def clear(self) -> bool:
        ok = False
        if self.engine == "shell_daemon":
            try:
                proc = self._shell_proc
                if proc is not None and proc.stdin is not None and proc.poll() is None:
                    proc.stdin.write("CLEAR\nQUIT\n")
                    proc.stdin.flush()
                    resp = self._read_shell_line(timeout=2.5)
                    ok = resp.startswith("OK")
            except Exception:
                ok = False
            if clear_cmd_location_once(self.serial):
                ok = True
            self.close()
            return ok
        if self.engine == "helper_apk":
            try:
                if self.sock is not None and self._rfile is not None:
                    self.sock.sendall(b"CLEAR\n")
                    resp = self._rfile.readline().strip()
                    ok = resp.startswith("OK")
            except Exception:
                ok = False
            try:
                r = _run_adb(
                    ["shell", "am", "startservice", "-n", HELPER_SERVICE, "-a", f"{HELPER_PACKAGE}.CLEAR"],
                    serial=self.serial,
                    timeout=5.0,
                )
                if r.returncode == 0:
                    ok = True
            except Exception:
                pass
        elif self.engine == "cmd_location":
            ok = clear_cmd_location_once(self.serial)
        self.close()
        return ok

    def close(self) -> None:
        proc = self._shell_proc
        self._shell_proc = None
        self._shell_lines = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        try:
            if self._rfile is not None:
                self._rfile.close()
        except Exception:
            pass
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass
        self._rfile = None
        self.sock = None
        if self.local_port is not None:
            try:
                _run_adb(["forward", "--remove", f"tcp:{self.local_port}"], serial=self.serial, timeout=3.0)
            except Exception:
                pass
            self.local_port = None


def clear_cmd_location_once(serial: str | None = None) -> bool:
    target = serial or _first_online_serial()
    if not target:
        return False
    ok = False
    try:
        r = _run_adb(
            [
                "shell",
                (
                    "for p in gps network fused; do "
                    "cmd location providers set-test-provider-enabled $p false 2>/dev/null; "
                    "cmd location providers remove-test-provider $p 2>/dev/null; "
                    "done; "
                    "appops set 2000 android:mock_location default 2>/dev/null; "
                    f"am force-stop {HELPER_PACKAGE} 2>/dev/null; "
                    "echo CLEARED_OK"
                ),
            ],
            serial=target,
            timeout=5.0,
        )
        if r.returncode == 0 and "CLEARED_OK" in r.stdout:
            ok = True
    except Exception:
        pass
    return ok


class AndroidBridge:
    """Persistent stdin/stdout JSON-line worker matching ios_worker protocol."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.mode = "idle"  # "idle" | "active" | "clearing"
        self.quit_requested = False
        self.serial: str | None = None
        self.desired: tuple[float, float, float, float] | None = None  # lat, lon, speed_mps, bearing
        self.dirty = False

    def handle_command(self, cmd: dict[str, Any]) -> None:
        action = cmd.get("cmd")
        with self._lock:
            if cmd.get("serial"):
                self.serial = str(cmd["serial"])
            if action == "set":
                lat = float(cmd["lat"])
                lon = float(cmd["lon"])
                speed = float(cmd.get("speed", 0.0) or 0.0)
                bearing = float(cmd.get("bearing", 0.0) or 0.0)
                self.desired = (lat, lon, speed, bearing)
                self.dirty = True
                self.mode = "active"
            elif action == "clear":
                self.mode = "clearing"
            elif action == "quit":
                self.quit_requested = True
        self._wake.set()

    def _start_stdin_reader(self) -> None:
        def reader() -> None:
            try:
                for raw in sys.stdin:
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        cmd = json.loads(line)
                    except ValueError:
                        continue
                    self.handle_command(cmd)
            finally:
                self.handle_command({"cmd": "quit"})

        threading.Thread(target=reader, daemon=True, name="android-worker-stdin").start()

    def _wait(self, timeout: float | None = None) -> None:
        self._wake.wait(timeout=timeout)
        self._wake.clear()

    def run(self) -> None:
        self._start_stdin_reader()
        emit({"event": "ready"})
        session: AndroidSession | None = None

        try:
            while True:
                with self._lock:
                    if self.quit_requested:
                        break
                    mode = self.mode
                    serial = self.serial

                if mode == "idle":
                    if session is not None:
                        session.close()
                        session = None
                    self._wait()
                    continue

                if mode == "clearing":
                    ok = False
                    detail = ""
                    try:
                        if session is not None:
                            ok = session.clear()
                            session = None
                        else:
                            ok = clear_cmd_location_once(serial)
                    except Exception as exc:
                        detail = str(exc)
                    with self._lock:
                        if self.mode == "clearing":
                            self.mode = "idle"
                    emit({"event": "cleared", "ok": ok, "detail": detail})
                    continue

                # mode == "active"
                if session is None:
                    emit({"event": "phase", "phase": "connecting"})
                    target_serial = serial or _first_online_serial()
                    if not target_serial:
                        emit({
                            "event": "phase",
                            "phase": "retrying",
                            "detail": "未检测到已授权的安卓设备，请确认已开启 USB 调试并点击允许",
                            "error_code": "android_unauthorized",
                        })
                        self._wait(timeout=2.5)
                        continue
                    try:
                        sess = AndroidSession(target_serial)
                        sess.connect()
                        session = sess
                    except Exception as exc:
                        msg = str(exc)
                        if "位置信息" in msg or "总开关未开启" in msg:
                            code = "android_location_off"
                        elif "模拟位置" in msg or "助手" in msg or "USB 安装" in msg:
                            code = "android_need_mock_app"
                        else:
                            code = "android_error"
                        emit({"event": "phase", "phase": "retrying", "detail": msg, "error_code": code})
                        self._wait(timeout=2.8)
                        continue

                with self._lock:
                    target = self.desired
                    self.dirty = False
                if target is not None:
                    try:
                        session.set_location(*target)
                        if not session.verified:
                            emit({"event": "phase", "phase": "connecting", "detail": "正在校验安卓系统定位生效状态…"})
                            time.sleep(0.35)
                            session.verify_applied(target[0], target[1])
                        emit({
                            "event": "sent",
                            "lat": target[0],
                            "lon": target[1],
                            "detail": session.verify_detail,
                        })
                    except Exception as exc:
                        session.close()
                        session = None
                        msg = str(exc)
                        if "位置信息" in msg or "总开关未开启" in msg:
                            code = "android_location_off"
                        elif "模拟位置" in msg or "助手" in msg or "USB 安装" in msg:
                            code = "android_need_mock_app"
                        else:
                            code = "android_error"
                        emit({"event": "phase", "phase": "retrying", "detail": msg, "error_code": code})
                        self._wait(timeout=2.8)
                        continue

                with self._lock:
                    if self.dirty or self.mode != "active" or self.quit_requested:
                        continue
                # Refresh keepalive (0.8s for cmd_location; 3.5s for helper APK which ticks at 300ms internally)
                keepalive = 0.8 if (session is not None and session.engine == "cmd_location") else 3.5
                self._wait(timeout=keepalive)
        finally:
            if session is not None:
                session.close()


def _extract_serial(args: list[str]) -> str | None:
    for arg in args:
        if arg.startswith("--serial="):
            return arg.split("=", 1)[1].strip() or None
    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    serial = _extract_serial(args)
    if "--probe-once" in args:
        emit(probe_android_devices())
        return 0
    if "--setup-android" in args:
        res = setup_android_device(serial)
        emit(res)
        return 0 if res.get("ok") else 1
    if "--open-dev-options" in args:
        res = open_android_dev_options(serial)
        emit(res)
        return 0 if res.get("ok") else 1
    if "--clear-once" in args:
        ok = clear_cmd_location_once(serial)
        emit({"event": "cleared", "ok": ok})
        return 0 if ok else 1
    try:
        AndroidBridge().run()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
