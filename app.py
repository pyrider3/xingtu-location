"""Unified cross-platform location & running simulation controller for iOS and Android."""

from __future__ import annotations

import asyncio
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from android_worker import (
    clear_cmd_location_once,
    connect_android_wifi,
    disconnect_android_wifi,
    enable_android_wifi,
    open_android_dev_options,
    probe_android_devices,
    setup_android_device,
)
from routing import RouteTrack, RunSnapshot, RunnerPhysics

APP_DIR = Path(__file__).resolve().parent
IOS_WORKER_SCRIPT = APP_DIR / "ios_worker.py"
ANDROID_WORKER_SCRIPT = APP_DIR / "android_worker.py"
# Keep legacy name exported
WORKER_SCRIPT = IOS_WORKER_SCRIPT
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _subprocess_kwargs() -> dict[str, Any]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    kw: dict[str, Any] = {"env": env}
    if sys.platform == "win32":
        kw["creationflags"] = _CREATE_NO_WINDOW
    return kw


def _resolve_tool() -> Path | None:
    env_tool = os.environ.get("PYMOBILEDEVICE3")
    exe_suffix = ".exe" if sys.platform == "win32" else ""
    candidates = [
        Path(env_tool) if env_tool else None,
        APP_DIR / f".venv/Scripts/pymobiledevice3{exe_suffix}",
        APP_DIR / ".venv/bin/pymobiledevice3",
        APP_DIR.parent / f".venv/Scripts/pymobiledevice3{exe_suffix}",
        APP_DIR.parent / ".venv/bin/pymobiledevice3",
        APP_DIR.parent.parent / "work/ios-location-env/bin/pymobiledevice3",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    which_tool = shutil.which("pymobiledevice3")
    return Path(which_tool) if which_tool else None


def _resolve_env_python() -> Path | None:
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    env_py = os.environ.get("XINGTU_ENV_PYTHON")
    candidates = [
        Path(env_py) if env_py else None,
        APP_DIR / ".venv/Scripts/python.exe",
        APP_DIR / ".venv/bin/python3",
        APP_DIR.parent / ".venv/Scripts/python.exe",
        APP_DIR.parent / ".venv/bin/python3",
        APP_DIR.parent.parent / "work/ios-location-env/bin/python3",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    tool = _resolve_tool()
    if tool is not None:
        for name in ("python.exe", "python3", "python"):
            sibling_py = tool.parent / name
            if sibling_py.is_file():
                return sibling_py
    try:
        import pymobiledevice3  # noqa: F401
        if sys.executable:
            return Path(sys.executable)
    except ImportError:
        pass
    return None


ENV_PYTHON = _resolve_env_python()
TOOL = _resolve_tool()

_IOS_ACTION_LOCK = threading.Lock()
_IOS_ACTION_ACTIVE = 0
_LAST_IOS_PROBE: dict[str, Any] | None = None
_AUTO_PAIR_LOCK = threading.Lock()
_AUTO_PAIR_TRIED: set[str] = set()
_AUTO_PAIR_RUNNING: set[str] = set()


def _trigger_auto_pair_once(serial: str) -> None:
    """Kick off a one-shot background Lockdown Pair handshake when a brand-new unpaired USB iPhone plugs in."""
    if not serial:
        return
    with _AUTO_PAIR_LOCK:
        if serial in _AUTO_PAIR_TRIED or serial in _AUTO_PAIR_RUNNING:
            return
        _AUTO_PAIR_TRIED.add(serial)
        _AUTO_PAIR_RUNNING.add(serial)

    def _worker() -> None:
        try:
            pair_ios_device(serial)
        except Exception:
            pass
        finally:
            with _AUTO_PAIR_LOCK:
                _AUTO_PAIR_RUNNING.discard(serial)

    threading.Thread(target=_worker, daemon=True, name=f"ios-auto-pair-{serial[:8]}").start()


def _run_ios_helper(flag: str, serial: str | None = None, timeout: float = 30.0) -> dict[str, Any]:
    """Execute one-shot iOS helper command in-process (when pymobiledevice3 present) or via env python."""
    global _IOS_ACTION_ACTIVE
    is_interactive = flag in ("--pair-ios", "--reveal-dev-mode", "--enable-wifi")
    if is_interactive:
        with _IOS_ACTION_LOCK:
            _IOS_ACTION_ACTIVE += 1
    try:
        try:
            import ios_worker as _iw

            if flag == "--probe-once":
                return asyncio.run(_iw.probe_usbmux_device(preferred_serial=serial))
            if flag == "--pair-ios":
                return asyncio.run(_iw.pair_ios_device(serial))
            if flag == "--reveal-dev-mode":
                return asyncio.run(_iw.reveal_ios_developer_mode(serial))
            if flag == "--enable-wifi":
                return asyncio.run(_iw.enable_ios_wifi(serial))
        except ImportError:
            pass
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

        cmd: list[str]
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--ios-worker", flag]
        else:
            env_python = _resolve_env_python()
            if env_python is None or not IOS_WORKER_SCRIPT.is_file():
                return {"ok": False, "message": "未找到 pymobiledevice3 运行环境，请确认已安装依赖"}
            cmd = [str(env_python), str(IOS_WORKER_SCRIPT), flag]
        if serial:
            cmd.append(f"--serial={serial}")

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **_subprocess_kwargs(),
            )
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            if lines:
                return json.loads(lines[-1])
            err = res.stderr.strip() or "iOS 助手无返回结果"
            return {"ok": False, "message": err}
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": "操作超时，请确认 iPhone 已解锁并连接数据线后重试"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
    finally:
        if is_interactive:
            with _IOS_ACTION_LOCK:
                _IOS_ACTION_ACTIVE = max(0, _IOS_ACTION_ACTIVE - 1)


def probe_ios_device(preferred_serial: str = "") -> dict[str, Any]:
    """Probe connected iPhone with full pairing and Developer Mode diagnostics."""
    global _LAST_IOS_PROBE
    empty: dict[str, Any] = {
        "connected": False,
        "platform": "ios",
        "serial": "",
        "name": "",
        "ios_version": "",
        "driver_missing": False,
        "paired": False,
        "needs_trust": False,
        "has_dev_mode": False,
        "dev_mode_enabled": None,
        "status_code": "disconnected",
        "hint": "请用数据线连接 iPhone 并解锁屏幕",
    }

    # Avoid hammering lockdownd concurrently while an interactive Trust / AMFI / Wi-Fi pairing handshake is active
    with _IOS_ACTION_LOCK:
        if _IOS_ACTION_ACTIVE > 0 and _LAST_IOS_PROBE is not None:
            cached = dict(_LAST_IOS_PROBE)
            if cached.get("status_code") == "needs_trust":
                cached["hint"] = "已向 iPhone 发送信任请求，请在手机屏幕点「信任」并输入锁屏密码…"
            return cached

    def _finalize(res: dict[str, Any]) -> dict[str, Any]:
        global _LAST_IOS_PROBE
        _LAST_IOS_PROBE = dict(res)
        ser = str(res.get("serial") or "")
        if not res.get("connected"):
            with _AUTO_PAIR_LOCK:
                _AUTO_PAIR_TRIED.clear()
        elif res.get("connection_type") == "usb" and res.get("status_code") == "needs_trust" and ser:
            _trigger_auto_pair_once(ser)
        elif res.get("paired") and ser:
            with _AUTO_PAIR_LOCK:
                _AUTO_PAIR_TRIED.discard(ser)
        return res

    # On Linux with idevice_id, check USB (-l) quickly; if no USB iPhone, fall through to ios_worker mDNS Wi-Fi probe!
    idevice_id = shutil.which("idevice_id")
    if idevice_id and not getattr(sys, "frozen", False):
        try:
            res_usb = subprocess.run(
                [idevice_id, "-l"],
                capture_output=True,
                text=True,
                timeout=3,
                **_subprocess_kwargs(),
            )
            udids = [line.strip() for line in res_usb.stdout.splitlines() if line.strip()]
            if udids:
                # A USB iPhone IS attached — get rich Developer Mode status via ios_worker if available
                rich = _run_ios_helper("--probe-once", serial=preferred_serial or None, timeout=9.0)
                if isinstance(rich, dict) and rich.get("connected"):
                    return _finalize(rich)
                udid = preferred_serial if preferred_serial in udids else udids[0]
                name = "iPhone"
                ios_ver = ""
                paired = False
                ideviceinfo = shutil.which("ideviceinfo")
                if ideviceinfo:
                    try:
                        info_args = [ideviceinfo, "-u", udid]
                        n = subprocess.run(
                            info_args + ["-k", "DeviceName"],
                            capture_output=True, text=True, timeout=3, **_subprocess_kwargs(),
                        )
                        if n.returncode == 0 and n.stdout.strip():
                            name = n.stdout.strip()
                            paired = True
                        v = subprocess.run(
                            info_args + ["-k", "ProductVersion"],
                            capture_output=True, text=True, timeout=3, **_subprocess_kwargs(),
                        )
                        if v.returncode == 0:
                            ios_ver = v.stdout.strip()
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                if not paired:
                    return _finalize({
                        **empty,
                        "connected": True,
                        "connection_type": "usb",
                        "serial": udid,
                        "name": name,
                        "paired": False,
                        "needs_trust": True,
                        "status_code": "needs_trust",
                        "hint": "请在 iPhone 屏幕点击「信任此电脑」并输入锁屏密码",
                    })
                return _finalize({
                    **empty,
                    "connected": True,
                    "connection_type": "usb",
                    "serial": udid,
                    "name": name,
                    "ios_version": ios_ver,
                    "paired": True,
                    "status_code": "ready",
                    "hint": f"{'iOS ' + ios_ver + ' · ' if ios_ver else ''}USB 就绪 · 点击开始即可模拟",
                })
        except (OSError, subprocess.TimeoutExpired):
            pass

    rich = _run_ios_helper("--probe-once", serial=preferred_serial or None, timeout=9.5)
    if isinstance(rich, dict) and "connected" in rich:
        return _finalize(rich)
    return _finalize(empty)


def probe_devices(preferred_platform: str = "auto", preferred_serial: str = "") -> dict[str, Any]:
    """Probe both iOS (USB + LAN Wi-Fi mDNS) and Android (ADB USB + Wi-Fi) devices in parallel."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_ios = pool.submit(probe_ios_device, preferred_serial)
        f_and = pool.submit(probe_android_devices)
        try:
            ios_info = f_ios.result(timeout=11.0)
        except Exception:
            ios_info = {"connected": False, "driver_missing": False}
        try:
            and_info = f_and.result(timeout=8.0)
        except Exception:
            and_info = {"adb_available": False, "helper_apk_available": False, "devices": []}

    devices: list[dict[str, Any]] = []
    if ios_info.get("connected"):
        devices.append(ios_info)
    for dev in and_info.get("devices", []):
        if isinstance(dev, dict) and dev.get("connected"):
            devices.append(dev)

    active: dict[str, Any] | None = None
    if preferred_serial:
        for d in devices:
            if d.get("serial") == preferred_serial:
                active = d
                break
    if active is None and preferred_platform in ("ios", "android"):
        for d in devices:
            if d.get("platform") == preferred_platform:
                active = d
                break
    if active is None and devices:
        for d in devices:
            if d.get("status_code") == "ready":
                active = d
                break
        if active is None:
            active = devices[0]

    ios_driver_missing = bool(ios_info.get("driver_missing"))
    adb_available = bool(and_info.get("adb_available"))
    helper_apk_available = bool(and_info.get("helper_apk_available"))

    if active is not None:
        status_code = str(active.get("status_code") or "ready")
        hint = str(active.get("hint") or "USB 就绪 · 点击开始即可模拟")
        device_name = str(active.get("name") or ("iPhone" if active.get("platform") == "ios" else "Android 手机"))
        active_platform = str(active.get("platform") or "ios")
    else:
        active_platform = "none"
        device_name = ""
        if ios_info.get("status_code") == "ios_wifi_needs_rp_pair":
            status_code = "ios_wifi_needs_rp_pair"
            device_name = str(ios_info.get("name") or "iPhone")
            hint = str(ios_info.get("hint") or "检测到局域网 iPhone，请短暂插线一次点「无线」→「一键开启 iPhone 无线连接」")
        elif ios_driver_missing:
            status_code = "driver_missing"
            hint = "连接 iPhone 需安装 Apple Devices / iTunes；安卓开启 USB 调试即可直连"
        else:
            status_code = "disconnected"
            hint = "支持 iPhone 与 Android：请用数据线连接或点右上角「无线」配对"

    return {
        "connected": active is not None,
        "active_platform": active_platform,
        "active_device": active,
        "devices": devices,
        "device_name": device_name,
        "driver_missing": ios_driver_missing and active is None,
        "ios_driver_missing": ios_driver_missing,
        "adb_available": adb_available,
        "helper_apk_available": helper_apk_available,
        "status_code": status_code,
        "hint": hint,
    }


def pair_ios_device(serial: str | None = None) -> dict[str, Any]:
    return _run_ios_helper("--pair-ios", serial=serial, timeout=52.0)


def reveal_ios_developer_mode(serial: str | None = None) -> dict[str, Any]:
    return _run_ios_helper("--reveal-dev-mode", serial=serial, timeout=42.0)


def enable_ios_wifi(serial: str | None = None) -> dict[str, Any]:
    return _run_ios_helper("--enable-wifi", serial=serial, timeout=42.0)


def probe_device_detail() -> tuple[bool, str, bool]:
    """Legacy tuple wrapper returning (connected, device_name, driver_missing)."""
    info = probe_devices()
    return bool(info["connected"]), str(info["device_name"]), bool(info["driver_missing"])


def probe_device() -> tuple[bool, str]:
    """Return (connected, device_name) for the active attached USB phone."""
    connected, name, _ = probe_device_detail()
    return connected, name


def device_connected() -> bool:
    connected, _ = probe_device()
    return connected


class LocationSimulation:
    """Controls static location pinning and live simulated running on iOS and Android."""

    def __init__(
        self,
        on_state_change: Callable[[], None] | None = None,
        on_run_tick: Callable[[RunSnapshot], None] | None = None,
        on_auto_finish: Callable[[RunSnapshot, bool], None] | None = None,
    ):
        self.phase = "idle"  # "idle" | "connecting" | "sending" | "retrying"
        self.mode = "idle"   # "idle" | "static" | "running"
        self.last_detail = ""
        self.last_error_code = ""
        self.last_finish_notice = ""
        self.active_platform = "ios"  # "ios" | "android"
        self.target_platform = "auto"  # "auto" | "ios" | "android"
        self.target_serial = ""
        self._active_serial = ""
        self._worker_platform = ""
        self._auto_restore_on_target = True

        self.on_state_change = on_state_change
        self.on_run_tick = on_run_tick
        self.on_auto_finish = on_auto_finish

        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._run_thread: threading.Thread | None = None
        self._run_cancel = threading.Event()
        self._clear_event = threading.Event()
        self._clear_ok = False
        self._first_sent_event = threading.Event()
        self.run_had_sent = False
        self._runner: RunnerPhysics | None = None
        self._closed = False

    @property
    def runner(self) -> RunnerPhysics | None:
        return self._runner

    @property
    def run_snapshot(self) -> RunSnapshot | None:
        runner = self._runner
        return runner.current if runner is not None else None

    def set_target(self, platform: str = "auto", serial: str = "") -> None:
        if platform in ("auto", "ios", "android"):
            self.target_platform = platform
        self.target_serial = str(serial or "")

    def _notify_state(self) -> None:
        cb = self.on_state_change
        if cb is not None:
            cb()

    def _resolve_active_target(self) -> tuple[str, str]:
        """Decide whether to route commands to iOS or Android."""
        if self.target_platform in ("ios", "android"):
            return self.target_platform, self.target_serial
        info = probe_devices(self.target_platform, self.target_serial)
        dev = info.get("active_device")
        if isinstance(dev, dict) and dev.get("platform") in ("ios", "android"):
            return str(dev["platform"]), str(dev.get("serial") or "")
        return "ios", ""

    def _worker_cmd(self, platform: str) -> list[str]:
        if platform == "android":
            if getattr(sys, "frozen", False):
                return [sys.executable, "--android-worker"]
            if not ANDROID_WORKER_SCRIPT.is_file():
                raise RuntimeError("找不到安卓定位引擎（android_worker.py）")
            return [sys.executable, str(ANDROID_WORKER_SCRIPT)]

        # iOS
        if getattr(sys, "frozen", False):
            return [sys.executable, "--ios-worker"]
        env_python = _resolve_env_python()
        if env_python is None or not env_python.is_file() or not IOS_WORKER_SCRIPT.is_file():
            raise RuntimeError("找不到 iPhone 定位运行环境（请安装 pymobiledevice3）")
        return [str(env_python), str(IOS_WORKER_SCRIPT)]

    def _stop_worker_proc(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._worker_platform = ""
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=2.0)
            except Exception:
                proc.terminate()
                try:
                    proc.wait(timeout=1.2)
                except Exception:
                    proc.kill()

    def _ensure_worker(self, platform: str) -> subprocess.Popen[str]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._worker_platform == platform:
                return self._proc
        if self._proc is not None:
            self._stop_worker_proc()

        cmd = self._worker_cmd(platform)
        with self._lock:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **_subprocess_kwargs(),
            )
            self._proc = proc
            self._worker_platform = platform
            self._reader_thread = threading.Thread(
                target=self._read_worker, args=(proc, platform), daemon=True, name=f"{platform}-worker-events"
            )
            self._reader_thread.start()
            return proc

    def _read_worker(self, proc: subprocess.Popen[str], platform: str) -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            event = msg.get("event")
            if event == "phase":
                phase = msg.get("phase", "idle")
                detail = msg.get("detail", "")
                err_code = msg.get("error_code", "")
                if self.mode != "idle" and self.active_platform == platform:
                    self.phase = phase
                    self.last_detail = detail
                    self.last_error_code = err_code
                    self._notify_state()
            elif event == "sent":
                if self.mode != "idle" and self.active_platform == platform:
                    self.phase = "sending"
                    self.last_detail = str(msg.get("detail") or "")
                    self.last_error_code = ""
                    if self.mode == "running":
                        self.run_had_sent = True
                    self._first_sent_event.set()
                    self._notify_state()
            elif event == "cleared":
                self._clear_ok = bool(msg.get("ok"))
                self.last_detail = msg.get("detail", "")
                self._clear_event.set()
        if not self._closed and self.mode != "idle" and self.active_platform == platform and self._proc is proc:
            self.phase = "retrying"
            self._notify_state()

    def _send_cmd(self, payload: dict[str, Any], platform: str | None = None) -> None:
        plat = platform or self.active_platform
        proc = self._ensure_worker(plat)
        if proc.stdin is None:
            raise RuntimeError("定位通道不可用")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError:
            with self._lock:
                self._proc = None
                self._worker_platform = ""
            proc = self._ensure_worker(plat)
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()

    def _stop_runner_thread(self) -> None:
        self._run_cancel.set()
        thread = self._run_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        self._run_thread = None
        self._runner = None

    def start(self, latitude: float, longitude: float) -> None:
        """Start or update static location simulation."""
        if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
            raise ValueError("坐标超出范围")
        self._stop_runner_thread()
        self._write_static_gpx(latitude, longitude)

        platform, serial = self._resolve_active_target()
        same_channel = (
            self.phase == "sending"
            and self.mode != "idle"
            and self.active_platform == platform
            and (not serial or serial == self._active_serial)
        )
        self.active_platform = platform
        self._active_serial = serial
        self.mode = "static"
        self.phase = "sending" if same_channel else "connecting"
        self.last_detail = ""
        self.last_error_code = ""
        self._notify_state()
        self._send_cmd(
            {"cmd": "set", "lat": float(latitude), "lon": float(longitude), "speed": 0.0, "bearing": 0.0, "serial": serial},
            platform=platform,
        )

    def _write_static_gpx(self, latitude: float, longitude: float) -> None:
        route = (
            Path(tempfile.gettempdir()) / "xingtu-route.gpx"
            if (getattr(sys, "frozen", False) or sys.platform == "win32")
            else APP_DIR / "route.gpx"
        )
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        try:
            with route.with_suffix(".tmp").open("w", encoding="utf-8") as file:
                file.write("<gpx><trk><trkseg>")
                for offset in range(0, 86401, 5):
                    stamp = (start + timedelta(seconds=offset)).isoformat()
                    file.write(f'<trkpt lat="{latitude}" lon="{longitude}"><time>{stamp}</time></trkpt>')
                file.write("</trkseg></trk></gpx>")
            route.with_suffix(".tmp").replace(route)
        except OSError:
            pass

    def start_run(
        self,
        track: RouteTrack,
        speed_kmh: float = 10.0,
        loop_mode: str = "loop",
        natural_variation: bool = True,
        transport_mode: str = "run",
        target_distance_m: float = 0.0,
        target_duration_s: float = 0.0,
        auto_restore_on_target: bool = True,
        lap_lane_offset: bool = True,
        occasional_pause: bool = False,
    ) -> RunSnapshot:
        """Start live simulated movement along track."""
        if not track.valid_for_run:
            raise ValueError("请先绘制或生成至少包含 2 个有效点的路线")
        self._stop_runner_thread()

        platform, serial = self._resolve_active_target()
        same_channel = (
            self.phase == "sending"
            and self.mode != "idle"
            and self.active_platform == platform
            and (not serial or serial == self._active_serial)
        )
        self.active_platform = platform
        self._active_serial = serial
        self._auto_restore_on_target = bool(auto_restore_on_target)
        self.last_finish_notice = ""

        runner = RunnerPhysics(
            track=track,
            speed_kmh=speed_kmh,
            loop_mode=loop_mode,
            natural_variation=natural_variation,
            transport_mode=transport_mode,
            target_distance_m=target_distance_m,
            target_duration_s=target_duration_s,
            lap_lane_offset=lap_lane_offset,
            occasional_pause=occasional_pause,
        )
        self._runner = runner
        self._run_cancel.clear()
        self.run_had_sent = False
        if not same_channel:
            self._first_sent_event.clear()
        else:
            self._first_sent_event.set()
        self.mode = "running"
        self.phase = "sending" if same_channel else "connecting"
        self.last_detail = ""
        self.last_error_code = ""
        self._notify_state()

        snap = runner.current
        self._send_cmd(
            {
                "cmd": "set",
                "lat": snap.lat,
                "lon": snap.lon,
                "speed": snap.speed_kmh / 3.6,
                "bearing": snap.bearing_deg,
                "serial": serial,
            },
            platform=platform,
        )
        if self.on_run_tick is not None:
            self.on_run_tick(snap)

        self._run_thread = threading.Thread(
            target=self._run_loop, args=(runner, platform, serial), daemon=True, name="runner-sim-loop"
        )
        self._run_thread.start()
        return snap

    def _run_loop(self, runner: RunnerPhysics, platform: str, serial: str) -> None:
        self._first_sent_event.wait(timeout=12.0)
        last_time = time.monotonic()
        while not self._run_cancel.wait(1.0):
            now = time.monotonic()
            dt = now - last_time
            last_time = now
            if self.phase == "retrying":
                continue
            snap = runner.step(dt)
            try:
                self._send_cmd(
                    {
                        "cmd": "set",
                        "lat": snap.lat,
                        "lon": snap.lon,
                        "speed": 0.0 if snap.state != "running" else (snap.speed_kmh / 3.6),
                        "bearing": snap.bearing_deg,
                        "serial": serial,
                    },
                    platform=platform,
                )
            except OSError:
                pass
            if self.on_run_tick is not None:
                self.on_run_tick(snap)

            if snap.state == "finished":
                has_goal = (snap.target_distance_m > 0) or (snap.target_duration_s > 0)
                if self._auto_restore_on_target and (has_goal or runner.loop_mode == "once"):
                    time.sleep(0.8)
                    cleared = self.restore()
                    reason = snap.finish_reason or "已完成模拟路线"
                    self.last_finish_notice = (
                        f"{reason}，已自动停止并恢复真实定位"
                        if cleared
                        else f"{reason}，已自动停止模拟"
                    )
                    if self.on_auto_finish is not None:
                        self.on_auto_finish(snap, cleared)
                    return

    def pause_run(self) -> RunSnapshot | None:
        if self._runner is None:
            return None
        snap = self._runner.pause()
        if self.on_run_tick is not None:
            self.on_run_tick(snap)
        self._notify_state()
        return snap

    def resume_run(self) -> RunSnapshot | None:
        if self._runner is None:
            return None
        snap = self._runner.resume()
        if self.on_run_tick is not None:
            self.on_run_tick(snap)
        self._notify_state()
        return snap

    def set_run_speed(self, speed_kmh: float) -> None:
        if self._runner is not None:
            self._runner.set_speed(speed_kmh)

    def set_run_loop_mode(self, loop_mode: str) -> None:
        if self._runner is not None:
            self._runner.set_loop_mode(loop_mode)

    def set_natural_variation(self, enabled: bool) -> None:
        if self._runner is not None:
            self._runner.set_natural_variation(enabled)

    def set_lap_lane_offset(self, enabled: bool) -> None:
        if self._runner is not None:
            self._runner.set_lap_lane_offset(enabled)

    def set_occasional_pause(self, enabled: bool) -> None:
        if self._runner is not None:
            self._runner.set_occasional_pause(enabled)

    def set_run_targets(self, target_distance_m: float | None = None, target_duration_s: float | None = None) -> None:
        if self._runner is not None:
            self._runner.set_targets(target_distance_m, target_duration_s)

    def set_auto_restore_on_target(self, enabled: bool) -> None:
        self._auto_restore_on_target = bool(enabled)

    def restore(self) -> bool:
        """Stop simulation and restore the device's real GPS location."""
        self._stop_runner_thread()
        platform = self._worker_platform or self.active_platform
        serial = self._active_serial
        self.mode = "idle"
        self.phase = "idle"
        self.last_detail = ""
        self.last_error_code = ""
        self._notify_state()

        self._clear_event.clear()
        self._clear_ok = False
        try:
            if self._proc is not None and self._proc.poll() is None:
                self._send_cmd({"cmd": "clear", "serial": serial}, platform=platform)
                if self._clear_event.wait(timeout=14.0):
                    return self._clear_ok
        except Exception:
            pass

        if platform == "android":
            try:
                return clear_cmd_location_once(serial or None)
            except Exception:
                return False

        # iOS fallback one-shot clear if persistent worker wasn't running or timed out.
        if getattr(sys, "frozen", False):
            try:
                cmd = [sys.executable, "--ios-worker", "--clear-once"]
                if serial:
                    cmd.append(f"--serial={serial}")
                result = subprocess.run(cmd, capture_output=True, timeout=14, **_subprocess_kwargs())
                return result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False

        tool = _resolve_tool()
        if tool is not None and tool.is_file():
            try:
                result = subprocess.run(
                    [str(tool), "developer", "dvt", "simulate-location", "clear", "--userspace"],
                    capture_output=True,
                    timeout=14,
                    **_subprocess_kwargs(),
                )
                return result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False
        return False

    def shutdown(self) -> None:
        self._closed = True
        self._stop_runner_thread()
        self._stop_worker_proc()


SPONSOR_PROMPT_COOLDOWN_S = 86400.0  # At most once every 24 hours
SPONSOR_TRIGGER_DISTANCE_M = 1000.0  # Trigger milestone: 1 km during an active run


def maybe_prompt_sponsor_at_milestone(
    prefs: dict[str, Any],
    *,
    had_sent: bool,
    covered_distance_m: float,
    now_ts: float | None = None,
    rng: Any = None,
) -> bool:
    """Record reaching the 1 km milestone during an active simulated run and occasionally trigger the sponsor dialog.

    Rules to stay polite and non-intrusive:
    - Requires at least one coordinate actually sent to the phone (`had_sent=True`).
    - Triggers once per run upon reaching >= 1000 m (`SPONSOR_TRIGGER_DISTANCE_M`) without interrupting the run.
    - Never prompts if the user opted out (`sponsor_prompt_disabled=True`).
    - Never prompts more than once every 24 hours (`SPONSOR_PROMPT_COOLDOWN_S`).
    - Prompts on the 1st 1 km milestone, then occasionally (~35% chance or every 3rd milestone once cooldown passes).
    """
    if not had_sent or float(covered_distance_m or 0.0) < SPONSOR_TRIGGER_DISTANCE_M:
        return False

    count = int(prefs.get("successful_runs") or 0) + 1
    prefs["successful_runs"] = count

    if bool(prefs.get("sponsor_prompt_disabled")):
        return False

    now = time.time() if now_ts is None else float(now_ts)
    last_ts = float(prefs.get("last_sponsor_prompt_ts") or 0.0)
    if last_ts > 0.0 and (now - last_ts) < SPONSOR_PROMPT_COOLDOWN_S:
        return False

    r_gen = rng if rng is not None else random
    should_show = (count == 1) or (count % 3 == 0) or (r_gen.random() < 0.35)
    if should_show:
        prefs["last_sponsor_prompt_ts"] = now
        return True
    return False


# Backwards-compatible alias
maybe_prompt_sponsor_after_run = maybe_prompt_sponsor_at_milestone


__all__ = [
    "APP_DIR",
    "ENV_PYTHON",
    "SPONSOR_PROMPT_COOLDOWN_S",
    "SPONSOR_TRIGGER_DISTANCE_M",
    "TOOL",
    "WORKER_SCRIPT",
    "LocationSimulation",
    "connect_android_wifi",
    "device_connected",
    "disconnect_android_wifi",
    "enable_android_wifi",
    "enable_ios_wifi",
    "maybe_prompt_sponsor_after_run",
    "maybe_prompt_sponsor_at_milestone",
    "open_android_dev_options",
    "pair_ios_device",
    "probe_device",
    "probe_device_detail",
    "probe_devices",
    "reveal_ios_developer_mode",
    "setup_android_device",
]
