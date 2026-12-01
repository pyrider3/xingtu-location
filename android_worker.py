"""Cross-platform Android USB mock-location engine via ADB (Helper APK + native Android 12+ cmd location)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HELPER_PACKAGE = "com.xingtu.mockhelper"
HELPER_SERVICE = f"{HELPER_PACKAGE}/.MockLocationService"
HELPER_MIN_VERSION_CODE = 2
HELPER_PORT = 19876
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PROP_CACHE: dict[str, dict[str, Any]] = {}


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
    return {"creationflags": _CREATE_NO_WINDOW} if sys.platform == "win32" else {}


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
    info: dict[str, Any] = {"name": "Android 手机", "android_version": "", "sdk": 0}
    try:
        res = _run_adb(
            [
                "shell",
                (
                    "getprop ro.product.marketname; echo '|';"
                    "getprop ro.product.model; echo '|';"
                    "getprop ro.product.brand; echo '|';"
                    "getprop ro.build.version.release; echo '|';"
                    "getprop ro.build.version.sdk"
                ),
            ],
            serial=serial,
            timeout=3.0,
        )
        parts = [p.strip() for p in res.stdout.split("|")]
        if len(parts) >= 5:
            market, model, brand, rel, sdk_s = parts[:5]
            name = market or model or brand or "Android 手机"
            if brand and not market and brand.lower() not in name.lower():
                name = f"{brand} {name}"
            info["name"] = name.strip()
            info["android_version"] = rel.strip()
            try:
                info["sdk"] = int(sdk_s.strip())
            except ValueError:
                info["sdk"] = 0
            _PROP_CACHE[serial] = info
    except Exception:
        pass
    return info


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
        helper_ops = (sections[1] if len(sections) > 1 else "").lower()
        shell_ops = (sections[2] if len(sections) > 2 else "").lower()
        helper_allowed = installed and ("allow" in helper_ops) and ("deny" not in helper_ops)
        shell_allowed = ("allow" in shell_ops) and ("deny" not in shell_ops)
        return installed, helper_allowed, shell_allowed
    except Exception:
        return False, False, False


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
        installed, helper_allowed, _ = _inspect_mock_caps(serial)
        supports_cmd = sdk >= 31
        conn_tag = "Wi-Fi 无线" if is_wifi else "USB"

        if helper_allowed:
            mock_mode = "helper_apk"
            status_code = "ready"
            ver_tag = f"Android {ver} · " if ver else ""
            hint = f"{ver_tag}{conn_tag} · 定位助手已就绪"
        elif supports_cmd:
            mock_mode = "cmd_location"
            status_code = "ready"
            ver_tag = f"Android {ver} · " if ver else ""
            hint = f"{ver_tag}{conn_tag} 就绪（免安装直连 / 可装助手）"
        else:
            mock_mode = "needs_setup"
            status_code = "android_need_mock_app"
            hint = "需要配置模拟位置应用：点击下方「一键配置安卓定位助手」"

        result["devices"].append({
            "connected": True,
            "platform": "android",
            "connection_type": conn_type,
            "serial": serial,
            "state": "device",
            "name": props.get("name", "Android 手机"),
            "android_version": ver,
            "sdk": sdk,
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
    apk = resolve_helper_apk()

    if apk is not None:
        # Install or update helper APK
        try:
            inst = _run_adb(["install", "-r", "-g", str(apk)], serial=dev_serial, timeout=30.0)
            combined = (inst.stdout + "\n" + inst.stderr).strip()
            if inst.returncode != 0 and "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in combined:
                _run_adb(["uninstall", HELPER_PACKAGE], serial=dev_serial, timeout=15.0)
                inst = _run_adb(["install", "-g", str(apk)], serial=dev_serial, timeout=30.0)
                combined = (inst.stdout + "\n" + inst.stderr).strip()
            if inst.returncode != 0 and "Success" not in combined:
                # Some OEMs (MIUI/HyperOS) require enabling "USB安装" on phone
                if "USER_RESTRICTED" in combined or "INSTALL_CANCELED_BY_USER" in combined:
                    return {
                        "ok": False,
                        "ready": False,
                        "message": (
                            "手机拦截了 USB 安装：请在手机 开发者选项 中开启「USB 安装」（小米/红米需登录账号）"
                            "或点击手机屏幕上的「继续安装」，然后重试。"
                        ),
                    }
                return {"ok": False, "ready": False, "message": f"安装星图定位助手失败：{combined or '请检查手机确认弹窗'}"}
        except Exception as exc:
            return {"ok": False, "ready": False, "message": f"安装定位助手超时或出错：{exc}"}

        # Grant runtime permissions and background exemption quietly (prevents OEM freezer from halting mock ticks)
        for perm in (
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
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

        # Attempt automatic mock_location appops grant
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
                "请在手机中滑到「选择模拟位置信息应用」并选中「星图定位助手」，回到电脑端即可开始模拟。"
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
        self.engine = ""  # "helper_apk" | "cmd_location"
        self.local_port: int | None = None
        self.sock: socket.socket | None = None
        self._rfile = None
        self._cmd_providers: list[str] = []

    def connect(self) -> None:
        props = _get_device_props(self.serial)
        sdk = int(props.get("sdk", 0) or 0)
        installed, helper_allowed, _ = _inspect_mock_caps(self.serial)

        # Auto-install or auto-upgrade helper APK if bundled and missing/outdated/unallowed
        need_upgrade = installed and _installed_helper_version(self.serial) < HELPER_MIN_VERSION_CODE
        if (not helper_allowed or need_upgrade) and resolve_helper_apk() is not None:
            setup_res = setup_android_device(self.serial)
            if setup_res.get("ready"):
                installed, helper_allowed = True, True

        if installed and helper_allowed:
            self._connect_helper()
            self.engine = "helper_apk"
            return

        if sdk >= 31:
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

    def _connect_helper(self) -> None:
        # Ensure OEM battery freezer does not pause 500ms mock ticks when switching apps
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
        if res.returncode != 0:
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

        # Wait up to 4s for service TCP server to respond to PING
        last_err: Exception | None = None
        for _ in range(16):
            try:
                s = socket.create_connection(("127.0.0.1", self.local_port), timeout=2.5)
                s.settimeout(3.0)
                rf = s.makefile("r", encoding="utf-8", errors="replace")
                s.sendall(b"PING\n")
                resp = rf.readline().strip()
                if resp.startswith("OK"):
                    self.sock = s
                    self._rfile = rf
                    return
                rf.close()
                s.close()
            except Exception as exc:
                last_err = exc
            time.sleep(0.25)
        raise RuntimeError(f"无法连接手机端「星图定位助手」服务（{last_err}）")

    def _connect_cmd_location(self) -> None:
        res_ops = _run_adb(["shell", "appops", "set", "2000", "android:mock_location", "allow"], serial=self.serial, timeout=5.0)
        if res_ops.returncode != 0:
            err = (res_ops.stderr + " " + res_ops.stdout).strip()
            raise RuntimeError(
                f"系统禁止 ADB 自动授权模拟位置（{err or 'SecurityException'}）："
                "请点击「一键配置安卓定位助手」，或在小米/OPPO 开发者选项开启「USB调试（安全设置）」"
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
            if r.returncode != 0:
                # Retry without optional flags for strict Android 12 builds
                r = _run_adb(
                    ["shell", "cmd", "location", "providers", "add-test-provider", provider],
                    serial=self.serial,
                    timeout=4.0,
                )
            combined = (r.stdout + " " + r.stderr).strip()
            if r.returncode == 0 or "already exists" in combined.lower():
                en = _run_adb(
                    ["shell", "cmd", "location", "providers", "set-test-provider-enabled", provider, "true"],
                    serial=self.serial,
                    timeout=4.0,
                )
                if en.returncode == 0:
                    added.append(provider)
                else:
                    last_err = (en.stdout + " " + en.stderr).strip()
            else:
                last_err = combined

        if not added:
            raise RuntimeError(
                f"系统拒绝注册模拟定位通道（{last_err or '需要定位助手'}）：请点击「一键配置安卓定位助手」"
            )
        self._cmd_providers = added

    def set_location(self, lat: float, lon: float, speed_mps: float = 0.0, bearing_deg: float = 0.0) -> None:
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
            return

        if self.engine == "cmd_location":
            now_ms = int(time.time() * 1000)
            ok_any = False
            last_err = ""
            for provider in self._cmd_providers or ["gps"]:
                r = _run_adb(
                    [
                        "shell", "cmd", "location", "providers", "set-test-provider-location",
                        provider,
                        "--location", f"{lat:.7f},{lon:.7f}",
                        "--accuracy", "3.2",
                        "--time", str(now_ms),
                    ],
                    serial=self.serial,
                    timeout=4.0,
                )
                if r.returncode == 0:
                    ok_any = True
                else:
                    last_err = (r.stdout + " " + r.stderr).strip()
            if not ok_any:
                raise RuntimeError(f"写入安卓模拟坐标失败：{last_err or '设备已断开'}")

    def clear(self) -> bool:
        ok = False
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
    for provider in ("gps", "network", "fused"):
        try:
            _run_adb(["shell", "cmd", "location", "providers", "set-test-provider-enabled", provider, "false"], serial=target, timeout=4.0)
            r = _run_adb(["shell", "cmd", "location", "providers", "remove-test-provider", provider], serial=target, timeout=4.0)
            if r.returncode == 0:
                ok = True
        except Exception:
            pass
    try:
        _run_adb(["shell", "appops", "set", "2000", "android:mock_location", "default"], serial=target, timeout=4.0)
    except Exception:
        pass
    try:
        r2 = _run_adb(
            ["shell", "am", "startservice", "-n", HELPER_SERVICE, "-a", f"{HELPER_PACKAGE}.CLEAR"],
            serial=target,
            timeout=4.0,
        )
        if r2.returncode == 0:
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
                        code = "android_need_mock_app" if ("模拟位置" in msg or "助手" in msg) else "android_error"
                        emit({"event": "phase", "phase": "retrying", "detail": msg, "error_code": code})
                        self._wait(timeout=2.5)
                        continue

                with self._lock:
                    target = self.desired
                    self.dirty = False
                if target is not None:
                    try:
                        session.set_location(*target)
                        emit({"event": "sent", "lat": target[0], "lon": target[1]})
                    except Exception as exc:
                        session.close()
                        session = None
                        msg = str(exc)
                        code = "android_need_mock_app" if ("模拟位置" in msg or "助手" in msg) else "android_error"
                        emit({"event": "phase", "phase": "retrying", "detail": msg, "error_code": code})
                        self._wait(timeout=2.5)
                        continue

                with self._lock:
                    if self.dirty or self.mode != "active" or self.quit_requested:
                        continue
                # Refresh keepalive every 3.5s (helper APK also refreshes at 1Hz internally)
                self._wait(timeout=3.5)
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
