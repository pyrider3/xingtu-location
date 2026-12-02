# -*- mode: python ; coding: utf-8 -*-
import importlib.metadata as md
import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

repo_root = Path(SPECPATH).resolve().parent

datas = [
    (str(repo_root / "icon.svg"), "."),
    (str(repo_root / "sponsor-qr.jpg"), "."),
    (str(repo_root / "windows" / "icon.ico"), "windows"),
    (str(repo_root / "windows" / "web"), "windows/web"),
]

# Bundle Android platform-tools (adb.exe + DLLs) if staged during CI/build
platform_tools = repo_root / "windows" / "platform-tools"
if platform_tools.is_dir():
    datas.append((str(platform_tools), "platform-tools"))

# Bundle Android mock location helper APK if compiled during CI/build
helper_apk = repo_root / "windows" / "assets" / "xingtu-android-helper.apk"
if helper_apk.is_file():
    datas.append((str(helper_apk), "assets"))

# Bundle CI-generated build_meta.json for in-app update version/SHA checks
build_meta = repo_root / "build_meta.json"
if build_meta.is_file():
    datas.append((str(build_meta), "."))

binaries = []
hiddenimports = [
    "driver_installer",
    "geo",
    "updater",
    "routing",
    "app",
    "ios_worker",
    "android_worker",
    "windows.win_backend",
    "clr",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
]

# Bundle VC++ runtime DLLs explicitly so fresh Windows PCs without VC++ Redistributable launch cleanly
if sys.platform == "win32":
    dll_search_dirs = [
        Path(sys.base_prefix),
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
    ]
    seen_dlls = set()
    for dll_name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "concrt140.dll"):
        for search_dir in dll_search_dirs:
            cand = search_dir / dll_name
            if cand.is_file() and dll_name not in seen_dlls:
                binaries.append((str(cand), "."))
                seen_dlls.add(dll_name)
                break

for pkg in (
    "pymobiledevice3",
    "pmd_pytcp",
    "pmd_net_addr",
    "sslpsk_pmd3",
    "webview",
    "clr_loader",
    "pythonnet",
    "pyimg4",
    "ipsw_parser",
    "pytcp",
    "bytestruct",
    "opack2",
    "qh3",
    "cryptography",
    "developer_disk_image",
    "pytun_pmd3",
    "ifaddr",
    "bpylist2",
    "defusedxml",
    "PIL",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

for dist in md.distributions():
    dist_name = dist.metadata.get("Name")
    if dist_name:
        try:
            datas += copy_metadata(dist_name)
        except Exception:
            pass

datas += collect_data_files("certifi")

a = Analysis(
    [str(repo_root / "windows" / "win_app.py")],
    pathex=[str(repo_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["gi", "gtk", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="星图定位",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(repo_root / "windows" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="星图定位",
)
