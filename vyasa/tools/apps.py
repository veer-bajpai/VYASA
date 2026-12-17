"""App, folder and web tools."""
from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
import urllib.parse
import webbrowser
from pathlib import Path

import psutil

from ..safety import Tier
from .base import ToolError, registry

WINDOWS = sys.platform == "win32"
_FILLER = re.compile(r"^(the|my|a)\s+|\s+(app|application|program|please)$")


def clean_name(name: str) -> str:
    n = name.lower().strip(" .,!?")
    for _ in range(2):
        n = _FILLER.sub("", n).strip()
    return n


def display_name(n: str) -> str:
    """'vs code' -> 'VS Code', 'chrome' -> 'Chrome'."""
    return " ".join(w.upper() if len(w) <= 2 else w.capitalize() for w in n.split())


def _apps(ctx) -> dict:
    return {k.lower(): v for k, v in (ctx.cfg.aliases.get("apps") or {}).items()}


def _start_menu_shortcuts() -> dict[str, Path]:
    roots = [Path(os.environ.get("ProgramData", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
             Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
    found: dict[str, Path] = {}
    for root in roots:
        if root.exists():
            for lnk in root.rglob("*.lnk"):
                found.setdefault(lnk.stem.lower(), lnk)
    return found


def find_shortcut(name: str, shortcuts: dict[str, Path]) -> Path | None:
    if name in shortcuts:
        return shortcuts[name]
    starts = [k for k in shortcuts if k.startswith(name)]
    if starts:
        return shortcuts[min(starts, key=len)]
    close = difflib.get_close_matches(name, list(shortcuts), n=1, cutoff=0.75)
    return shortcuts[close[0]] if close else None


def _launch(target: str) -> None:
    if not WINDOWS:
        raise ToolError("Opening apps only works on Windows.")
    if ":" in target or os.path.exists(target):
        os.startfile(target)  # type: ignore[attr-defined]  # URIs, files, shortcuts
    else:
        subprocess.Popen(["cmd", "/c", "start", "", target], shell=False,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


@registry.tool("open_app", "Open an app by name", Tier.REVERSIBLE,
               params={"name": {"type": "string"}}, required=["name"], group="apps")
def open_app(ctx, name: str) -> dict:
    n = clean_name(name)
    folders = {k.lower(): v for k, v in (ctx.cfg.aliases.get("folders") or {}).items()}
    if n in folders:
        return open_folder(ctx, n)
    apps = _apps(ctx)
    entry = apps.get(n)
    if entry is None:
        close = difflib.get_close_matches(n, list(apps), n=1, cutoff=0.8)
        entry = apps.get(close[0]) if close else None
    if entry is not None:
        _launch(entry["target"])
        return {"ok": True, "say": f"Opening {display_name(n)}, {{address}}."}
    lnk = find_shortcut(n, _start_menu_shortcuts()) if WINDOWS else None
    if lnk is None:
        raise ToolError(f"I couldn't find an app called {n}.")
    _launch(str(lnk))
    return {"ok": True, "say": f"Opening {lnk.stem}."}


# Never closed by voice, whatever was said.
PROTECTED = {"system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
             "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe",
             "sihost.exe", "ctfmon.exe", "conhost.exe", "taskhostw.exe", "runtimebroker.exe",
             "searchhost.exe", "startmenuexperiencehost.exe", "msmpeng.exe", "securityhealthservice.exe",
             "audiodg.exe", "spoolsv.exe", "python.exe", "pythonw.exe", "llama-server.exe",
             "llama-swap.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "cmd.exe"}


def _matching_processes(ctx, name: str) -> list[psutil.Process]:
    """Exact matches only: the alias's process name, or a process called exactly <name>.exe.
    Substring matching was removed after the audit found "close e" matched dozens of processes."""
    n = clean_name(name)
    if len(n) < 2:
        return []
    entry = _apps(ctx).get(n)
    wanted = {(entry or {}).get("process", "").lower()} - {""}
    if not wanted:
        bare = n.replace(" ", "")
        wanted = {bare + ".exe", bare}
    me = os.getpid()
    procs = []
    for p in psutil.process_iter(["name", "pid"]):
        pname = (p.info.get("name") or "").lower()
        if pname in wanted and pname not in PROTECTED and p.info.get("pid") != me:
            procs.append(p)
    return procs


def close_preview(ctx, name: str) -> str:
    procs = _matching_processes(ctx, name)
    label = display_name(clean_name(name))
    if not procs:
        raise ToolError(f"{label} isn't running, or it's a process I'm not allowed to close.")
    pname = procs[0].info.get("name", "")
    count = f"{len(procs)} {'window' if len(procs) == 1 else 'processes'}"
    return f"Close {label} ({pname}, {count}); unsaved work there may be lost"


@registry.tool("close_app", "Close an app by name (unsaved work may be lost)", Tier.RISKY,
               params={"name": {"type": "string"}}, required=["name"],
               confirm=lambda a: f"Close {clean_name(a.get('name', 'that app'))}; unsaved work there may be lost",
               preview=close_preview, group="apps")
def close_app(ctx, name: str) -> dict:
    procs = _matching_processes(ctx, name)
    if not procs:
        return {"ok": True, "say": f"{display_name(clean_name(name))} isn't running."}
    closed = 0
    for p in procs:
        try:
            p.terminate()
            closed += 1
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=3)
    if alive:                                   # post-action verification
        return {"ok": False, "say": f"{display_name(clean_name(name))} didn't close fully. "
                                    f"{len(alive)} process{'es' if len(alive) != 1 else ''} still running."}
    return {"ok": True, "say": f"Closed {display_name(clean_name(name))}."}


@registry.tool("open_folder", "Open a known folder such as downloads or documents", Tier.REVERSIBLE,
               params={"name": {"type": "string"}}, required=["name"], group="apps")
def open_folder(ctx, name: str) -> dict:
    n = clean_name(name).replace(" folder", "")
    folders = {k.lower(): v for k, v in (ctx.cfg.aliases.get("folders") or {}).items()}
    if n not in folders:
        raise ToolError(f"I don't know a folder called {n}.")
    path = Path(os.path.expanduser(folders[n]))
    if not path.exists():
        raise ToolError(f"The {n} folder doesn't exist on this PC.")
    _launch(str(path))
    return {"ok": True, "say": f"Opening {n}."}


@registry.tool("open_url", "Open a website address in the browser", Tier.REVERSIBLE,
               params={"url": {"type": "string"}}, required=["url"], group="web")
async def open_url(ctx, url: str) -> dict:
    u = url.strip().replace(" dot ", ".").replace(" ", "")
    if not re.match(r"^https?://", u):
        u = "https://" + u
    if not re.match(r"^https?://[\w.-]+\.[a-z]{2,}(/.*)?$", u, re.I):
        raise ToolError("That doesn't look like a web address.")
    host = urllib.parse.urlparse(u).netloc.removeprefix("www.")
    return await _open_web(ctx, u, f"Opening {host}.")


async def _open_web(ctx, url: str, say: str) -> dict:
    """Web pages open in Vyasa's own browser by default (computer.browser: vyasa), so a following "click …",
    "scroll down" or "read the page" acts on the same page. With computer.browser: default, or if Vyasa's browser
    can't start, your usual browser opens instead, which Vyasa can see but not click inside."""
    comp = getattr(ctx, "computer", None)
    if str(ctx.cfg.get("computer.browser", "vyasa")) == "vyasa" and comp is not None and comp.enabled:
        try:
            r = await comp.browser.open(url)
            return {"ok": True, "say": say.replace("Opening", "Opened").rstrip(".") + " in my browser.",
                    "verified": bool(r.get("url")), "data": r}
        except Exception as e:                              # Chromium missing, blocked, …: fall back, and say why
            webbrowser.open(url)
            return {"ok": True, "say": f"{say} My own browser didn't start ({str(e)[:80]}), so it's in your usual browser."}
    webbrowser.open(url)
    return {"ok": True, "say": say}


@registry.tool("web_search", "Search the web in the browser", Tier.REVERSIBLE,
               params={"query": {"type": "string"}}, required=["query"], group="web")
async def web_search(ctx, query: str) -> dict:
    return await _open_web(ctx, "https://www.google.com/search?q=" + urllib.parse.quote_plus(query), f"Searching for {query}.")
