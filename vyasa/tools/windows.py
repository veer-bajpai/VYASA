"""Windows settings and window control.

Settings Vyasa can change itself: dark mode (your user's registry, no admin), Wi-Fi and Bluetooth on or off
(Windows' own radio API, the same switch as the quick-settings panel). Everything else opens the exact Settings
page, so you flip it yourself: night light, display scaling, default sound device and so on. Windows has no safe
public switch for those, and Vyasa doesn't edit system files or need admin rights.

Windows: minimize, maximize, restore, snap left or right, move to the next screen, show the desktop, and
force-close a frozen app (asks first; system processes and Vyasa itself are never touched).
"""
from __future__ import annotations

import asyncio
import sys

import psutil

from ..safety import Tier
from .apps import PROTECTED, _matching_processes, clean_name, display_name
from .base import CallPlan, ToolError, registry

WINDOWS = sys.platform == "win32"
PIN = {"type": "string"}

SETTINGS_PAGES = {
    "wifi": "ms-settings:network-wifi", "wi-fi": "ms-settings:network-wifi", "network": "ms-settings:network-status",
    "bluetooth": "ms-settings:bluetooth", "airplane mode": "ms-settings:network-airplanemode",
    "display": "ms-settings:display", "scaling": "ms-settings:display", "resolution": "ms-settings:display",
    "night light": "ms-settings:nightlight", "brightness": "ms-settings:display",
    "sound": "ms-settings:sound", "audio": "ms-settings:sound", "microphone": "ms-settings:sound",
    "notifications": "ms-settings:notifications", "focus": "ms-settings:quiethours",
    "battery": "ms-settings:batterysaver", "power": "ms-settings:powersleep", "sleep": "ms-settings:powersleep",
    "apps": "ms-settings:appsfeatures", "default apps": "ms-settings:defaultapps", "startup": "ms-settings:startupapps",
    "updates": "ms-settings:windowsupdate", "windows update": "ms-settings:windowsupdate",
    "background": "ms-settings:personalization-background", "personalization": "ms-settings:personalization",
    "colors": "ms-settings:personalization-colors", "themes": "ms-settings:themes", "taskbar": "ms-settings:taskbar",
    "mouse": "ms-settings:mousetouchpad", "touchpad": "ms-settings:devices-touchpad", "keyboard": "ms-settings:typing",
    "printers": "ms-settings:printers", "storage": "ms-settings:storagesense", "privacy": "ms-settings:privacy",
    "camera": "ms-settings:privacy-webcam", "location": "ms-settings:privacy-location", "about": "ms-settings:about",
    "language": "ms-settings:regionlanguage", "time": "ms-settings:dateandtime", "accounts": "ms-settings:yourinfo",
}


def _need_windows() -> None:
    if not WINDOWS:
        raise ToolError("That works on Windows only.")


def _start(uri: str) -> None:
    import os
    os.startfile(uri)                                        # noqa: S606 - a fixed ms-settings: address from the list above


# ---------- settings ----------
@registry.tool("open_settings", "Open a Windows Settings page such as wifi, bluetooth, display, night light or sound",
               Tier.REVERSIBLE, params={"page": {"type": "string"}}, required=["page"], group="system")
def open_settings(ctx, page: str) -> dict:
    key = clean_name(page).replace(" settings", "").strip()
    uri = SETTINGS_PAGES.get(key) or next((v for k, v in SETTINGS_PAGES.items() if k in key), None)
    if uri is None:
        raise ToolError(f"I don't know a Settings page for {key}.")
    _need_windows()
    _start(uri)
    return {"ok": True, "say": f"Opened {key} settings."}


@registry.tool("set_dark_mode", "Turn Windows dark mode on or off", Tier.REVERSIBLE,
               params={"on": {"type": "boolean"}}, required=["on"], group="system")
def set_dark_mode(ctx, on: bool) -> dict:
    _need_windows()
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 0 if on else 1)
        now = winreg.QueryValueEx(k, "AppsUseLightTheme")[0]
    return {"ok": True, "say": f"Dark mode is {'on' if on else 'off'}.", "verified": now == (0 if on else 1)}


async def _radio(kind: str, on: bool) -> bool | None:
    """Flip Wi-Fi or Bluetooth with Windows' radio API. None = the API isn't available here."""
    try:
        from winrt.windows.devices.radios import Radio, RadioAccessStatus, RadioKind, RadioState
    except ImportError:
        return None
    if await Radio.request_access_async() != RadioAccessStatus.ALLOWED:
        raise ToolError("Windows didn't let me change radios. Check Settings, Privacy, Radios.")
    want = RadioKind.WI_FI if kind == "wifi" else RadioKind.BLUETOOTH
    radios = [r for r in await Radio.get_radios_async() if r.kind == want]
    if not radios:
        raise ToolError(f"This PC doesn't have {'Wi-Fi' if kind == 'wifi' else 'Bluetooth'}.")
    ok = True
    for r in radios:
        res = await r.set_state_async(RadioState.ON if on else RadioState.OFF)
        ok = ok and res == RadioAccessStatus.ALLOWED
    return ok


@registry.tool("set_wireless", "Turn Wi-Fi or Bluetooth on or off", Tier.REVERSIBLE,
               params={"radio": {"type": "string", "enum": ["wifi", "bluetooth"]}, "on": {"type": "boolean"}, "_pin": PIN},
               required=["radio", "on"], group="system", plan=lambda ctx, radio, on: _plan_wireless(radio, on))
