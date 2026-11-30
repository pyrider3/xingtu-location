# -*- mode: python ; coding: utf-8 -*-
import importlib.metadata as md
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

repo_root = Path(SPECPATH).resolve().parent

datas = [
    (str(repo_root / "icon.svg"), "."),
    (str(repo_root / "windows" / "icon.ico"), "windows"),
    (str(repo_root / "windows" / "web"), "windows/web"),
]
binaries = []
hiddenimports = ["routing", "app", "ios_worker", "windows.win_backend"]

for pkg in (
    "pymobiledevice3",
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
