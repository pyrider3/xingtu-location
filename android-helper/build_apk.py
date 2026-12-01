#!/usr/bin/env python3
"""Zero-Gradle build script for xingtu-android-helper.apk using Android SDK build-tools."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _find_android_sdk() -> Path:
    candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        r"C:\Android\android-sdk" if sys.platform == "win32" else None,
        str(Path.home() / "Android/Sdk"),
        "/usr/local/lib/android/sdk",
    ]
    for raw in candidates:
        if raw and Path(raw).is_dir():
            return Path(raw)
    raise RuntimeError("Android SDK not found (set ANDROID_HOME or ANDROID_SDK_ROOT)")


def _version_key(name: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in name.replace("-", ".").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if digits:
            nums.append(int(digits))
    return tuple(nums)


def _find_tool(directory: Path, stem: str) -> Path:
    exts = (".bat", ".exe", "") if sys.platform == "win32" else ("", ".sh")
    for ext in exts:
        p = directory / f"{stem}{ext}"
        if p.is_file():
            return p
    raise RuntimeError(f"Tool {stem} not found in {directory}")


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd) if cwd else None, check=True)


def build_apk(output_path: Path) -> Path:
    sdk = _find_android_sdk()
    platforms = sorted(
        [p for p in (sdk / "platforms").glob("android-*") if (p / "android.jar").is_file()],
        key=lambda p: _version_key(p.name),
    )
    if not platforms:
        raise RuntimeError(f"No android.jar found under {sdk / 'platforms'}")
    # Prefer API 34/35 if available, otherwise highest installed
    android_jar = platforms[-1] / "android.jar"

    build_tools_dirs = sorted(
        [p for p in (sdk / "build-tools").iterdir() if p.is_dir()],
        key=lambda p: _version_key(p.name),
    )
    if not build_tools_dirs:
        raise RuntimeError(f"No build-tools found under {sdk / 'build-tools'}")
    bt = build_tools_dirs[-1]

    aapt2 = _find_tool(bt, "aapt2")
    d8 = _find_tool(bt, "d8")
    zipalign = _find_tool(bt, "zipalign")
    apksigner = _find_tool(bt, "apksigner")
    javac = shutil.which("javac") or "javac"
    keytool = shutil.which("keytool") or "keytool"

    print(f"Using SDK={sdk}, android.jar={android_jar}, build-tools={bt.name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="xingtu-apk-") as tmp_str:
        tmp = Path(tmp_str)
        classes_dir = tmp / "classes"
        dex_dir = tmp / "dex"
        classes_dir.mkdir()
        dex_dir.mkdir()

        java_files = [str(p) for p in sorted((ROOT / "src").rglob("*.java"))]
        _run([
            javac,
            "-source", "8",
            "-target", "8",
            "-Xlint:-options",
            "-encoding", "UTF-8",
            "-classpath", str(android_jar),
            "-d", str(classes_dir),
            *java_files,
        ])

        class_files = [str(p) for p in sorted(classes_dir.rglob("*.class"))]
        _run([
            str(d8),
            "--min-api", "24",
            "--lib", str(android_jar),
            "--output", str(dex_dir),
            *class_files,
        ])

        base_apk = tmp / "base.apk"
        _run([
            str(aapt2),
            "link",
            "-o", str(base_apk),
            "--manifest", str(ROOT / "AndroidManifest.xml"),
            "-I", str(android_jar),
            "--min-sdk-version", "24",
            "--target-sdk-version", "34",
        ])

        # Add classes.dex into base_apk
        with zipfile.ZipFile(base_apk, "a", compression=zipfile.ZIP_DEFLATED) as zf:
            for dex_file in sorted(dex_dir.glob("*.dex")):
                zf.write(dex_file, arcname=dex_file.name)

        aligned_apk = tmp / "aligned.apk"
        _run([str(zipalign), "-f", "-p", "4", str(base_apk), str(aligned_apk)])

        keystore = tmp / "xingtu-debug.keystore"
        _run([
            keytool,
            "-genkeypair",
            "-v",
            "-keystore", str(keystore),
            "-storepass", "xingtu123",
            "-keypass", "xingtu123",
            "-alias", "xingtu",
            "-keyalg", "RSA",
            "-keysize", "2048",
            "-validity", "10000",
            "-dname", "CN=Xingtu Location Helper,O=Xingtu,C=CN",
        ])

        output_path.parent.mkdir(parents=True, exist_ok=True)
        _run([
            str(apksigner),
            "sign",
            "--ks", str(keystore),
            "--ks-pass", "pass:xingtu123",
            "--key-pass", "pass:xingtu123",
            "--ks-key-alias", "xingtu",
            "--out", str(output_path),
            str(aligned_apk),
        ])
        _run([str(apksigner), "verify", str(output_path)])

    print(f"Built APK successfully: {output_path} ({output_path.stat().st_size} bytes)", flush=True)
    return output_path


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT / "dist" / "xingtu-android-helper.apk")
    build_apk(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