async def set_wireless(ctx, radio: str, on: bool, _pin: str = "") -> dict:
    _need_windows()
    kind = "wifi" if radio.lower().replace("-", "") in ("wifi", "wlan", "wireless") else "bluetooth"
    label = "Wi-Fi" if kind == "wifi" else "Bluetooth"
    done = await _radio(kind, on)
    if done is None:                                        # no radio API package: open the page instead
        _start(SETTINGS_PAGES[kind])
        return {"ok": True, "say": f"I opened the {label} settings for you to switch it {'on' if on else 'off'}. "
                                   f"To let me do it myself: pip install winrt-runtime winrt-Windows.Devices.Radios"}
    return {"ok": done, "say": f"{label} is {'on' if on else 'off'}." if done else f"Windows didn't switch {label}."}


async def _plan_wireless(radio: str, on) -> CallPlan:
    on = on if isinstance(on, bool) else str(on).lower() in ("true", "1", "on", "yes")
    wifi = radio.lower().replace("-", "") in ("wifi", "wlan", "wireless")
    if wifi and not on:                                     # you'd be offline: ask first
        return CallPlan(Tier.RISKY, "Turn off Wi-Fi; you'll be offline until it's back on")
    return CallPlan(Tier.REVERSIBLE, f"Turn {'Wi-Fi' if wifi else 'Bluetooth'} {'on' if on else 'off'}")


# ---------- windows ----------
def _user32():
    import ctypes
    return ctypes.windll.user32


def _keys(*vks: int) -> None:
    u = _user32()
    for vk in vks:
        u.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        u.keybd_event(vk, 0, 2, 0)                          # KEYEVENTF_KEYUP


WIN, SHIFT, LEFT, RIGHT, UP, D = 0x5B, 0x10, 0x25, 0x27, 0x26, 0x44
ACTIONS = {"minimize", "maximize", "restore", "snap_left", "snap_right", "next_screen", "show_desktop"}


@registry.tool("window", "Minimize, maximize, restore, snap left or right, or move the window to the next screen",
               Tier.REVERSIBLE, params={"action": {"type": "string", "enum": sorted(ACTIONS)}, "app": {"type": "string"}},
               required=["action"], group="computer")
async def window(ctx, action: str, app: str = "") -> dict:
    a = action.lower().replace(" ", "_").replace("-", "_")
    a = {"min": "minimize", "max": "maximize", "left": "snap_left", "right": "snap_right", "desktop": "show_desktop",
         "other_screen": "next_screen", "next_monitor": "next_screen"}.get(a, a)
    if a not in ACTIONS:
        raise ToolError(f"I can minimize, maximize, restore, snap left or right, or move a window, not {action}.")
    _need_windows()
    if app and a != "show_desktop":
        comp = getattr(ctx, "computer", None)
        if comp is None:
            raise ToolError("Picking a window needs computer control.")
        from ..computer.model import ControlError
        try:
            await comp.focus(app)
        except ControlError as e:
            raise ToolError(str(e)) from e
    u = _user32()
    hwnd = u.GetForegroundWindow()
    if a == "show_desktop":
        _keys(WIN, D)
        return {"ok": True, "say": "Here's your desktop."}
    if not hwnd:
        raise ToolError("There's no window in front to change.")
    if a in ("minimize", "maximize", "restore"):
        u.ShowWindow(hwnd, {"minimize": 6, "maximize": 3, "restore": 9}[a])
        await asyncio.sleep(0.15)
        ok = bool(u.IsIconic(hwnd)) if a == "minimize" else bool(u.IsZoomed(hwnd)) if a == "maximize" else \
            not u.IsIconic(hwnd) and not u.IsZoomed(hwnd)
        return {"ok": True, "say": {"minimize": "Minimized it.", "maximize": "Maximized it.", "restore": "Restored it."}[a],
                "verified": ok}
    _keys(*{"snap_left": (WIN, LEFT), "snap_right": (WIN, RIGHT), "next_screen": (WIN, SHIFT, RIGHT)}[a])
    return {"ok": True, "say": {"snap_left": "Snapped it to the left.", "snap_right": "Snapped it to the right.",
                                "next_screen": "Moved it to the next screen."}[a]}


async def _plan_end(ctx, name: str) -> CallPlan:
    n = clean_name(name)
    if n.replace(" ", "") + ".exe" in PROTECTED or n in PROTECTED:
        raise ToolError(f"I won't force-close {n}: Windows or Vyasa needs it.")
    procs = _matching_processes(ctx, name)
    if not procs:
        raise ToolError(f"{display_name(n)} isn't running.")
    pids = ",".join(sorted(str(p.pid) for p in procs))
    return CallPlan(Tier.RISKY, f"Force-close {display_name(n)} ({len(procs)} process{'es' if len(procs) != 1 else ''}); "
                                f"anything unsaved there is lost", pids)


@registry.tool("end_app", "Force-close a frozen app that won't close normally", Tier.RISKY,
               params={"name": {"type": "string"}, "_pin": PIN}, required=["name"], group="apps", plan=_plan_end)
def end_app(ctx, name: str, _pin: str = "") -> dict:
    procs = _matching_processes(ctx, name)
    if _pin:                                                 # only the processes you approved, not new ones
        approved = set(_pin.split(","))
        procs = [p for p in procs if str(p.pid) in approved]
    if not procs:
        return {"ok": True, "say": f"{display_name(clean_name(name))} already closed."}
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=3)
    label = display_name(clean_name(name))
    return {"ok": not alive, "say": f"Force-closed {label}." if not alive else f"{label} is still running.",
            "verified": not alive}
