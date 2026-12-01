"""Persistent asyncio worker for iOS GPS simulation, probing, pairing, and Developer Mode reveal."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from typing import Any

from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import (
    AmfiError,
    ConnectionFailedToUsbmuxdError,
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
)
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
from pymobiledevice3.services.amfi import AmfiService
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation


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


def classify_ios_error(exc: BaseException | str) -> tuple[str, str]:
    """Translate raw pymobiledevice3 exceptions into (error_code, Chinese hint)."""
    if isinstance(exc, ConnectionFailedToUsbmuxdError):
        return (
            "driver_missing",
            "未检测到 Apple USB 驱动服务，请先在 Microsoft Store 安装 Apple Devices 或 iTunes",
        )
    if isinstance(exc, (NoDeviceConnectedError, DeviceNotFoundError)):
        return ("disconnected", "未检测到 iPhone，请检查数据线是否支持传输数据")
    if isinstance(exc, (PasswordRequiredError, PasscodeRequiredError)):
        return ("device_locked", "请先解锁 iPhone（输入锁屏密码）后再试")
    if isinstance(exc, (NotPairedError, NotTrustedError, PairingDialogResponsePendingError, UserDeniedPairingError)):
        return ("needs_trust", "请在 iPhone 屏幕弹窗中点击「信任此电脑」并输入锁屏密码")
    if isinstance(exc, DeveloperModeIsNotEnabledError):
        return (
            "dev_mode_off",
            "iPhone 尚未开启「开发者模式」：请先点击「一键显示开发者模式」，再前往 设置 → 隐私与安全性 → 开发者模式 开启并重启",
        )

    raw = str(exc) or type(exc).__name__
    low = raw.lower()
    if "developer mode" in low or "developermode" in low or isinstance(exc, InvalidServiceError):
        return (
            "dev_mode_off",
            "iPhone 尚未开启「开发者模式」：请点击「一键显示开发者模式」并按新手引导开启后重启手机",
        )
    if "password" in low or "passcode" in low or "locked" in low:
        return ("device_locked", "请先解锁 iPhone 屏幕并输入锁屏密码")
    if "trust" in low or "pair" in low or "invalidhostid" in low:
        return ("needs_trust", "请在 iPhone 弹窗中点击「信任此电脑」并输入锁屏密码")
    if "usbmux" in low:
        return (
            "driver_missing",
            "Apple USB 服务未运行，请安装并打开 Apple Devices 或 iTunes",
        )
    if "personalized" in low or "developer disk" in low or "ddi" in low:
        return ("ddi_error", "挂载 iOS 开发者镜像失败，请确认电脑网络通畅且手机已开启开发者模式")
    return ("ios_error", raw)


async def probe_usbmux_device() -> dict[str, Any]:
    """Probe connected iPhone via usbmuxd, including pairing & Developer Mode diagnostics."""
    base: dict[str, Any] = {
        "connected": False,
        "platform": "ios",
        "connection_type": "usb",
        "wifi_enabled": None,
        "serial": "",
        "name": "",
        "ios_version": "",
        "driver_missing": False,
        "paired": False,
        "needs_trust": False,
        "has_dev_mode": False,
        "dev_mode_enabled": None,
        "status_code": "disconnected",
        "hint": "请用数据线连接 iPhone 并解锁屏幕",
    }
    try:
        devices = await asyncio.wait_for(usbmux.list_devices(), timeout=3.0)
    except ConnectionFailedToUsbmuxdError:
        base["driver_missing"] = sys.platform == "win32"
        base["status_code"] = "driver_missing" if sys.platform == "win32" else "usbmux_down"
        base["hint"] = (
            "请安装 Microsoft Store 版 Apple Devices 或 iTunes（安卓无需此驱动）"
            if sys.platform == "win32"
            else "请确认系统 usbmuxd 服务正在运行"
        )
        return base
    except Exception:
        return base

    usb_devices = [d for d in devices if getattr(d, "is_usb", True)]
    net_devices = [d for d in devices if not getattr(d, "is_usb", True)]
    target = usb_devices[0] if usb_devices else (net_devices[0] if net_devices else None)
    if target is None:
        return base

    is_usb = bool(getattr(target, "is_usb", True))
    conn_type = "usb" if is_usb else "wifi"
    serial = str(getattr(target, "serial", "") or "")
    base["connected"] = True
    base["connection_type"] = conn_type
    base["serial"] = serial
    base["name"] = "iPhone"

    try:
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=serial, autopair=False),
            timeout=3.0,
        )
    except Exception as exc:
        code, hint = classify_ios_error(exc)
        base["status_code"] = code if code in ("needs_trust", "device_locked", "dev_mode_off") else "needs_trust"
        base["needs_trust"] = base["status_code"] in ("needs_trust", "device_locked")
        base["hint"] = hint
        return base

    try:
        all_vals = getattr(ld, "all_values", {}) or {}
        name = all_vals.get("DeviceName")
        version = all_vals.get("ProductVersion")
        if not isinstance(name, str) or not name.strip():
            try:
                val = await asyncio.wait_for(ld.get_value(key="DeviceName"), timeout=1.5)
                if isinstance(val, str):
                    name = val
            except Exception:
                pass
        if isinstance(name, str) and name.strip():
            base["name"] = name.strip()
        if isinstance(version, str) and version.strip():
            base["ios_version"] = version.strip()

        paired = bool(getattr(ld, "paired", False))
        base["paired"] = paired
        if not paired:
            base["needs_trust"] = True
            base["status_code"] = "needs_trust"
            base["hint"] = "请解锁 iPhone 并在弹窗点击「信任此电脑」，或点下方触发配对"
            return base

        has_dev_mode = False
        try:
            has_dev_mode = bool(ld.has_developer_mode)
        except Exception:
            if base["ios_version"]:
                try:
                    has_dev_mode = int(base["ios_version"].split(".", 1)[0]) >= 16
                except ValueError:
                    pass
        base["has_dev_mode"] = has_dev_mode

        if has_dev_mode:
            try:
                dev_enabled = bool(await asyncio.wait_for(ld.get_developer_mode_status(), timeout=2.5))
                base["dev_mode_enabled"] = dev_enabled
                if not dev_enabled:
                    base["status_code"] = "dev_mode_off"
                    base["hint"] = "尚未开启开发者模式：点击下方按钮一键显示入口，再前往设置开启并重启"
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
        conn_lbl = "Wi-Fi 无线就绪" if base["connection_type"] == "wifi" else "USB 就绪"
        base["hint"] = f"{ver_tag}{conn_lbl} · 点击开始即可模拟"
        return base
    finally:
        try:
            await asyncio.wait_for(ld.close(), timeout=1.5)
        except Exception:
            pass


async def pair_ios_device(serial: str | None = None) -> dict[str, Any]:
    """Trigger the iOS 'Trust This Computer' pairing prompt and wait for confirmation."""
    try:
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=serial or None, autopair=True, pair_timeout=25.0),
            timeout=28.0,
        )
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "status_code": "needs_trust",
            "message": "等待信任超时：请先解锁 iPhone，重新插拔数据线并在弹窗点击「信任」",
        }
    except Exception as exc:
        code, msg = classify_ios_error(exc)
        return {"ok": False, "status_code": code, "message": msg}

    try:
        name = str((getattr(ld, "all_values", {}) or {}).get("DeviceName") or "iPhone")
        has_dev = False
        dev_enabled = True
        try:
            has_dev = bool(ld.has_developer_mode)
            if has_dev:
                dev_enabled = bool(await asyncio.wait_for(ld.get_developer_mode_status(), timeout=2.5))
        except Exception:
            pass
    finally:
        try:
            await asyncio.wait_for(ld.close(), timeout=1.5)
        except Exception:
            pass

    if has_dev and not dev_enabled:
        return {
            "ok": True,
            "paired": True,
            "dev_mode_enabled": False,
            "status_code": "dev_mode_off",
            "message": f"已信任 {name}！下一步请点击「一键显示开发者模式」并在手机设置中开启。",
        }
    return {
        "ok": True,
        "paired": True,
        "dev_mode_enabled": True,
        "status_code": "ready",
        "message": f"已成功信任 {name}，可以开始模拟定位或模拟跑步！",
    }


async def reveal_ios_developer_mode(serial: str | None = None) -> dict[str, Any]:
    """Use AMFI lockdown service to unhide Settings -> Privacy & Security -> Developer Mode on iOS 16+."""
    try:
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=serial or None, autopair=True, pair_timeout=20.0),
            timeout=23.0,
        )
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "status_code": "needs_trust",
            "message": "等待手机信任超时：请先解锁 iPhone 并点击「信任此电脑」，然后再点此按钮",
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
                        "message": "你的 iPhone 已经开启「开发者模式」，可以直接开始模拟定位或跑步！",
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
        try:
            await asyncio.wait_for(ld.close(), timeout=1.5)
        except Exception:
            pass


async def enable_ios_wifi(serial: str | None = None) -> dict[str, Any]:
    """Enable Wi-Fi lockdown sync on a USB-connected iPhone so it can be controlled wirelessly on LAN."""
    try:
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=serial or None, autopair=True, pair_timeout=20.0),
            timeout=23.0,
        )
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "message": "等待信任超时：请先用数据线连接并解锁 iPhone，点击信任后再开启无线连接。",
        }
    except Exception as exc:
        _, msg = classify_ios_error(exc)
        return {"ok": False, "message": msg}

    try:
        await asyncio.wait_for(ld.set_enable_wifi_connections(True), timeout=5.0)
        enabled = bool(await asyncio.wait_for(ld.get_enable_wifi_connections(), timeout=3.0))
        name = str((getattr(ld, "all_values", {}) or {}).get("DeviceName") or "iPhone")
        return {
            "ok": enabled,
            "wifi_enabled": enabled,
            "message": (
                f"已为 {name} 开启局域网 Wi-Fi 连接！保持手机与电脑在同一 Wi-Fi 下，"
                "拔掉数据线后等待 3–8 秒即可自动无线发现（首次无线连接需保持屏幕解锁）。"
                if enabled
                else "未能确认开启 Wi-Fi 连接，请检查手机是否已解锁并重试。"
            ),
        }
    except Exception as exc:
        _, msg = classify_ios_error(exc)
        return {"ok": False, "message": f"开启 iPhone 无线连接失败：{msg}"}
    finally:
        try:
            await asyncio.wait_for(ld.close(), timeout=1.5)
        except Exception:
            pass


async def clear_location_once(serial: str | None = None) -> bool:
    """One-shot clear for frozen fallback calls."""
    tunnel = UserspaceRsdTunnel(serial=serial or None)
    rsd = await asyncio.wait_for(tunnel.aopen(), timeout=12.0)
    try:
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
        emit({"event": "phase", "phase": "connecting"})
        tunnel = UserspaceRsdTunnel(serial=state.serial or None)
        try:
            rsd = await asyncio.wait_for(tunnel.aopen(), timeout=15.0)
        except Exception as exc:
            if state.mode == "active" and not state.quit_requested:
                code, detail = classify_ios_error(exc)
                emit({"event": "phase", "phase": "retrying", "detail": detail, "error_code": code})
                await wait_woken(state, timeout=2.8)
            continue

        try:
            async with DvtProvider(rsd) as dvt, LocationSimulation(dvt) as sim:
                while state.mode == "active" and not state.quit_requested:
                    target = state.desired
                    if target is not None:
                        state.dirty = False
                        await asyncio.wait_for(sim.set(target[0], target[1]), timeout=6.0)
                        emit({"event": "sent", "lat": target[0], "lon": target[1]})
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
            try:
                await asyncio.wait_for(tunnel.aclose(), timeout=4.0)
            except Exception:
                pass


def _extract_serial(args: list[str]) -> str | None:
    for arg in args:
        if arg.startswith("--serial="):
            return arg.split("=", 1)[1].strip() or None
    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    serial = _extract_serial(args)
    if "--probe-once" in args:
        info = asyncio.run(probe_usbmux_device())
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
