"""System tools: time, status, volume, media keys, brightness, lock, shutdown."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys

import psutil

from ..safety import Tier
from .base import ToolError, registry

WINDOWS = sys.platform == "win32"


def _need_windows() -> None:
    if not WINDOWS:
        raise ToolError("That only works on Windows.")


@registry.tool("get_time", "Tell the current time and date", Tier.READ, group="system")
def get_time(ctx) -> dict:
    now = dt.datetime.now()
    return {"ok": True, "say": f"It's {now.strftime('%I:%M %p').lstrip('0')}, {now.strftime('%A %d %B')}."}


@registry.tool("system_status", "Report CPU, memory, battery and the heaviest app", Tier.READ,
               group="system")
def system_status(ctx) -> dict:
    cpu = round(psutil.cpu_percent(interval=0.4))
    mem = round(psutil.virtual_memory().percent)
    parts = [f"CPU is at {cpu} percent and memory at {mem} percent."]
    try:
        top = max(psutil.process_iter(["name", "memory_info"]),
                  key=lambda p: p.info["memory_info"].rss if p.info.get("memory_info") else 0)
        name = (top.info.get("name") or "").replace(".exe", "")
        if name:
            parts.append(f"{name} is using the most memory.")
    except (ValueError, psutil.Error):
        pass
    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    data = {"cpu": cpu, "memory": mem}
    if bat is not None:
        data["battery"] = round(bat.percent)
        plug = "charging" if bat.power_plugged else "on battery"
        parts.insert(1, f"Battery {round(bat.percent)} percent, {plug}.")
    return {"ok": True, "say": " ".join(parts[:2]), "data": data}


# ---------- volume (pycaw) ----------
def _endpoint():
    _need_windows()
    try:
        import comtypes
        comtypes.CoInitialize()
        from pycaw.pycaw import AudioUtilities
        speakers = AudioUtilities.GetSpeakers()
        if hasattr(speakers, "EndpointVolume"):          # newer pycaw
            return speakers.EndpointVolume
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioEndpointVolume
        iface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(iface, POINTER(IAudioEndpointVolume))
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"I couldn't reach the audio device ({e.__class__.__name__}).") from e


def _get_volume() -> int:
    return round(_endpoint().GetMasterVolumeLevelScalar() * 100)


def _set_volume(level: int) -> int:
    level = max(0, min(100, int(level)))
    ep = _endpoint()
    ep.SetMute(0, None)
    ep.SetMasterVolumeLevelScalar(level / 100, None)
    return level


def _verify_volume(ctx, args, result) -> bool:
    """Post-action check: read the volume back instead of assuming the call worked."""
    want = (result.get("data") or {}).get("level")
    return want is None or abs(_get_volume() - want) <= 1


@registry.tool("set_volume", "Set the speaker volume to a level from 0 to 100", Tier.REVERSIBLE,
               params={"level": {"type": "integer", "description": "0-100"}}, required=["level"],
               group="system", verify=_verify_volume)
def set_volume(ctx, level: int) -> dict:
    v = _set_volume(level)
    return {"ok": True, "say": f"Volume at {v}.", "data": {"level": v}}


@registry.tool("change_volume", "Turn the volume up or down by a step", Tier.REVERSIBLE,
               params={"delta": {"type": "integer", "description": "e.g. 10 or -10"}},
               required=["delta"], group="system", verify=_verify_volume)
def change_volume(ctx, delta: int) -> dict:
    v = _set_volume(_get_volume() + delta)
    return {"ok": True, "say": f"Volume at {v}.", "data": {"level": v}}


@registry.tool("mute", "Mute or unmute the speakers", Tier.REVERSIBLE,
               params={"on": {"type": "boolean"}}, required=["on"], group="system")
def mute(ctx, on: bool) -> dict:
    _endpoint().SetMute(1 if on else 0, None)
    return {"ok": True, "say": "Muted." if on else "Sound is back on."}


# ---------- media keys ----------
_VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


@registry.tool("media_key", "Press a media key: play_pause, next, previous or stop", Tier.REVERSIBLE,
               params={"key": {"type": "string", "enum": list(_VK)}}, required=["key"], group="system")
def media_key(ctx, key: str) -> dict:
    _need_windows()
    if key not in _VK:
        raise ToolError("I only know play, pause, next and previous.")
    import ctypes
    user32 = ctypes.windll.user32
    user32.keybd_event(_VK[key], 0, 0, 0)
    user32.keybd_event(_VK[key], 0, 2, 0)          # key up
    return {"ok": True, "say": {"play_pause": "Done.", "next": "Next track.",
                                "previous": "Previous track.", "stop": "Stopped."}[key]}


@registry.tool("set_brightness", "Set screen brightness from 0 to 100", Tier.REVERSIBLE,
               params={"level": {"type": "integer"}}, required=["level"], group="system")
def set_brightness(ctx, level: int) -> dict:
    level = max(0, min(100, level))
    try:
        import screen_brightness_control as sbc
        sbc.set_brightness(level)
    except Exception as e:
        raise ToolError("This screen doesn't let me change its brightness.") from e
    return {"ok": True, "say": f"Brightness at {level}."}


@registry.tool("lock_pc", "Lock the computer", Tier.REVERSIBLE, group="system")
def lock_pc(ctx) -> dict:
    _need_windows()
    import ctypes
    ctypes.windll.user32.LockWorkStation()
    return {"ok": True, "say": "Locked."}


def _mins(args: dict) -> str:
    m = int(args.get("minutes") or 0)
    return "now" if m == 0 else f"in {m} minute{'s' if m != 1 else ''}"


@registry.tool("shutdown", "Shut down the computer, optionally after some minutes", Tier.RISKY,
               params={"minutes": {"type": "integer"}},
               confirm=lambda a: f"Shut down the computer {_mins(a)}", group="system")
def shutdown(ctx, minutes: int = 0) -> dict:
    _need_windows()
    subprocess.run(["shutdown", "/s", "/t", str(max(0, minutes) * 60)], check=False)
    return {"ok": True, "say": f"Shutting down {_mins({'minutes': minutes})}. Say cancel shutdown to stop it."}


@registry.tool("restart", "Restart the computer", Tier.RISKY,
               confirm=lambda a: "Restart the computer now", group="system")
def restart(ctx) -> dict:
    _need_windows()
    subprocess.run(["shutdown", "/r", "/t", "5"], check=False)
    return {"ok": True, "say": "Restarting in five seconds."}


@registry.tool("cancel_shutdown", "Cancel a scheduled shutdown or restart", Tier.REVERSIBLE,
               group="system")
def cancel_shutdown(ctx) -> dict:
    _need_windows()
    r = subprocess.run(["shutdown", "/a"], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        return {"ok": True, "say": "There was no shutdown scheduled."}
    return {"ok": True, "say": "Shutdown cancelled."}


@registry.tool("sleep_pc", "Put the computer to sleep", Tier.RISKY,
               confirm=lambda a: "Put the computer to sleep", group="system")
def sleep_pc(ctx) -> dict:
    _need_windows()
    subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    return {"ok": True, "say": "Going to sleep."}
