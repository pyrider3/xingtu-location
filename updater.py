"""Lightweight GitHub Releases update checker for Xingtu Location."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

APP_VERSION = "4.1.0"
GITHUB_REPO = "pyrider3/xingtu-location"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
USER_AGENT = f"XingtuLocationDesktop/{APP_VERSION}"

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_HEX_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)
_BODY_SHA_RE = re.compile(r"commit[:：\s]+`?([0-9a-f]{7,40})`?", re.IGNORECASE)


def _base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def load_build_meta() -> dict[str, str]:
    """Read optional CI-generated build_meta.json (sha, version, built_at)."""
    for candidate in (
        _base_dir() / "build_meta.json",
        Path(__file__).resolve().parent / "build_meta.json",
        Path(sys.executable).resolve().parent / "build_meta.json",
    ):
        try:
            if candidate.is_file():
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
        except (OSError, ValueError):
            continue
    return {"version": APP_VERSION, "sha": "", "built_at": ""}


def _parse_semver(text: str) -> tuple[int, int, int] | None:
    m = _SEMVER_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def check_for_updates(timeout: float = 7.0) -> dict[str, Any]:
    """Check GitHub Releases for a newer version or newer rolling Windows build."""
    meta = load_build_meta()
    cur_ver = meta.get("version") or APP_VERSION
    cur_sha = (meta.get("sha") or "").strip().lower()
    cur_tuple = _parse_semver(cur_ver) or (4, 1, 0)

    try:
        req = Request(
            LATEST_RELEASE_API,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/vnd.github+json",
            },
        )
        with urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except Exception as exc:
        return {
            "ok": False,
            "has_update": False,
            "current_version": cur_ver,
            "current_sha": cur_sha[:7] if cur_sha else "",
            "url": RELEASES_PAGE,
            "release_url": RELEASES_PAGE,
            "download_url": RELEASES_PAGE,
            "message": f"检查更新失败（请检查网络或代理）：{exc}",
        }

    tag = str(data.get("tag_name") or "")
    title = str(data.get("name") or tag or "最新版")
    body = str(data.get("body") or "").strip()
    html_url = str(data.get("html_url") or RELEASES_PAGE)
    published_at = str(data.get("published_at") or "")
    raw_commitish = str(data.get("target_commitish") or "").strip().lower()
    if _HEX_SHA_RE.match(raw_commitish):
        remote_sha = raw_commitish
    else:
        m_sha = _BODY_SHA_RE.search(body)
        remote_sha = m_sha.group(1).lower() if m_sha else ""

    # Look for semver in tag_name, title, or release body
    remote_tuple = _parse_semver(tag) or _parse_semver(title) or _parse_semver(body)
    latest_version = f"v{remote_tuple[0]}.{remote_tuple[1]}.{remote_tuple[2]}" if remote_tuple else tag

    has_update = False
    if remote_tuple is not None and remote_tuple > cur_tuple:
        has_update = True
    elif remote_tuple is not None and remote_tuple < cur_tuple:
        has_update = False
    elif cur_sha and remote_sha and len(remote_sha) >= 7 and not remote_sha.startswith(cur_sha[:7]) and not cur_sha.startswith(remote_sha[:7]):
        # Same semver (or rolling windows-latest tag), but a newer commit was released!
        has_update = True

    assets = []
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        assets.append({
            "name": str(asset.get("name") or ""),
            "size": int(asset.get("size") or 0),
            "url": str(asset.get("browser_download_url") or html_url),
        })

    if has_update:
        short_sha = f" ({remote_sha[:7]})" if remote_sha and len(remote_sha) >= 7 else ""
        msg = f"发现新版本：{title}{short_sha}，点击下方按钮即可前往下载更新。"
    else:
        msg = f"当前已是最新版本（v{cur_ver}）"

    return {
        "ok": True,
        "has_update": has_update,
        "current_version": cur_ver,
        "current_sha": cur_sha[:7] if cur_sha else "",
        "latest_version": latest_version,
        "latest_tag": tag,
        "latest_sha": remote_sha[:7] if len(remote_sha) >= 7 else "",
        "title": title,
        "published_at": published_at,
        "notes": body,
        "url": html_url,
        "release_url": html_url,
        "download_url": html_url,
        "assets": assets,
        "message": msg,
    }
