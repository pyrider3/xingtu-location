# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files

repo_root = Path(SPECPATH).resolve().parent

datas = [
    (str(repo_root / "icon.svg"), "."),
    (str(repo_root / "windows" / "icon.ico"), "windows"),
    (str(repo_root / "windows" / "web"), "windows/web"),
]
binaries = []
hiddenimports = ["routing", "app", "ios_worker", "windows.win_backend"]

for pkg in ("pymobiledevice3", "webview"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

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
    upx=True,
    console=False,
    icon=str(repo_root / "windows" / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="星图定位",
)
