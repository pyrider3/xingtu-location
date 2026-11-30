"""Windows desktop launcher (Edge WebView2 via pywebview, with browser/headless fallback)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

# PyInstaller console=False sets sys.stdout/sys.stderr to None when not piped.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

BASE_DIR = (
    Path(getattr(sys, "_MEIPASS"))
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent.parent
)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

if "--ios-worker" in sys.argv:
    import traceback

    try:
        from ios_worker import main as worker_main

        raise SystemExit(worker_main([a for a in sys.argv[1:] if a != "--ios-worker"]))
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        raise SystemExit(1)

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


def _open_browser_fallback(url: str) -> None:
    for candidate in (
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if candidate and Path(candidate).is_file():
            subprocess.Popen([candidate, f"--app={url}"])
            return
    webbrowser.open(url)


def main() -> int:
    server_only = "--server-only" in sys.argv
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

        try:
            import webview
        except ImportError:
            print(f"pywebview 未安装，已在浏览器打开：{url}", flush=True)
            _open_browser_fallback(url)
            threading.Event().wait()
            return 0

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
        gui_backend = "edgechromium" if sys.platform == "win32" else None
        icon_ico = BASE_DIR / "windows" / "icon.ico"
        start_kwargs = {"gui": gui_backend} if gui_backend else {}
        if icon_ico.is_file() and sys.platform != "win32":
            start_kwargs["icon"] = str(icon_ico)
        webview.start(**start_kwargs)
    except KeyboardInterrupt:
        pass
    finally:
        controller.shutdown()
        server.shutdown()
        worker.join(timeout=2.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
