"""In-app official Apple USB driver downloader & installer (Windows & Linux) with live progress."""

from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

APPLE_ITUNES_WIN64_URL = "https://www.apple.com/itunes/download/win64"
APPLE_STORE_DEVICES_URI = "ms-windows-store://pdp/?productid=9NP83LWLPZ9K"
USER_AGENT = "XingtuLocationDesktop/4.1"
AMDS_SERVICE_NAME = "Apple Mobile Device Service"
AMDS_MSI_NAME = "AppleMobileDeviceSupport64.msi"


def _subprocess_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def driver_cache_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return root / "XingtuLocation" / "driver-cache"
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return root / "xingtu-location" / "driver-cache"


def is_apple_usbmux_ready(timeout: float = 0.8) -> bool:
    """Return True if Apple Mobile Device Service (Windows TCP 27015) or Linux usbmuxd is reachable."""
    if sys.platform == "win32":
        try:
            with socket.create_connection(("127.0.0.1", 27015), timeout=timeout):
                return True
        except OSError:
            return False
    return Path("/var/run/usbmuxd").exists() or shutil.which("usbmuxd") is not None


def _windows_service_state(service_name: str = AMDS_SERVICE_NAME) -> str:
    """Return 'running', 'stopped', or 'missing' for a Windows service."""
    if sys.platform != "win32":
        return "missing"
    try:
        res = subprocess.run(
            ["sc.exe", "query", service_name],
            capture_output=True,
            text=True,
            timeout=5.0,
            **_subprocess_kwargs(),
        )
        out = (res.stdout + "\n" + res.stderr).upper()
        if res.returncode != 0 and ("1060" in out or "DOES NOT EXIST" in out):
            return "missing"
        if "RUNNING" in out:
            return "running"
        if "STOPPED" in out or "PAUSED" in out or "PENDING" in out:
            return "stopped"
        return "missing"
    except Exception:
        return "missing"


def extract_cab_from_exe(exe_path: Path, cab_path: Path) -> bool:
    """Find embedded Microsoft CAB ('MSCF') inside Apple's iTunes64Setup.exe and write it cleanly."""
    magic = b"MSCF"
    scan_limit = 8 * 1024 * 1024  # PE SFX stub is ~170 KB; scan first 8 MB max
    offset = -1
    with exe_path.open("rb") as fh:
        head = fh.read(scan_limit)
        pos = 0
        while True:
            idx = head.find(magic, pos)
            if idx < 0:
                break
            # Validate CAB header: bytes 4..8 are reserved1 (must be 0), bytes 12..16 reserved2 (must be 0)
            if idx + 36 <= len(head) and head[idx + 4 : idx + 8] == b"\x00\x00\x00\x00" and head[idx + 12 : idx + 16] == b"\x00\x00\x00\x00":
                offset = idx
                break
            pos = idx + 1

        if offset < 0:
            return False

        fh.seek(offset)
        cab_path.parent.mkdir(parents=True, exist_ok=True)
        with cab_path.open("wb") as out:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
    return cab_path.is_file() and cab_path.stat().st_size > 1024 * 1024


def _run_elevated_windows(file_path: str, params: str, show: int = 1) -> tuple[bool, int, str]:
    """Run a Windows command elevated via ShellExecuteExW ('runas') and wait for its exit code."""
    if sys.platform != "win32":
        return False, -1, "仅支持 Windows"

    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    WAIT_INFINITE = 0xFFFFFFFF

    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = file_path
    sei.lpParameters = params
    sei.nShow = show

    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL

    ok = shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        err = ctypes.GetLastError()
        if err == 1223:  # ERROR_CANCELLED
            return False, 1223, "已取消系统管理员授权（安装驱动需在弹窗中点击「是」）"
        return False, int(err), f"无法请求管理员权限（错误码 {err}）"

    exit_code = wintypes.DWORD(0)
    if sei.hProcess:
        try:
            kernel32.WaitForSingleObject(sei.hProcess, WAIT_INFINITE)
            kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code))
        finally:
            kernel32.CloseHandle(sei.hProcess)
    return True, int(exit_code.value), ""


