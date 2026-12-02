"""Persistent asyncio worker for iOS GPS simulation (USB + Wi-Fi RemotePairing), probing, pairing, and Developer Mode reveal."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, suppress
import json
import sys
import threading
import time
from typing import Any, cast

from pymobiledevice3 import usbmux
from pymobiledevice3.bonjour import iter_browse_remotepairing
from pymobiledevice3.exceptions import (
    AlreadyMountedError,
    AmfiError,
    ConnectionFailedToUsbmuxdError,
    ConnectionTerminatedError,
    DeveloperModeIsNotEnabledError,
    DeviceNotFoundError,
    InvalidServiceError,
    NoDeviceConnectedError,
    NotPairedError,
    NotTrustedError,
    PairingDialogResponsePendingError,
    PasscodeRequiredError,
    PasswordRequiredError,
    UserDeniedPairingError,
    UserspaceTunnelUnavailableError,
)
from pymobiledevice3.lockdown import create_using_usbmux, get_mobdev2_lockdowns
from pymobiledevice3.remote import tunnel_service
from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService
from pymobiledevice3.remote.tunnel_service import (
    PEER_ALT_IRK_KEY,
    RemotePairingCompletedError,
    RemotePairingLockdownService,
    get_remote_pairing_tunnel_services,
    iter_remote_pair_records_by_identifier,
)
from pymobiledevice3.remote.userspace_tunnel import (
    UserspaceDialPlane,
    UserspaceRsdTunnel,
    UserspaceTun,
    _lifecycle_lock,
)
from pymobiledevice3.services.amfi import AmfiService
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation
from pymobiledevice3.services.mobile_image_mounter import auto_mount
from pymobiledevice3.services.simulate_location import DtSimulateLocation


for _s in (sys.stdout, sys.stderr, sys.stdin):
    if _s is not None and hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def emit(payload: dict[str, Any]) -> None:
    if sys.stdout is None:
        return
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


class WifiRemotePairingRequiredError(RuntimeError):
    """Raised when an iPhone is reachable on Wi-Fi but lacks a RemotePairing tunnel record."""


class DdiMountError(RuntimeError):
    """Raised when downloading or mounting the iOS Developer Disk Image fails."""


class Ios17EarlyTunnelError(RuntimeError):
    """Raised on iOS 17.0-17.3 USB when CoreDeviceProxy is absent and Wi-Fi RemotePairing is unpaired."""


def _parse_ios_version(ver: str) -> tuple[int, int]:
    parts = [p for p in str(ver or "").strip().split(".") if p]
    try:
        major = int(parts[0]) if len(parts) >= 1 else 0
        minor = int(parts[1]) if len(parts) >= 2 else 0
        return major, minor
    except ValueError:
        return 0, 0


def _load_rp_alt_irks() -> dict[str, bytes]:
    """Return {udid: altIRK} for all valid RemotePairing pair records on disk."""
    irks: dict[str, bytes] = {}
    try:
        for identifier, _path, pair_record in iter_remote_pair_records_by_identifier():
            alt_irk = pair_record.get(PEER_ALT_IRK_KEY)
            if isinstance(alt_irk, (bytes, bytearray)) and alt_irk:
                irks[str(identifier)] = bytes(alt_irk)
    except Exception:
        pass
    return irks


def _purge_stale_rp_records(udid: str) -> None:
    """Delete legacy RemotePairing records for this UDID that lack PEER_ALT_IRK_KEY."""
    try:
        for identifier, path, pair_record in iter_remote_pair_records_by_identifier():
            if str(identifier) == udid and not pair_record.get(PEER_ALT_IRK_KEY):
                with suppress(OSError):
                    path.unlink()
    except Exception:
        pass


def classify_ios_error(exc: BaseException | str) -> tuple[str, str]:
    """Translate raw pymobiledevice3 exceptions into (error_code, Chinese hint)."""
    if isinstance(exc, DdiMountError):
        return ("ddi_error", str(exc))
    if isinstance(exc, (WifiRemotePairingRequiredError, Ios17EarlyTunnelError)):
        return ("ios_wifi_needs_rp_pair", str(exc))
    if isinstance(exc, ConnectionFailedToUsbmuxdError):
        return (
            "driver_missing",
            "未检测到 Apple USB 驱动服务，请点击「一键联网安装 Apple 驱动」或在 Microsoft Store 安装 Apple Devices",
        )
    if isinstance(exc, (NoDeviceConnectedError, DeviceNotFoundError)):
        raw = str(exc)
        if raw and ("局域网" in raw or "Wi-Fi" in raw or "无线" in raw):
            return ("disconnected", raw)
        return ("disconnected", "未检测到 iPhone，请检查数据线连接或确认手机与电脑在同一 Wi-Fi")
    if isinstance(exc, (PasswordRequiredError, PasscodeRequiredError)):
        return ("device_locked", "请先解锁 iPhone（输入锁屏密码）后再试")
    if isinstance(exc, UserDeniedPairingError):
        return ("needs_trust", "你在 iPhone 上点击了「不信任」：请重新插拔数据线，在弹窗中点击「信任」并输入锁屏密码")
    if isinstance(exc, (NotPairedError, NotTrustedError, PairingDialogResponsePendingError)):
        return ("needs_trust", "请在 iPhone 屏幕弹窗中点击「信任此电脑」并输入锁屏密码")
    if isinstance(exc, DeveloperModeIsNotEnabledError):
        return (
            "dev_mode_off",
            "iPhone 尚未开启「开发者模式」：请先点击「一键显示开发者模式」，再前往 设置 → 隐私与安全性 → 开发者模式 开启并重启",
        )
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return (
            "ios_error",
            "连接 iPhone 响应超时：请确认手机已解锁，若刚点击「信任」请等待 3 秒或重新插拔数据线后重试",
        )

    raw = str(exc) or type(exc).__name__
    low = raw.lower()
    if "developer mode" in low or "developermode" in low:
        return (
            "dev_mode_off",
            "iPhone 尚未开启「开发者模式」：请点击「一键显示开发者模式」并按新手引导开启后重启手机",
        )
    if isinstance(exc, InvalidServiceError):
        if "dtservicehub" in low or "simulatelocation" in low:
            return (
                "ddi_error",
                "iPhone 开发者定位服务未启动：请确认已开启「开发者模式」，且电脑可联网以首次自动挂载 iOS 开发者镜像",
            )
        return (
            "dev_mode_off",
            "iPhone 尚未开启「开发者模式」或开发者镜像未挂载：请先开启「开发者模式」并保持电脑联网重试",
        )
    if "password" in low or "passcode" in low or "locked" in low:
        return ("device_locked", "请先解锁 iPhone 屏幕并输入锁屏密码")
    if "trust" in low or "pair" in low or "invalidhostid" in low:
        return ("needs_trust", "请在 iPhone 弹窗中点击「信任此电脑」并输入锁屏密码")
    if "usbmux" in low:
        return (
            "driver_missing",
            "Apple USB 服务未运行，请点击「一键联网安装 Apple 驱动」",
        )
    if "personalized" in low or "developer disk" in low or "ddi" in low or "cryptex" in low or "tss" in low:
        return ("ddi_error", f"挂载 iOS 开发者镜像失败（请确认电脑能访问 GitHub 与 Apple 服务器且已开开发者模式）：{raw}")
    return ("ios_error", raw)


async def _probe_wifi_ios(base: dict[str, Any]) -> dict[str, Any] | None:
    """Discover a paired iPhone over LAN Wi-Fi via pure-Python mDNS (no usbmuxd/avahi required)."""
    rp_irks = _load_rp_alt_irks()

    # 1. Probe _apple-mobdev2._tcp (returns rich TcpLockdownClient with name, iOS version, dev mode)
    found_ld = None
    try:
        gen = get_mobdev2_lockdowns(only_paired=True, timeout=2.0)
        try:
            async for _ip, ld in gen:
                found_ld = ld
                break
        finally:
            await gen.aclose()
    except Exception:
        found_ld = None

    if found_ld is not None:
        try:
            udid = str(getattr(found_ld, "udid", "") or "")
            vals = getattr(found_ld, "all_values", {}) or {}
            name = str(vals.get("DeviceName") or getattr(found_ld, "display_name", "") or "iPhone")
            ios_ver = str(vals.get("ProductVersion") or getattr(found_ld, "product_version", "") or "")
            has_dev_mode = False
            dev_enabled: bool | None = None
            try:
                has_dev_mode = bool(found_ld.has_developer_mode)
                if has_dev_mode:
                    dev_enabled = bool(await asyncio.wait_for(found_ld.get_developer_mode_status(), timeout=2.0))
                else:
                    dev_enabled = True
            except Exception:
                dev_enabled = None

            base["connection_type"] = "wifi"
            base["wifi_enabled"] = True
            base["serial"] = udid
            base["name"] = name
            base["ios_version"] = ios_ver
            base["paired"] = True
            base["has_dev_mode"] = has_dev_mode
            base["dev_mode_enabled"] = dev_enabled

            if has_dev_mode and dev_enabled is False:
                base["connected"] = True
                base["status_code"] = "dev_mode_off"
                base["hint"] = "iPhone 尚未开启「开发者模式」，请先插线并点击「一键显示开发者模式」开启"
                return base

            # On iOS 17+, wireless RSD tunnels require a RemotePairing record with altIRK
            needs_rp = True
            try:
                major = int(ios_ver.split(".", 1)[0]) if ios_ver else 17
                needs_rp = major >= 17
            except ValueError:
                needs_rp = True

            if needs_rp and udid not in rp_irks:
                base["connected"] = False
                base["rp_paired"] = False
                base["status_code"] = "ios_wifi_needs_rp_pair"
                base["hint"] = (
                    f"已在局域网发现 {name}，但尚未完成无线隧道密钥配对："
                    "请短暂插线一次，点击「无线」→「一键开启 iPhone 无线连接」即可永久免线使用"
                )
                return base

            base["connected"] = True
            base["rp_paired"] = True
            base["status_code"] = "ready"
            ver_tag = f"iOS {ios_ver} · " if ios_ver else ""
            base["hint"] = f"{ver_tag}Wi-Fi 无线就绪 · 点击开始即可模拟"
            return base
        finally:
            with suppress(Exception):
                await asyncio.wait_for(found_ld.close(), timeout=1.5)

    # 2. Fallback: if we already have RemotePairing records, scan _remotepairing._tcp directly
    if rp_irks:
        matcher = getattr(tunnel_service, "_match_remote_pair_record", None)
        if callable(matcher):
            answers = iter_browse_remotepairing(timeout=1.8)
            try:
                async for answer in answers:
                    matched_udid = matcher(answer, rp_irks)
                    if matched_udid:
                        host = str(getattr(answer, "host", "") or "").removesuffix(".local").removesuffix(".")
                        base["connected"] = True
                        base["connection_type"] = "wifi"
                        base["wifi_enabled"] = True
                        base["rp_paired"] = True
                        base["serial"] = str(matched_udid)
                        base["name"] = host or "iPhone"
                        base["paired"] = True
                        base["status_code"] = "ready"
                        base["hint"] = "Wi-Fi 无线就绪 · 点击开始即可模拟"
                        return base
            except Exception:
                pass
            finally:
                with suppress(Exception):
                    await answers.aclose()

    return None


async def _pair_lockdown_with_passcode_wait(
    serial: str | None = None,
    total_timeout: float = 45.0,
) -> Any:
    """Pair with an attached USB iPhone, surviving the iOS 16-27 passcode screen and USB re-enumeration."""
    deadline = time.monotonic() + max(8.0, float(total_timeout))
    last_exc: Exception | None = None
    ld: Any = None

    while time.monotonic() < deadline:
        remaining = max(1.5, deadline - time.monotonic())
        if ld is None:
            try:
                ld = await asyncio.wait_for(
                    create_using_usbmux(serial=serial or None, autopair=False),
                    timeout=min(6.0, remaining),
                )
            except (ConnectionFailedToUsbmuxdError, NoDeviceConnectedError, DeviceNotFoundError):
                raise
            except (PasswordRequiredError, PasscodeRequiredError) as exc:
                last_exc = exc
                await asyncio.sleep(1.0)
                continue
            except (ConnectionResetError, ConnectionTerminatedError, BrokenPipeError, OSError, asyncio.TimeoutError) as exc:
                last_exc = exc
                await asyncio.sleep(1.0)
                continue

        if getattr(ld, "paired", False):
            return ld

        try:
            await asyncio.wait_for(ld.pair(timeout=min(4.0, remaining)), timeout=min(8.0, remaining + 2.0))
            if await asyncio.wait_for(ld.validate_pairing(), timeout=6.0):
                return ld
        except UserDeniedPairingError:
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)
            raise
        except (PairingDialogResponsePendingError, PasswordRequiredError, PasscodeRequiredError) as exc:
            # User hasn't tapped Trust yet OR just tapped Trust and is typing their 6-digit passcode!
            last_exc = exc
            await asyncio.sleep(0.9)
            # Re-check whether AMDS/usbmuxd saved a valid pair record in the background
            with suppress(Exception):
                if await asyncio.wait_for(ld.validate_pairing(), timeout=3.0):
                    return ld
            continue
        except (ConnectionResetError, ConnectionTerminatedError, BrokenPipeError, OSError, asyncio.TimeoutError) as exc:
            # USB-C iPhones (e.g. iPhone 15 Pro) often re-enumerate right after tapping Trust
            last_exc = exc
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)
            ld = None
            await asyncio.sleep(1.1)
            continue
        except Exception:
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)
            raise

    if ld is not None:
        with suppress(Exception):
            await asyncio.wait_for(ld.close(), timeout=1.5)
    if isinstance(last_exc, (PasswordRequiredError, PasscodeRequiredError)):
        raise last_exc
    raise PairingDialogResponsePendingError("等待 iPhone 点击「信任」或输入锁屏密码超时")


async def probe_usbmux_device(preferred_serial: str | None = None) -> dict[str, Any]:
    """Probe connected iPhone via USB (usbmuxd) first, then LAN Wi-Fi (pure-Python mDNS)."""
    base: dict[str, Any] = {
        "connected": False,
        "platform": "ios",
        "connection_type": "usb",
        "wifi_enabled": None,
        "rp_paired": False,
        "serial": "",
        "name": "",
        "ios_version": "",
        "driver_missing": False,
        "paired": False,
        "needs_trust": False,
        "has_dev_mode": False,
        "dev_mode_enabled": None,
        "status_code": "disconnected",
        "hint": "请用数据线连接 iPhone，或在局域网内开启无线连接",
    }

    usbmux_down = False
    devices: list[Any] = []
    try:
        devices = await asyncio.wait_for(usbmux.list_devices(), timeout=2.5)
    except ConnectionFailedToUsbmuxdError:
        usbmux_down = True
    except Exception:
        devices = []

    usb_devices = [d for d in devices if getattr(d, "is_usb", True)]
    if usb_devices:
        dev = usb_devices[0]
        if preferred_serial:
            for cand in usb_devices:
                if str(getattr(cand, "serial", "") or "") == preferred_serial:
                    dev = cand
                    break
        serial = str(getattr(dev, "serial", "") or "")
        base["connected"] = True
        base["connection_type"] = "usb"
        base["serial"] = serial
        base["rp_paired"] = serial in _load_rp_alt_irks()

        try:
            ld = await asyncio.wait_for(
                create_using_usbmux(serial=serial, autopair=False),
                timeout=6.0,
            )
        except (NotPairedError, NotTrustedError, PairingDialogResponsePendingError, UserDeniedPairingError):
            base["needs_trust"] = True
            base["status_code"] = "needs_trust"
            base["hint"] = "请在 iPhone 屏幕点击「信任此电脑」并输入锁屏密码（若未弹窗请点「触发信任弹窗」）"
            return base
        except (PasswordRequiredError, PasscodeRequiredError):
            base["status_code"] = "device_locked"
            base["hint"] = "请先解锁 iPhone 屏幕（输入锁屏密码）"
            return base
        except Exception as exc:
            code, hint = classify_ios_error(exc)
            base["status_code"] = code
            base["hint"] = hint
            return base

        try:
            vals = getattr(ld, "all_values", {}) or {}
            base["name"] = str(vals.get("DeviceName") or getattr(ld, "display_name", "") or "iPhone")
            base["ios_version"] = str(vals.get("ProductVersion") or getattr(ld, "product_version", "") or "")
            base["paired"] = bool(getattr(ld, "paired", False))

            if not base["paired"]:
                base["needs_trust"] = True
                base["status_code"] = "needs_trust"
                base["hint"] = "请在 iPhone 屏幕点击「信任此电脑」并输入锁屏密码（若刚点过信任请点「触发信任弹窗」完成授权）"
                return base

            has_dev = False
            try:
                has_dev = bool(ld.has_developer_mode)
            except Exception:
                has_dev = False
            base["has_dev_mode"] = has_dev

            if has_dev:
                try:
                    dev_enabled = bool(await asyncio.wait_for(ld.get_developer_mode_status(), timeout=3.0))
                    base["dev_mode_enabled"] = dev_enabled
                    if not dev_enabled:
                        base["status_code"] = "dev_mode_off"
                        base["hint"] = "iPhone 尚未开启「开发者模式」，点击上方「一键显示开发者模式」按引导开启"
                        return base
                except (PasswordRequiredError, PasscodeRequiredError):
                    base["status_code"] = "device_locked"
                    base["hint"] = "请先解锁 iPhone 屏幕（输入锁屏密码）"
                    return base
                except Exception:
                    base["dev_mode_enabled"] = None
            else:
                base["dev_mode_enabled"] = True

            try:
                base["wifi_enabled"] = bool(await asyncio.wait_for(ld.get_enable_wifi_connections(), timeout=1.5))
            except Exception:
                base["wifi_enabled"] = None

            base["status_code"] = "ready"
            ver_tag = f"iOS {base['ios_version']} · " if base["ios_version"] else ""
            base["hint"] = f"{ver_tag}USB 就绪 · 点击开始即可模拟"
            return base
        finally:
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)

    # No USB iPhone attached -> probe LAN Wi-Fi via pure-Python mDNS (works even when usbmuxd is stopped!)
    wifi_res = await _probe_wifi_ios(dict(base))
    if wifi_res is not None:
        return wifi_res

    if usbmux_down and sys.platform == "win32":
        base["driver_missing"] = True
        base["status_code"] = "driver_missing"
        base["hint"] = "请点击「一键联网安装 Apple 驱动」（安卓无需此驱动）"
    return base


async def pair_ios_device(serial: str | None = None) -> dict[str, Any]:
    """Trigger the iOS 'Trust This Computer' pairing prompt, survive passcode entry, and auto-reveal Developer Mode if off."""
    try:
        ld = await _pair_lockdown_with_passcode_wait(serial=serial or None, total_timeout=45.0)
    except (asyncio.TimeoutError, PairingDialogResponsePendingError):
        return {
            "ok": False,
            "status_code": "needs_trust",
            "message": "等待信任或输入密码超时：请保持 iPhone 屏幕解锁，重新插拔数据线并在弹窗点击「信任」后输入锁屏密码",
        }
    except Exception as exc:
        code, msg = classify_ios_error(exc)
        return {"ok": False, "status_code": code, "message": msg}

    try:
        name = str((getattr(ld, "all_values", {}) or {}).get("DeviceName") or "iPhone")
        has_dev = False
        dev_enabled = True
        revealed = False
        try:
            has_dev = bool(ld.has_developer_mode)
            if has_dev:
                dev_enabled = bool(await asyncio.wait_for(ld.get_developer_mode_status(), timeout=3.0))
                if not dev_enabled:
                    with suppress(Exception):
                        amfi = AmfiService(ld)
                        await asyncio.wait_for(amfi.reveal_developer_mode_option_in_ui(), timeout=8.0)
                        revealed = True
        except Exception:
            pass
    finally:
        with suppress(Exception):
            await asyncio.wait_for(ld.close(), timeout=1.5)

    if has_dev and not dev_enabled:
        if revealed:
            return {
                "ok": True,
                "paired": True,
                "dev_mode_enabled": False,
                "revealed": True,
                "status_code": "dev_mode_off",
                "message": (
                    f"已成功信任 {name}，并已在手机设置中自动显示「开发者模式」！\n"
                    "请打开手机：设置 → 隐私与安全性 → 拉到最底部「开发者模式」→ 打开开关并重启，重启后输入密码确认「打开」即可使用。"
                ),
            }
        return {
            "ok": True,
            "paired": True,
            "dev_mode_enabled": False,
            "status_code": "dev_mode_off",
            "message": f"已信任 {name}！下一步请点击「一键显示开发者模式」并在手机设置中开启并重启。",
        }
    return {
        "ok": True,
        "paired": True,
        "dev_mode_enabled": True,
        "status_code": "ready",
        "message": f"已成功信任 {name}，可以开始模拟定位或模拟运动！",
    }


async def reveal_ios_developer_mode(serial: str | None = None) -> dict[str, Any]:
    """Use AMFI lockdown service to unhide Settings -> Privacy & Security -> Developer Mode on iOS 16+."""
    try:
        ld = await _pair_lockdown_with_passcode_wait(serial=serial or None, total_timeout=35.0)
    except (asyncio.TimeoutError, PairingDialogResponsePendingError):
        return {
            "ok": False,
            "status_code": "needs_trust",
            "message": "等待手机信任超时：请先解锁 iPhone 并点击「信任此电脑」及输入密码，然后再点此按钮",
        }
    except Exception as exc:
        code, msg = classify_ios_error(exc)
        return {"ok": False, "status_code": code, "message": msg}

    try:
        has_dev = False
        try:
            has_dev = bool(ld.has_developer_mode)
        except Exception:
            has_dev = True

        if has_dev:
            try:
                if await asyncio.wait_for(ld.get_developer_mode_status(), timeout=2.5):
                    return {
                        "ok": True,
                        "already_enabled": True,
                        "revealed": True,
                        "status_code": "ready",
                        "message": "你的 iPhone 已经开启「开发者模式」，可以直接开始模拟定位或运动！",
                    }
            except Exception:
                pass
        else:
            return {
                "ok": True,
                "already_enabled": True,
                "revealed": False,
                "status_code": "ready",
                "message": "当前 iOS 版本无需手动开启开发者模式，可直接开始使用。",
            }

        amfi = AmfiService(ld)
        await asyncio.wait_for(amfi.reveal_developer_mode_option_in_ui(), timeout=10.0)
        return {
            "ok": True,
            "already_enabled": False,
            "revealed": True,
            "status_code": "dev_mode_off",
            "message": (
                "已在 iPhone 中显示「开发者模式」入口！\n"
                "请打开手机：设置 → 隐私与安全性 → 拉到最底部 → 开发者模式 → 开启开关并重启；"
                "重启解锁后点「打开」并输入锁屏密码即可。"
            ),
        }
    except AmfiError as exc:
        return {
            "ok": False,
            "status_code": "dev_mode_off",
            "message": f"AMFI 返回异常（{exc}）：请确认 iPhone 已解锁、已点信任电脑，然后重试。",
        }
    except Exception as exc:
        code, msg = classify_ios_error(exc)
        return {"ok": False, "status_code": code, "message": msg}
    finally:
        with suppress(Exception):
            await asyncio.wait_for(ld.close(), timeout=1.5)


async def enable_ios_wifi(serial: str | None = None) -> dict[str, Any]:
    """Enable Wi-Fi sync AND bootstrap the promptless RemotePairing tunnel record over USB."""
    try:
        ld = await _pair_lockdown_with_passcode_wait(serial=serial or None, total_timeout=35.0)
    except (asyncio.TimeoutError, PairingDialogResponsePendingError):
        return {
            "ok": False,
            "message": "等待信任超时：请先用数据线连接并解锁 iPhone，点击信任并输入密码后再开启无线连接。",
        }
    except (ConnectionFailedToUsbmuxdError, NoDeviceConnectedError, DeviceNotFoundError):
        return {
            "ok": False,
            "message": "请先用数据线临时连接 iPhone 并解锁屏幕，再点击此按钮完成一次无线密钥配对（配对完成后即可永久拔线使用）。",
        }
    except Exception as exc:
        _, msg = classify_ios_error(exc)
        return {"ok": False, "message": msg}

    try:
        udid = str(getattr(ld, "udid", "") or "")
        name = str((getattr(ld, "all_values", {}) or {}).get("DeviceName") or "iPhone")

        # 1. Enable iOS Wi-Fi lockdown sync
        await asyncio.wait_for(ld.set_enable_wifi_connections(True), timeout=5.0)
        enabled = bool(await asyncio.wait_for(ld.get_enable_wifi_connections(), timeout=3.0))

        # 2. Bootstrap RemotePairing pair record (promptless over USB lockdown!) for iOS 17+ Wi-Fi tunnels
        rp_paired = False
        rp_err = ""
        if udid:
            _purge_stale_rp_records(udid)
        try:
            rp = await asyncio.wait_for(RemotePairingLockdownService.create(ld), timeout=8.0)
            try:
                try:
                    await asyncio.wait_for(rp.connect(autopair=True), timeout=15.0)
                except RemotePairingCompletedError:
                    # Expected: iOS closes the control channel right after saving the new pair record
                    pass
                rp_paired = True
            finally:
                with suppress(Exception):
                    await asyncio.wait_for(rp.close(), timeout=2.0)
        except InvalidServiceError:
            # iOS < 17 does not need RemotePairing
            rp_paired = True
        except Exception as exc:
            rp_err = str(exc)

        if udid and udid in _load_rp_alt_irks():
            rp_paired = True

        if enabled and rp_paired:
            return {
                "ok": True,
                "wifi_enabled": True,
                "rp_paired": True,
                "message": (
                    f"已为 {name} 开启 Wi-Fi 同步并完成无线隧道密钥配对！"
                    "保持手机与电脑在同一 Wi-Fi 下，现在可以直接拔掉数据线，等待 3–6 秒即自动无线连接。"
                ),
            }
        if enabled and not rp_paired:
            return {
                "ok": False,
                "wifi_enabled": True,
                "rp_paired": False,
                "message": f"已开启 Wi-Fi 同步，但无线隧道密钥配对失败（{rp_err or '请解锁手机后重试'}）。",
            }
        return {
            "ok": False,
            "wifi_enabled": enabled,
            "rp_paired": rp_paired,
            "message": "未能确认开启 Wi-Fi 连接，请检查手机是否已解锁并重试。",
        }
    except Exception as exc:
        _, msg = classify_ios_error(exc)
        return {"ok": False, "message": f"开启 iPhone 无线连接失败：{msg}"}
    finally:
        with suppress(Exception):
            await asyncio.wait_for(ld.close(), timeout=1.5)


async def ensure_rsd_ddi_mounted(
    rsd: RemoteServiceDiscoveryService,
    on_status: Any = None,
) -> bool:
    """Verify com.apple.instruments.dtservicehub exists on RSD; if missing, auto-mount Personalized/Cryptex DDI.

    Returns True when a new DDI was mounted (caller should reopen RSD to refresh peer_info services).
    """
    services = (getattr(rsd, "peer_info", None) or {}).get("Services", {}) or {}
    if DvtProvider.RSD_SERVICE_NAME in services:
        return False

    # Distinguish Developer Mode OFF vs missing Developer Disk Image (DDI)
    has_dev = False
    try:
        has_dev = bool(rsd.has_developer_mode)
    except Exception:
        has_dev = True
    if has_dev:
        try:
            dev_ok = bool(await asyncio.wait_for(rsd.get_developer_mode_status(), timeout=3.5))
            if not dev_ok:
                raise DeveloperModeIsNotEnabledError()
        except DeveloperModeIsNotEnabledError:
            raise
        except Exception:
            pass

    if callable(on_status):
        on_status("首次使用此 iPhone，正在自动下载并挂载 iOS 开发者镜像（仅首次需要，约 10–30 秒）…")
    try:
        await asyncio.wait_for(auto_mount(rsd), timeout=95.0)
        return True
    except AlreadyMountedError:
        return False
    except DeveloperModeIsNotEnabledError:
        raise
    except Exception as exc:
        raise DdiMountError(
            f"自动下载/挂载 iOS 开发者镜像失败（首次使用新 iPhone 需联网访问 GitHub 与 Apple 签名服务器，请检查网络或代理后重试）：{exc}"
        ) from exc


class UniversalIosTunnel:
    """Root-free userspace RSD tunnel supporting USB (CoreDeviceProxy), LAN Wi-Fi (RemotePairing), and legacy iOS < 17."""

    def __init__(self, serial: str | None = None) -> None:
        self.serial = serial or None
        self._usb_tunnel: UserspaceRsdTunnel | None = None
        self._wifi_stack: AsyncExitStack | None = None
        self._wifi_watcher: asyncio.Task[None] | None = None
        self.legacy_lockdown: Any = None
        self.rsd: RemoteServiceDiscoveryService | None = None
        self.transport: str = "none"  # "usb" | "wifi" | "usb_legacy"

    async def _has_usb_device(self) -> bool:
        try:
            devs = await asyncio.wait_for(usbmux.list_devices(), timeout=1.5)
        except Exception:
            return False
        usb_devs = [d for d in devs if getattr(d, "is_usb", True)]
        if not usb_devs:
            return False
        if not self.serial:
            return True
        return any(str(getattr(d, "serial", "")) == self.serial for d in usb_devs)

    async def _precheck_usb_lockdown(self) -> tuple[str, Any | None]:
        """Validate pairing & Developer Mode over USB before opening a tunnel.

        Returns (ios_version, legacy_lockdown_if_ios_lt_17_else_None).
        """
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=self.serial, autopair=False),
            timeout=6.0,
        )
        try:
            if not getattr(ld, "paired", False):
                raise NotPairedError()
            vals = getattr(ld, "all_values", {}) or {}
            ios_ver = str(vals.get("ProductVersion") or getattr(ld, "product_version", "") or "")
            has_dev = False
            try:
                has_dev = bool(ld.has_developer_mode)
            except Exception:
                has_dev = False
            if has_dev:
                try:
                    dev_ok = bool(await asyncio.wait_for(ld.get_developer_mode_status(), timeout=3.0))
                    if not dev_ok:
                        raise DeveloperModeIsNotEnabledError()
                except (DeveloperModeIsNotEnabledError, PasswordRequiredError, PasscodeRequiredError):
                    raise
                except Exception:
                    pass
            major, _minor = _parse_ios_version(ios_ver)
            if 0 < major < 17:
                # Keep lockdown open for direct legacy DtSimulateLocation on iOS 15/16
                return ios_ver, ld
        except BaseException:
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)
            raise
        with suppress(Exception):
            await asyncio.wait_for(ld.close(), timeout=1.5)
        return ios_ver, None

    async def aopen(self, on_status: Any = None) -> RemoteServiceDiscoveryService | None:
        if self.rsd is not None:
            return self.rsd
        if self.legacy_lockdown is not None:
            return None

        # 1. Prefer USB if physically connected
        if await self._has_usb_device():
            ios_ver, legacy_ld = await self._precheck_usb_lockdown()
            if legacy_ld is not None:
                if callable(on_status):
                    on_status("检测到 iOS 16 及以下系统，正在检查开发者镜像…")
                try:
                    await asyncio.wait_for(auto_mount(legacy_ld), timeout=75.0)
                except AlreadyMountedError:
                    pass
                except DeveloperModeIsNotEnabledError:
                    with suppress(Exception):
                        await asyncio.wait_for(legacy_ld.close(), timeout=1.5)
                    raise
                except Exception as exc:
                    with suppress(Exception):
                        await asyncio.wait_for(legacy_ld.close(), timeout=1.5)
                    raise DdiMountError(
                        f"自动挂载 iOS {ios_ver} 开发者镜像失败（请确认电脑网络可访问 GitHub）：{exc}"
                    ) from exc
                self.legacy_lockdown = legacy_ld
                self.transport = "usb_legacy"
                return None

            usb = UserspaceRsdTunnel(serial=self.serial, autopair=False, remotepairing_fallback=True)
            try:
                rsd = await usb.aopen()
                self._usb_tunnel = usb
                self.rsd = rsd
                self.transport = "usb"
                return rsd
            except UserspaceTunnelUnavailableError as exc:
                with suppress(Exception):
                    await usb.aclose()
                major, minor = _parse_ios_version(ios_ver)
                if major == 17 and minor < 4:
                    # Try Wi-Fi RemotePairing if already paired; otherwise explain clearly
                    alt_irks = _load_rp_alt_irks()
                    if not alt_irks or (self.serial and self.serial not in alt_irks):
                        raise Ios17EarlyTunnelError(
                            f"当前 iPhone 为 iOS {ios_ver}（17.0–17.3），USB 免管理员隧道需 iOS 17.4+。"
                            "请点击右上角「无线」完成一次无线密钥配对后使用，或将系统升级至 iOS 17.4 及以上。"
                        ) from exc
            except (ConnectionFailedToUsbmuxdError, NoDeviceConnectedError, DeviceNotFoundError):
                with suppress(Exception):
                    await usb.aclose()
            except BaseException:
                with suppress(Exception):
                    await usb.aclose()
                raise

        # 2. Pure LAN Wi-Fi userspace tunnel via RemotePairing (no usbmuxd, no root!)
        return await self._open_wifi_tunnel()

    async def _open_wifi_tunnel(self) -> RemoteServiceDiscoveryService:
        alt_irks = _load_rp_alt_irks()
        if not alt_irks or (self.serial and self.serial not in alt_irks):
            raise WifiRemotePairingRequiredError(
                "尚未完成 iPhone 无线隧道密钥配对：请短暂插线一次，点击「无线」→「一键开启 iPhone 无线连接」即可免线使用"
            )

        svcs = await asyncio.wait_for(
            get_remote_pairing_tunnel_services(bonjour_timeout=4.5, udid=self.serial),
            timeout=12.0,
        )
        if not svcs:
            raise NoDeviceConnectedError(
                "未在局域网发现已配对的 iPhone，请确认手机与电脑在同一 Wi-Fi 且屏幕已唤醒"
            )

        # Prefer IPv4 addresses first when available (often cleaner across local firewalls/VPN TUNs), then IPv6
        svcs.sort(key=lambda s: 0 if (s.hostname and ":" not in str(s.hostname)) else 1)

        async with _lifecycle_lock():
            last_exc: Exception | None = None
            for idx, provider in enumerate(svcs):
                stack = AsyncExitStack()
                tunnel_service.USE_USERSPACE_TUNNEL = True
                try:
                    stack.push_async_callback(provider.close)
                    try:
                        tunnel_result = await stack.enter_async_context(provider.start_tcp_tunnel())
                    except InvalidServiceError:
                        # Older iOS 17.0-17.3 fallback
                        tunnel_result = await stack.enter_async_context(provider.start_quic_tunnel())

                    tun = cast(UserspaceTun, tunnel_result.client.tun)
                    tun.set_peer(tunnel_result.address)
                    dial_plane = await stack.enter_async_context(
                        UserspaceDialPlane(tun, tunnel_result.address)
                    )
                    rsd = RemoteServiceDiscoveryService(
                        (tunnel_result.address, tunnel_result.port),
                        open_connection=dial_plane.dial,
                        auxiliary_metadata=tunnel_result.auxiliary_metadata,
                    )
                    stack.push_async_callback(rsd.close)
                    await asyncio.wait_for(rsd.connect(), timeout=10.0)

                    # Close remaining unused providers
                    for extra in svcs[idx + 1 :]:
                        with suppress(Exception):
                            await extra.close()

                    self._wifi_stack = stack
                    self.rsd = rsd
                    self.transport = "wifi"
                    self._wifi_watcher = asyncio.create_task(
                        self._watch_wifi_closed(tunnel_result.client),
                        name=f"wifi-userspace-watcher-{tunnel_result.address}",
                    )
                    return rsd
                except Exception as exc:
                    last_exc = exc
                    with suppress(Exception):
                        await stack.aclose()
                    tunnel_service.USE_USERSPACE_TUNNEL = False

            if last_exc is not None:
                raise last_exc
            raise NoDeviceConnectedError("无法建立局域网 Wi-Fi 无线隧道")

    async def _watch_wifi_closed(self, client: Any) -> None:
        with suppress(Exception):
            await client.wait_closed()
        if self._wifi_stack is None:
            return
        with suppress(Exception):
            await self.aclose()

    async def aclose(self) -> None:
        self.rsd = None
        if self.legacy_lockdown is not None:
            ld, self.legacy_lockdown = self.legacy_lockdown, None
            with suppress(Exception):
                await asyncio.wait_for(ld.close(), timeout=1.5)
        if self._usb_tunnel is not None:
            usb, self._usb_tunnel = self._usb_tunnel, None
            with suppress(Exception):
                await usb.aclose()
        if self._wifi_stack is not None:
            async with _lifecycle_lock():
                stack, self._wifi_stack = self._wifi_stack, None
                watcher, self._wifi_watcher = self._wifi_watcher, None
                if watcher is not None and watcher is not asyncio.current_task():
                    watcher.cancel()
                tunnel_service.USE_USERSPACE_TUNNEL = False
                if stack is not None:
                    with suppress(Exception):
                        await stack.aclose()


async def clear_location_once(serial: str | None = None) -> bool:
    """One-shot clear over USB (iOS 17+ or legacy < 17) or Wi-Fi RemotePairing."""
    tunnel = UniversalIosTunnel(serial=serial or None)
    rsd = await asyncio.wait_for(tunnel.aopen(), timeout=20.0)
    try:
        if tunnel.legacy_lockdown is not None:
            await asyncio.wait_for(DtSimulateLocation(tunnel.legacy_lockdown).clear(), timeout=6.0)
            return True
        assert rsd is not None
        async with DvtProvider(rsd) as dvt, LocationSimulation(dvt) as sim:
            await asyncio.wait_for(sim.clear(), timeout=6.0)
            return True
    finally:
        await asyncio.wait_for(tunnel.aclose(), timeout=4.0)


class BridgeState:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.mode = "idle"  # "idle" | "active" | "clearing"
        self.quit_requested = False
        self.desired: tuple[float, float] | None = None
        self.serial: str | None = None
        self.dirty = False
        self.wake = asyncio.Event()

    def handle_command(self, cmd: dict[str, Any]) -> None:
        action = cmd.get("cmd")
        if "serial" in cmd and cmd["serial"]:
            self.serial = str(cmd["serial"])
        if action == "set":
            lat = float(cmd["lat"])
            lon = float(cmd["lon"])
            self.desired = (lat, lon)
            self.dirty = True
            self.mode = "active"
            self.wake.set()
        elif action == "clear":
            self.mode = "clearing"
            self.wake.set()
        elif action == "quit":
            self.quit_requested = True
            self.wake.set()


def start_stdin_reader(state: BridgeState) -> None:
    def reader() -> None:
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    cmd = json.loads(line)
                except ValueError:
                    continue
                state.loop.call_soon_threadsafe(state.handle_command, cmd)
        finally:
            state.loop.call_soon_threadsafe(state.handle_command, {"cmd": "quit"})

    threading.Thread(target=reader, daemon=True, name="ios-worker-stdin").start()


async def wait_woken(state: BridgeState, timeout: float | None = None) -> None:
    if state.wake.is_set():
        state.wake.clear()
        return
    try:
        if timeout is None:
            await state.wake.wait()
        else:
            await asyncio.wait_for(state.wake.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        pass
    finally:
        state.wake.clear()


async def run_bridge() -> None:
    loop = asyncio.get_running_loop()
    state = BridgeState(loop)
    start_stdin_reader(state)
    emit({"event": "ready"})

    def _emit_connecting(msg: str) -> None:
        emit({"event": "phase", "phase": "connecting", "detail": msg})

    while not state.quit_requested:
        if state.mode == "idle":
            await wait_woken(state)
            continue

        if state.mode == "clearing":
            ok = False
            detail = ""
            try:
                ok = await clear_location_once(state.serial)
            except Exception as exc:
                _, detail = classify_ios_error(exc)
            state.mode = "idle"
            emit({"event": "cleared", "ok": ok, "detail": detail})
            continue

        # state.mode == "active"
        emit({"event": "phase", "phase": "connecting", "detail": "正在建立 iOS 开发者定位隧道…"})
        tunnel = UniversalIosTunnel(serial=state.serial or None)
        try:
            rsd = await asyncio.wait_for(tunnel.aopen(on_status=_emit_connecting), timeout=100.0)
        except Exception as exc:
            if state.mode == "active" and not state.quit_requested:
                code, detail = classify_ios_error(exc)
                emit({"event": "phase", "phase": "retrying", "detail": detail, "error_code": code})
                await wait_woken(state, timeout=2.8)
            continue

        try:
            # Legacy iOS < 17.0 path (direct USB lockdown)
            if tunnel.legacy_lockdown is not None:
                legacy_sim = DtSimulateLocation(tunnel.legacy_lockdown)
                while state.mode == "active" and not state.quit_requested:
                    target = state.desired
                    if target is not None:
                        state.dirty = False
                        await asyncio.wait_for(legacy_sim.set(target[0], target[1]), timeout=6.0)
                        emit({"event": "sent", "lat": target[0], "lon": target[1], "transport": tunnel.transport})
                    if state.dirty or state.mode != "active" or state.quit_requested:
                        continue
                    await wait_woken(state, timeout=4.5)

                if state.mode == "clearing":
                    ok = False
                    detail = ""
                    try:
                        await asyncio.wait_for(legacy_sim.clear(), timeout=6.0)
                        ok = True
                    except Exception as exc:
                        _, detail = classify_ios_error(exc)
                    state.mode = "idle"
                    emit({"event": "cleared", "ok": ok, "detail": detail})
                continue

            assert rsd is not None
            # Brand-new iPhones (e.g. iPhone 15 Pro) need Personalized/Cryptex DDI mounted before DvtProvider works!
            mounted_now = await ensure_rsd_ddi_mounted(rsd, on_status=_emit_connecting)
            if mounted_now:
                _emit_connecting("开发者镜像已挂载，正在刷新 iOS 开发者通道…")
                await asyncio.wait_for(tunnel.aclose(), timeout=4.0)
                await asyncio.sleep(0.6)
                rsd = await asyncio.wait_for(tunnel.aopen(on_status=_emit_connecting), timeout=20.0)
                assert rsd is not None

            async with DvtProvider(rsd) as dvt, LocationSimulation(dvt) as sim:
                while state.mode == "active" and not state.quit_requested:
                    target = state.desired
                    if target is not None:
                        state.dirty = False
                        await asyncio.wait_for(sim.set(target[0], target[1]), timeout=6.0)
                        emit({"event": "sent", "lat": target[0], "lon": target[1], "transport": tunnel.transport})
                    if state.dirty or state.mode != "active" or state.quit_requested:
                        continue
                    await wait_woken(state, timeout=4.5)

                if state.mode == "clearing":
                    ok = False
                    detail = ""
                    try:
                        await asyncio.wait_for(sim.clear(), timeout=6.0)
                        ok = True
                    except Exception as exc:
                        _, detail = classify_ios_error(exc)
                    state.mode = "idle"
                    emit({"event": "cleared", "ok": ok, "detail": detail})
        except Exception as exc:
            if state.mode == "active" and not state.quit_requested:
                code, detail = classify_ios_error(exc)
                emit({"event": "phase", "phase": "retrying", "detail": detail, "error_code": code})
                await wait_woken(state, timeout=2.8)
        finally:
            with suppress(Exception):
                await asyncio.wait_for(tunnel.aclose(), timeout=4.0)


def _extract_serial(args: list[str]) -> str | None:
    for arg in args:
        if arg.startswith("--serial="):
            return arg.split("=", 1)[1].strip() or None
    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    serial = _extract_serial(args)
    if "--probe-once" in args:
        info = asyncio.run(probe_usbmux_device(preferred_serial=serial))
        emit(info)
        return 0
    if "--pair-ios" in args:
        res = asyncio.run(pair_ios_device(serial))
        emit(res)
        return 0 if res.get("ok") else 1
    if "--reveal-dev-mode" in args:
        res = asyncio.run(reveal_ios_developer_mode(serial))
        emit(res)
        return 0 if res.get("ok") else 1
    if "--enable-wifi" in args:
        res = asyncio.run(enable_ios_wifi(serial))
        emit(res)
        return 0 if res.get("ok") else 1
    if "--clear-once" in args:
        ok = False
        try:
            ok = asyncio.run(clear_location_once(serial))
        except Exception:
            ok = False
        emit({"event": "cleared", "ok": ok})
        return 0 if ok else 1
    try:
        asyncio.run(run_bridge())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
