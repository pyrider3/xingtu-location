"""Persistent asyncio worker for low-latency GPS updates and cross-platform usbmux probing."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from typing import Any

from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import ConnectionFailedToUsbmuxdError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation


def emit(payload: dict[str, Any]) -> None:
    if sys.stdout is None:
        return
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def probe_usbmux_device() -> dict[str, Any]:
    """Probe connected iPhone via usbmuxd without requiring external libimobiledevice binaries."""
    try:
        devices = await asyncio.wait_for(usbmux.list_devices(), timeout=3.0)
    except ConnectionFailedToUsbmuxdError:
        return {"connected": False, "name": "", "driver_missing": sys.platform == "win32"}
    except Exception:
        return {"connected": False, "name": "", "driver_missing": False}

    usb_devices = [d for d in devices if getattr(d, "is_usb", True)]
    target = usb_devices[0] if usb_devices else (devices[0] if devices else None)
    if target is None:
        return {"connected": False, "name": "", "driver_missing": False}

    name = ""
    try:
        ld = await asyncio.wait_for(
            create_using_usbmux(serial=target.serial, autopair=False),
            timeout=2.5,
        )
        try:
            val = await asyncio.wait_for(ld.get_value(key="DeviceName"), timeout=2.0)
            if isinstance(val, str):
                name = val.strip()
        finally:
            await ld.close()
    except Exception:
        pass
    return {"connected": True, "name": name or "iPhone", "driver_missing": False}


async def clear_location_once() -> bool:
    """One-shot clear for frozen fallback calls."""
    tunnel = UserspaceRsdTunnel()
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
        self.dirty = False
        self.wake = asyncio.Event()

    def handle_command(self, cmd: dict[str, Any]) -> None:
        action = cmd.get("cmd")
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
                ok = await clear_location_once()
            except Exception as exc:
                detail = str(exc)
            state.mode = "idle"
            emit({"event": "cleared", "ok": ok, "detail": detail})
            continue

        # state.mode == "active"
        emit({"event": "phase", "phase": "connecting"})
        tunnel = UserspaceRsdTunnel()
        try:
            rsd = await asyncio.wait_for(tunnel.aopen(), timeout=15.0)
        except Exception as exc:
            if state.mode == "active" and not state.quit_requested:
                emit({"event": "phase", "phase": "retrying", "detail": str(exc)})
                await wait_woken(state, timeout=2.5)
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
                        detail = str(exc)
                    state.mode = "idle"
                    emit({"event": "cleared", "ok": ok, "detail": detail})
        except Exception as exc:
            if state.mode == "active" and not state.quit_requested:
                emit({"event": "phase", "phase": "retrying", "detail": str(exc)})
                await wait_woken(state, timeout=2.5)
        finally:
            try:
                await asyncio.wait_for(tunnel.aclose(), timeout=4.0)
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--probe-once" in args:
        info = asyncio.run(probe_usbmux_device())
        emit(info)
        return 0
    if "--clear-once" in args:
        ok = False
        try:
            ok = asyncio.run(clear_location_once())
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
