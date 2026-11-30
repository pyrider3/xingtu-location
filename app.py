"""Manage iPhone location & running simulation through a persistent pymobiledevice3 worker."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from routing import RouteTrack, RunSnapshot, RunnerPhysics

APP_DIR = Path(__file__).resolve().parent
WORKER_SCRIPT = APP_DIR / "ios_worker.py"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _subprocess_kwargs() -> dict:
    return {"creationflags": _CREATE_NO_WINDOW} if sys.platform == "win32" else {}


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


def probe_device_detail() -> tuple[bool, str, bool]:
    """Return (connected, device_name, driver_missing) across Linux and Windows."""
    idevice_id = shutil.which("idevice_id")
    if idevice_id:
        try:
            result = subprocess.run(
                [idevice_id, "-l"], capture_output=True, text=True, timeout=4, **_subprocess_kwargs(),
            )
            udids = [line.strip() for line in result.stdout.splitlines() if line.strip()]
            if not udids:
                return False, "", False
            name = ""
            ideviceinfo = shutil.which("ideviceinfo")
            if ideviceinfo:
                try:
                    info = subprocess.run(
                        [ideviceinfo, "-u", udids[0], "-k", "DeviceName"],
                        capture_output=True, text=True, timeout=3, **_subprocess_kwargs(),
                    )
                    name = info.stdout.strip()
                except (OSError, subprocess.TimeoutExpired):
                    pass
            return True, name or "iPhone", False
        except (OSError, subprocess.TimeoutExpired):
            return False, "", False

    # Pure-Python usbmux probe (Windows & environments without libimobiledevice CLI tools)
    try:
        from ios_worker import probe_usbmux_device

        info = asyncio.run(probe_usbmux_device())
        return bool(info.get("connected")), str(info.get("name", "")), bool(info.get("driver_missing"))
    except ImportError:
        pass
    except Exception:
        return False, "", False

    env_python = _resolve_env_python()
    if env_python is not None and WORKER_SCRIPT.is_file():
        try:
            res = subprocess.run(
                [str(env_python), str(WORKER_SCRIPT), "--probe-once"],
                capture_output=True, text=True, timeout=6, **_subprocess_kwargs(),
            )
            line = res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ""
            if line:
                info = json.loads(line)
                return bool(info.get("connected")), str(info.get("name", "")), bool(info.get("driver_missing"))
        except Exception:
            pass
    return False, "", False


def probe_device() -> tuple[bool, str]:
    """Return (connected, device_name) for the first attached USB iPhone."""
    connected, name, _ = probe_device_detail()
    return connected, name


def device_connected() -> bool:
    connected, _ = probe_device()
    return connected


class LocationSimulation:
    """Controls static location pinning and live simulated running on iOS 17+."""

    def __init__(
        self,
        on_state_change: Callable[[], None] | None = None,
        on_run_tick: Callable[[RunSnapshot], None] | None = None,
    ):
        self.phase = "idle"  # "idle" | "connecting" | "sending" | "retrying"
        self.mode = "idle"   # "idle" | "static" | "running"
        self.last_detail = ""
        self.on_state_change = on_state_change
        self.on_run_tick = on_run_tick

        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._run_thread: threading.Thread | None = None
        self._run_cancel = threading.Event()
        self._clear_event = threading.Event()
        self._clear_ok = False
        self._first_sent_event = threading.Event()
        self._runner: RunnerPhysics | None = None
        self._closed = False

    @property
    def runner(self) -> RunnerPhysics | None:
        return self._runner

    @property
    def run_snapshot(self) -> RunSnapshot | None:
        runner = self._runner
        return runner.current if runner is not None else None

    def _notify_state(self) -> None:
        cb = self.on_state_change
        if cb is not None:
            cb()

    def _worker_cmd(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--ios-worker"]
        env_python = _resolve_env_python()
        if env_python is None or not env_python.is_file() or not WORKER_SCRIPT.is_file():
            raise RuntimeError("找不到 iPhone 定位运行环境（请安装 pymobiledevice3）")
        return [str(env_python), str(WORKER_SCRIPT)]

    def _ensure_worker(self) -> subprocess.Popen[str]:
        cmd = self._worker_cmd()
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                **_subprocess_kwargs(),
            )
            self._proc = proc
            self._reader_thread = threading.Thread(
                target=self._read_worker, args=(proc,), daemon=True, name="ios-worker-events"
            )
            self._reader_thread.start()
            return proc

    def _read_worker(self, proc: subprocess.Popen[str]) -> None:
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
                if self.mode != "idle":
                    self.phase = phase
                    self.last_detail = detail
                    self._notify_state()
            elif event == "sent":
                if self.mode != "idle":
                    self.phase = "sending"
                    self.last_detail = ""
                    self._first_sent_event.set()
                    self._notify_state()
            elif event == "cleared":
                self._clear_ok = bool(msg.get("ok"))
                self.last_detail = msg.get("detail", "")
                self._clear_event.set()
        if not self._closed and self.mode != "idle":
            self.phase = "retrying"
            self._notify_state()

    def _send_cmd(self, payload: dict) -> None:
        proc = self._ensure_worker()
        if proc.stdin is None:
            raise RuntimeError("定位通道不可用")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except OSError:
            with self._lock:
                self._proc = None
            proc = self._ensure_worker()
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
        was_sending = self.phase == "sending" and self.mode != "idle"
        self.mode = "static"
        self.phase = "sending" if was_sending else "connecting"
        self.last_detail = ""
        self._notify_state()
        self._send_cmd({"cmd": "set", "lat": float(latitude), "lon": float(longitude)})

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
    ) -> RunSnapshot:
        """Start live simulated running along track."""
        if not track.valid_for_run:
            raise ValueError("请先绘制或生成至少包含 2 个有效点的跑步路线")
        self._stop_runner_thread()
        runner = RunnerPhysics(
            track=track,
            speed_kmh=speed_kmh,
            loop_mode=loop_mode,
            natural_variation=natural_variation,
        )
        self._runner = runner
        self._run_cancel.clear()
        was_sending = self.phase == "sending" and self.mode != "idle"
        if not was_sending:
            self._first_sent_event.clear()
        else:
            self._first_sent_event.set()
        self.mode = "running"
        self.phase = "sending" if was_sending else "connecting"
        self.last_detail = ""
        self._notify_state()

        snap = runner.current
        self._send_cmd({"cmd": "set", "lat": snap.lat, "lon": snap.lon})
        if self.on_run_tick is not None:
            self.on_run_tick(snap)

        self._run_thread = threading.Thread(
            target=self._run_loop, args=(runner,), daemon=True, name="runner-sim-loop"
        )
        self._run_thread.start()
        return snap

    def _run_loop(self, runner: RunnerPhysics) -> None:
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
                self._send_cmd({"cmd": "set", "lat": snap.lat, "lon": snap.lon})
            except OSError:
                pass
            if self.on_run_tick is not None:
                self.on_run_tick(snap)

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

    def restore(self) -> bool:
        """Stop simulation and restore the device's real GPS location."""
        self._stop_runner_thread()
        self.mode = "idle"
        self.phase = "idle"
        self.last_detail = ""
        self._notify_state()

        self._clear_event.clear()
        self._clear_ok = False
        try:
            self._send_cmd({"cmd": "clear"})
            if self._clear_event.wait(timeout=14.0):
                return self._clear_ok
        except Exception:
            pass

        # Fallback one-shot clear if persistent worker timed out.
        if getattr(sys, "frozen", False):
            try:
                result = subprocess.run(
                    [sys.executable, "--ios-worker", "--clear-once"],
                    capture_output=True, timeout=14, **_subprocess_kwargs(),
                )
                return result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False

        tool = _resolve_tool()
        if tool is not None and tool.is_file():
            try:
                result = subprocess.run(
                    [str(tool), "developer", "dvt", "simulate-location", "clear", "--userspace"],
                    capture_output=True, timeout=14, **_subprocess_kwargs(),
                )
                return result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False
        return False

    def shutdown(self) -> None:
        self._closed = True
        self._stop_runner_thread()
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write('{"cmd":"quit"}\n')
                    proc.stdin.flush()
                proc.wait(timeout=2.5)
            except Exception:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    proc.kill()
        with self._lock:
            self._proc = None
