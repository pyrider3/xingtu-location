"""Windows desktop launcher (Edge WebView2 via pywebview, with automatic Edge/Chrome app-window fallback)."""

from __future__ import annotations

import inspect
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

BASE_DIR = (
    Path(getattr(sys, "_MEIPASS"))
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent.parent
)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

for _stream in (sys.stdout, sys.stderr, sys.stdin):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _local_app_dir() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return root / "XingtuLocation"
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return root / "xingtu-location"


LOG_PATH = _local_app_dir() / "startup.log"


def _log(msg: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if LOG_PATH.is_file() and LOG_PATH.stat().st_size > 1024 * 1024:
            LOG_PATH.write_text("", encoding="utf-8")
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {msg}\n")
    except OSError:
        pass


def _show_error_dialog(title: str, message: str) -> None:
    _log(f"ERROR DIALOG [{title}]: {message}")
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    try:
        sys.stderr.write(f"{title}: {message}\n")
    except Exception:
        pass


def _unblock_downloaded_binaries() -> int:
    """Strip NTFS Zone.Identifier (Mark of the Web) from own app dir before loading .NET/pythonnet DLLs."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return 0
    app_root = Path(sys.executable).resolve().parent
    exts = {".dll", ".exe", ".pyd", ".config"}
    removed = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(app_root):
            for fname in filenames:
                if Path(fname).suffix.lower() not in exts:
                    continue
                ads = f"{os.path.join(dirpath, fname)}:Zone.Identifier"
                try:
                    os.remove(ads)
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
    except OSError:
        pass
    if removed:
        _log(f"Unblocked Zone.Identifier on {removed} file(s) under {app_root}")
    return removed


# Worker dispatch BEFORE redirecting stdout/stderr so pipes work cleanly!
if "--ios-worker" in sys.argv:
    try:
        from ios_worker import main as ios_worker_main

        raise SystemExit(ios_worker_main([a for a in sys.argv[1:] if a != "--ios-worker"]))
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        raise SystemExit(1)

if "--android-worker" in sys.argv:
    try:
        from android_worker import main as android_worker_main

        raise SystemExit(android_worker_main([a for a in sys.argv[1:] if a != "--android-worker"]))
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        raise SystemExit(1)

if "--self-test" in sys.argv:
    def _trace(step: str) -> None:
        _log(f"[self-test] {step}")
        if sys.stderr is not None:
            try:
                sys.stderr.write(f"[self-test] {step}\n")
                sys.stderr.flush()
            except Exception:
                pass

    _trace("start")
    _unblock_downloaded_binaries()
    _trace("unblock done")
    report: dict[str, object] = {"ok": True, "platform": sys.platform, "frozen": bool(getattr(sys, "frozen", False))}
    try:
        _trace("import geo/updater/routing/app/workers")
        import android_worker  # noqa: E402
        import app  # noqa: E402, F401
        import driver_installer  # noqa: E402, F401
        import geo  # noqa: E402, F401
        import ios_worker  # noqa: E402, F401
        import routing  # noqa: E402, F401
        import updater  # noqa: E402, F401
        from windows import win_backend  # noqa: E402, F401

        adb = android_worker.resolve_adb()
        apk = android_worker.resolve_helper_apk()
        report["adb_found"] = adb is not None
        report["adb_path"] = str(adb) if adb else ""
        report["helper_apk_found"] = apk is not None
        report["helper_apk_path"] = str(apk) if apk else ""
        if sys.platform == "win32":
            _trace("import webview")
            import webview  # noqa: F401
            _trace("import clr")
            import clr  # noqa: F401
            _trace("import webview.platforms.winforms")
            import webview.platforms.winforms  # noqa: F401
            _trace("winforms imported ok")
            report["webview_winforms_ok"] = True
    except BaseException as exc:
        _trace(f"exception: {type(exc).__name__}: {exc}")
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
    sys.stdout.write(json.dumps(report, ensure_ascii=True) + "\n")
    sys.stdout.flush()
    _trace("done, exiting")
    # Use os._exit after flushing to avoid pythonnet CLR teardown deadlocks in headless mode
    os._exit(0 if report["ok"] else 1)

# PyInstaller console=False sets sys.stdout/sys.stderr to None when not piped.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        sys.stderr = LOG_PATH.open("a", encoding="utf-8")
    except OSError:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

from windows.win_backend import StudioController, create_server  # noqa: E402


class DesktopBridge:
    """JS-to-Python bridge exposed as window.pywebview.api inside Edge WebView2."""

    def __init__(self, controller: StudioController):
        self._controller = controller
        self._window = None

    def attach(self, window) -> None:
        self._window = window

    def open_gpx_dialog(self) -> dict | None:
        if self._window is None:
            return None
        import webview

        result = self._window.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=("GPX 轨迹文件 (*.gpx)", "所有文件 (*.*)"),
        )
        if not result:
            return None
        file_path = Path(result[0])
        return self._controller.import_gpx(file_path.read_text(encoding="utf-8"))

    def save_gpx_dialog(self, gpx_text: str) -> dict:
        if self._window is None:
            return {"saved": False}
        import webview

        result = self._window.create_file_dialog(
            webview.SAVE_DIALOG,
            save_filename="xingtu-run.gpx",
            file_types=("GPX 轨迹文件 (*.gpx)",),
        )
        if not result:
            return {"saved": False}
        target = Path(result if isinstance(result, str) else result[0])
        target.write_text(gpx_text, encoding="utf-8")
        return {"saved": True, "path": str(target)}

    def quit_app(self) -> dict:
        self._controller.quit_requested = True
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
        return {"ok": True}


def _find_chromium_browser() -> str | None:
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.extend([
            str(Path(local_app) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ])
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


def _run_browser_app_fallback(url: str, controller: StudioController) -> None:
    """Launch standalone Edge/Chrome --app window and stay alive until the window closes."""
    browser = _find_chromium_browser()
    proc: subprocess.Popen | None = None
    if browser:
        profile_dir = _local_app_dir() / "BrowserAppProfile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            browser,
            f"--app={url}",
            "--window-size=1260,820",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msEdgeSidebarV2",
        ]
        _log(f"Launching standalone browser app fallback: {browser}")
        try:
            proc = subprocess.Popen(cmd)
        except OSError as exc:
            _log(f"Failed launching {browser}: {exc}")
            proc = None

    if proc is None:
        _log("Opening system default web browser fallback")
        webbrowser.open(url)

    # Wait for user session: exit cleanly when browser process ends or frontend heartbeat stops.
    started_at = time.monotonic()
    while True:
        time.sleep(0.5)
        if controller.quit_requested:
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            break
        elapsed = time.monotonic() - started_at
        if proc is not None and proc.poll() is not None:
            # If Chromium handed off to an existing profile process immediately (< 3s), rely on heartbeat instead
            if elapsed >= 4.0 or (controller.client_seen and time.monotonic() - controller.last_heartbeat > 6.0):
                break
        if controller.client_seen:
            if time.monotonic() - controller.last_heartbeat > 12.0:
                break
        elif elapsed > 45.0:
            # Never saw a single browser request after 45s
            break


def _launch_webview(url: str, controller: StudioController) -> bool:
    """Try launching native Edge WebView2 via pywebview. Return False to trigger browser-app fallback."""
    _unblock_downloaded_binaries()

    webview_dir = _local_app_dir() / "WebView2"
    webview_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("WEBVIEW2_USER_DATA_FOLDER", str(webview_dir))

    try:
        import webview
    except Exception as exc:
        _log(f"pywebview import failed ({type(exc).__name__}: {exc}), falling back to browser app")
        return False

    try:
        bridge = DesktopBridge(controller)
        window = webview.create_window(
            "星图定位",
            url,
            width=1260,
            height=820,
            min_size=(920, 620),
            text_select=False,
            js_api=bridge,
        )
        bridge.attach(window)

        def on_closing() -> None:
            controller.shutdown()

        window.events.closing += on_closing

        start_kwargs: dict[str, object] = {}
        if sys.platform == "win32":
            start_kwargs["gui"] = "edgechromium"
        else:
            icon_ico = BASE_DIR / "windows" / "icon.ico"
            if icon_ico.is_file():
                start_kwargs["icon"] = str(icon_ico)

        sig = inspect.signature(webview.start)
        if "private_mode" in sig.parameters:
            start_kwargs["private_mode"] = False
        if "storage_path" in sig.parameters:
            start_kwargs["storage_path"] = str(webview_dir)

        _log(f"Starting pywebview with args={list(start_kwargs.keys())}")
        webview.start(**start_kwargs)
        return True
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            return True
        _log(f"pywebview failed to start: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        return False


def main() -> int:
    _log(f"Startup args={sys.argv} frozen={getattr(sys, 'frozen', False)} base={BASE_DIR}")
    server_only = "--server-only" in sys.argv
    browser_only = "--browser" in sys.argv
    port = 0
    for arg in sys.argv[1:]:
        if arg.startswith("--port="):
            port = int(arg.split("=", 1)[1])

    controller = StudioController()
    server = create_server(controller, port=port)
    url = f"http://127.0.0.1:{server.server_port}/"

    worker = threading.Thread(target=server.serve_forever, daemon=True, name="win-http")
    worker.start()

    try:
        if server_only:
            print(f"XINGTU_URL={url}", flush=True)
            threading.Event().wait()
            return 0

        if browser_only or not _launch_webview(url, controller):
            _run_browser_app_fallback(url, controller)
    except KeyboardInterrupt:
        pass
    finally:
        controller.shutdown()
        server.shutdown()
        worker.join(timeout=2.0)
    return 0


if __name__ == "__main__":
    try:
        rc = main()
        os._exit(rc)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
        os._exit(code)
    except BaseException as exc:
        tb = traceback.format_exc()
        _log(f"FATAL UNHANDLED EXCEPTION:\n{tb}")
        _show_error_dialog(
            "星图定位启动失败",
            f"程序启动时发生错误：{exc}\n\n"
            f"如果你是从压缩包直接双击运行，请先将整个压缩包完全解压后再打开。\n"
            f"详细日志：{LOG_PATH}",
        )
        os._exit(1)