class AppleDriverInstaller:
    """Manages asynchronous download + installation of Apple USB driver with live progress reporting."""

    def __init__(self, on_done: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._on_done = on_done
        self._state: dict[str, Any] = {
            "running": False,
            "stage": "idle",
            "progress": 0.0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "speed_mbps": 0.0,
            "message": "",
            "ok": False,
            "can_cancel": False,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def cancel(self) -> dict[str, Any]:
        self._cancel_event.set()
        with self._lock:
            if self._state["running"] and self._state["can_cancel"]:
                self._state["message"] = "正在取消下载…"
            return dict(self._state)

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return dict(self._state)
            self._cancel_event.clear()
            self._state = {
                "running": True,
                "stage": "checking",
                "progress": 0.03,
                "downloaded_mb": 0.0,
                "total_mb": 0.0,
                "speed_mbps": 0.0,
                "message": "正在检查本机 Apple USB 驱动状态…",
                "ok": False,
                "can_cancel": True,
            }
        threading.Thread(target=self._worker, daemon=True, name="apple-driver-installer").start()
        return self.get_status()

    def _worker(self) -> None:
        try:
            if sys.platform == "win32":
                self._run_windows()
            else:
                self._run_linux()
        except Exception as exc:
            self._update(
                running=False,
                stage="error",
                can_cancel=False,
                ok=False,
                message=f"安装驱动时发生异常：{exc}",
            )
        finally:
            st = self.get_status()
            if self._on_done is not None:
                try:
                    self._on_done(st)
                except Exception:
                    pass

    def _run_windows(self) -> None:
        # 1. Already running?
        if is_apple_usbmux_ready():
            self._update(
                running=False,
                stage="done",
                progress=1.0,
                can_cancel=False,
                ok=True,
                message="Apple USB 驱动服务已在运行中，无需重复安装！",
            )
            return

        # 2. Installed but stopped? Start it in 2 seconds without downloading anything!
        svc_state = _windows_service_state(AMDS_SERVICE_NAME)
        if svc_state == "stopped":
            self._update(
                stage="starting_service",
                progress=0.45,
                can_cancel=False,
                message="检测到本机已安装 Apple 驱动但服务未启动，正在请求启动服务…",
            )
            ok, rc, err = _run_elevated_windows("net.exe", f'start "{AMDS_SERVICE_NAME}"', show=0)
            if ok:
                for _ in range(6):
                    if is_apple_usbmux_ready():
                        self._update(
                            running=False,
                            stage="done",
                            progress=1.0,
                            can_cancel=False,
                            ok=True,
                            message="已成功启动 Apple USB 驱动服务！现在插上 iPhone 并解锁即可连接。",
                        )
                        return
                    time.sleep(0.6)
            elif rc == 1223:
                self._update(running=False, stage="error", can_cancel=False, ok=False, message=err)
                return

        cache = driver_cache_dir()
        cache.mkdir(parents=True, exist_ok=True)
        msi_path = cache / AMDS_MSI_NAME
        setup_path = cache / "iTunes64Setup.exe"
        part_path = cache / "iTunes64Setup.exe.part"
        cab_path = cache / "amds.cab"

        # 3. Reuse previously extracted MSI if already cached (> 20 MB)
        need_download = not (msi_path.is_file() and msi_path.stat().st_size > 20 * 1024 * 1024)
        if need_download:
            self._update(
                stage="downloading",
                progress=0.05,
                can_cancel=True,
                message="正在连接 Apple 官方服务器下载驱动安装包…",
            )
            req = Request(APPLE_ITUNES_WIN64_URL, headers={"User-Agent": USER_AGENT})
            try:
                with urlopen(req, timeout=25) as resp:
                    total_bytes = int(resp.headers.get("Content-Length") or 0)
                    total_mb = round(total_bytes / (1024 * 1024), 1) if total_bytes > 0 else 193.0
                    downloaded = 0
                    t0 = time.monotonic()
                    last_tick = t0
                    with part_path.open("wb") as fh:
                        while True:
                            if self._cancel_event.is_set():
                                fh.close()
                                try:
                                    part_path.unlink(missing_ok=True)
                                except OSError:
                                    pass
                                self._update(
                                    running=False,
                                    stage="cancelled",
                                    can_cancel=False,
                                    ok=False,
                                    message="已取消 Apple 驱动下载。",
                                )
                                return
                            chunk = resp.read(128 * 1024)
                            if not chunk:
                                break
                            fh.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            if now - last_tick >= 0.2:
                                last_tick = now
                                dl_mb = downloaded / (1024 * 1024)
                                elapsed = max(0.1, now - t0)
                                speed = dl_mb / elapsed
                                frac = (downloaded / total_bytes) if total_bytes > 0 else min(0.95, dl_mb / 195.0)
                                pct = int(round(frac * 100))
                                self._update(
                                    stage="downloading",
                                    progress=0.05 + frac * 0.67,
                                    downloaded_mb=round(dl_mb, 1),
                                    total_mb=total_mb,
                                    speed_mbps=round(speed, 1),
                                    message=f"正在从 Apple 官方下载驱动组件… {dl_mb:.1f} / {total_mb:.1f} MB（{pct}% · {speed:.1f} MB/s）",
                                )
                part_path.replace(setup_path)
            except Exception as exc:
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._update(
                    running=False,
                    stage="error",
                    can_cancel=False,
                    ok=False,
                    message=f"从 Apple 官方服务器下载失败（请检查网络连接）：{exc}",
                )
                return

            # 4. Extract lightweight AppleMobileDeviceSupport64.msi (~33 MB) only — no bloated iTunes!
            self._update(
                stage="extracting",
                progress=0.76,
                can_cancel=False,
                message="下载完成，正在提取轻量纯净版 Apple USB 驱动（不安装 iTunes 主程序）…",
            )
            extracted = False
            try:
                if extract_cab_from_exe(setup_path, cab_path):
                    expand_exe = shutil.which("expand") or str(
                        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "expand.exe"
                    )
                    if Path(expand_exe).is_file():
                        subprocess.run(
                            [expand_exe, f"-F:{AMDS_MSI_NAME}", str(cab_path), str(cache)],
                            capture_output=True,
                            timeout=120,
                            **_subprocess_kwargs(),
                        )
                    if not (msi_path.is_file() and msi_path.stat().st_size > 20 * 1024 * 1024):
                        tar_exe = shutil.which("tar")
                        if tar_exe:
                            subprocess.run(
                                [tar_exe, "-xf", str(cab_path), "-C", str(cache), AMDS_MSI_NAME],
                                capture_output=True,
                                timeout=120,
                                **_subprocess_kwargs(),
                            )
                    extracted = msi_path.is_file() and msi_path.stat().st_size > 20 * 1024 * 1024
            finally:
                try:
                    cab_path.unlink(missing_ok=True)
                except OSError:
                    pass

            if not extracted and not setup_path.is_file():
                self._update(
                    running=False,
                    stage="error",
                    can_cancel=False,
                    ok=False,
                    message="未能提取 Apple 驱动安装包，请重试或前往 Microsoft Store 安装 Apple Devices。",
                )
                return

        # 5. Install MSI (preferred: clean ~33 MB driver only) or fallback to full setup exe
        self._update(
            stage="installing",
            progress=0.86,
            can_cancel=False,
            message="正在安装 Apple Mobile Device 驱动… 请在弹出的系统权限提示中点击「是」",
        )
        if msi_path.is_file() and msi_path.stat().st_size > 20 * 1024 * 1024:
            ok, rc, err = _run_elevated_windows(
                "msiexec.exe",
                f'/i "{msi_path}" /qb! /norestart',
                show=1,
            )
        else:
            ok, rc, err = _run_elevated_windows(str(setup_path), "", show=1)

        if not ok:
            self._update(running=False, stage="error", can_cancel=False, ok=False, message=err)
            return
        if rc not in (0, 3010):
            if rc == 1602:
                self._update(running=False, stage="cancelled", can_cancel=False, ok=False, message="安装已被取消。")
            else:
                self._update(
                    running=False,
                    stage="error",
                    can_cancel=False,
                    ok=False,
                    message=f"Apple 驱动安装未完成（返回码 {rc}），可重试或通过 Microsoft Store 安装 Apple Devices。",
                )
            return

        # 6. Verify Apple Mobile Device Service comes online on 127.0.0.1:27015
        self._update(
            stage="verifying",
            progress=0.95,
            can_cancel=False,
            message="安装完成，正在验证 Apple USB 驱动服务状态…",
        )
        ready = False
        for _ in range(10):
            if is_apple_usbmux_ready():
                ready = True
                break
            time.sleep(0.8)

        if not ready and _windows_service_state(AMDS_SERVICE_NAME) == "stopped":
            _run_elevated_windows("net.exe", f'start "{AMDS_SERVICE_NAME}"', show=0)
            for _ in range(5):
                if is_apple_usbmux_ready():
                    ready = True
                    break
                time.sleep(0.8)

        # Free ~200 MB temp installer after successful installation
        try:
            setup_path.unlink(missing_ok=True)
            if ready:
                msi_path.unlink(missing_ok=True)
        except OSError:
            pass

        self._update(
            running=False,
            stage="done",
            progress=1.0,
            can_cancel=False,
            ok=True,
            message=(
                "Apple USB 驱动安装完成并已就绪！现在用数据线连接 iPhone 并解锁屏幕即可开始使用。"
                if ready
                else "Apple USB 驱动已安装完成！若暂时未自动识别手机，请重新插拔数据线或重启一次电脑。"
            ),
        )

    def _run_linux(self) -> None:
        missing_ios = shutil.which("usbmuxd") is None
        missing_adb = shutil.which("adb") is None
        if not missing_ios and not missing_adb:
            self._update(
                running=False,
                stage="done",
                progress=1.0,
                can_cancel=False,
                ok=True,
                message="本机 Linux 所需驱动依赖（usbmuxd / adb）均已安装就绪！插上手机解锁即可连接。",
            )
            return

        pkexec = shutil.which("pkexec")
        cmd: list[str] | None = None
        hint = ""
        if shutil.which("pacman"):
            pkgs = (["usbmuxd", "libimobiledevice"] if missing_ios else []) + (["android-tools"] if missing_adb else [])
            cmd = ["pacman", "-S", "--noconfirm", "--needed", *pkgs]
            hint = f"sudo pacman -S {' '.join(pkgs)}"
        elif shutil.which("apt-get"):
            pkgs = (["usbmuxd", "libimobiledevice-utils"] if missing_ios else []) + (["adb"] if missing_adb else [])
            cmd = ["apt-get", "install", "-y", *pkgs]
            hint = f"sudo apt install {' '.join(pkgs)}"
        elif shutil.which("dnf"):
            pkgs = (["usbmuxd", "libimobiledevice"] if missing_ios else []) + (["android-tools"] if missing_adb else [])
            cmd = ["dnf", "install", "-y", *pkgs]
            hint = f"sudo dnf install {' '.join(pkgs)}"

        if not cmd or not pkexec:
            self._update(
                running=False,
                stage="error",
                can_cancel=False,
                ok=False,
                message=f"请在终端安装缺少的驱动组件：{hint or 'usbmuxd、libimobiledevice、adb'}",
            )
            return

        self._update(
            stage="installing",
            progress=0.5,
            can_cancel=False,
            message=f"正在通过系统包管理器安装驱动依赖（请在授权弹窗输入密码）：{' '.join(cmd)}",
        )
        res = subprocess.run([pkexec, *cmd], capture_output=True, text=True, timeout=300)
        if res.returncode == 0:
            self._update(
                running=False,
                stage="done",
                progress=1.0,
                can_cancel=False,
                ok=True,
                message="系统驱动依赖已安装完成！插上手机并解锁屏幕即可开始使用。",
            )
        else:
            self._update(
                running=False,
                stage="error",
                can_cancel=False,
                ok=False,
                message=f"未能自动安装，可在终端手动执行：{hint}",
            )
