"""Files and folders: list, find, create, rename, move, copy, open, and delete to the Recycle Bin.

Only inside the folders in config/allowlists.yaml (never the blocked ones). Every change goes through a plan step
that resolves what you said ("report.pdf in downloads") to the exact path, so the safety gateway checks the real
path and any approval is bound to it. Deleting always asks first and goes to the Recycle Bin, never straight out.
Opening a program or script file asks first too.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from pathlib import Path

from ..safety import Tier
from .base import CallPlan, ToolError, registry

PIN = {"type": "string"}
RUNNABLE = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".scr", ".com",
            ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw"}
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_SCAN = 20000                      # entries looked at when searching by name


def _norm(p: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(p)))).replace("\\", "/")


def allowed(ctx, path: str | os.PathLike) -> bool:
    """Same rule as the safety gateway: inside an allowed folder and not inside a blocked one."""
    al = ctx.cfg.allowlists or {}
    p = _norm(path)
    if any(p == b or p.startswith(b + "/") for b in map(_norm, al.get("blocked_paths", []))):
        return False
    return any(p == a or p.startswith(a + "/") for a in map(_norm, al.get("folders", [])))


def roots(ctx) -> list[Path]:
    return [Path(os.path.expanduser(f)) for f in (ctx.cfg.allowlists or {}).get("folders", [])]


def known_folders(ctx) -> dict[str, Path]:
    out = {k.lower(): Path(os.path.expanduser(v)) for k, v in ((ctx.cfg.aliases or {}).get("folders") or {}).items()}
    for r in roots(ctx):
        out.setdefault(r.name.lower(), r)
    return out


def _clean(s: str) -> str:
    s = s.strip().strip("\"'“”‘’").strip()
    s = re.sub(r"^(?:the|my)\s+", "", s, flags=re.I)
    return re.sub(r"\s+(?:folder|directory)$", "", s, flags=re.I).strip()


def folder_path(ctx, spoken: str, default: str = "desktop") -> Path:
    """'downloads', 'my documents folder', 'projects/vyasa', or a full path, to an allowed folder."""
    s = _clean(spoken or default)
    kf = known_folders(ctx)
    if s.lower() in kf:
        p = kf[s.lower()]
    else:
        parts = re.split(r"[\\/]", s, maxsplit=1)
        if parts[0].lower() in kf and len(parts) == 2:
            p = kf[parts[0].lower()] / parts[1]
        else:
            p = Path(os.path.expanduser(s))
            if not p.is_absolute():
                hits = [h for h in _search(ctx, s, dirs=True) if h.is_dir()]
                if len(hits) == 1:
                    p = hits[0]
                elif len(hits) > 1:
                    raise ToolError(f"There are {len(hits)} folders called {s}. Say which one, like downloads/{s}.")
                else:
                    raise ToolError(f"I can't find a folder called {s}.")
    if not allowed(ctx, p):
        raise ToolError("That folder is outside the ones I'm allowed to touch.")
    return p


def file_path(ctx, spoken: str, where: str = "") -> Path:
    """'report.pdf', 'report.pdf in downloads', 'downloads/report.pdf' or a full path, to one existing item."""
    s = _clean(spoken)
    m = re.match(r"^(.+?)\s+(?:in|from|on)\s+(?:the\s+|my\s+)?(.+)$", s, re.I)
    if m and not where and _clean(m.group(2)).lower() in known_folders(ctx):
        s, where = m.group(1), m.group(2)
    if where:
        base = folder_path(ctx, where)
        p = base / s
        if not p.exists():
            hits = [h for h in base.iterdir() if h.name.lower() == s.lower() or h.stem.lower() == s.lower()]
            if len(hits) != 1:
                raise ToolError(f"I can't find {s} in {base.name}.")
            p = hits[0]
    else:
        p = Path(os.path.expanduser(s))
        parts = re.split(r"[\\/]", s, maxsplit=1)
        if not p.is_absolute() and len(parts) == 2 and parts[0].lower() in known_folders(ctx):
            p = known_folders(ctx)[parts[0].lower()] / parts[1]
        elif not p.is_absolute():
            hits = _search(ctx, s)
            if not hits:
                raise ToolError(f"I can't find anything called {s}.")
            exact = [h for h in hits if h.name.lower() == s.lower()] or hits
            if len(exact) > 1:
                where_list = ", ".join(sorted({h.parent.name for h in exact[:4]}))
                raise ToolError(f"There's more than one {s} ({where_list}). Say which folder.")
            p = exact[0]
    if not p.exists():
        raise ToolError(f"I can't find {p.name}.")
    if not allowed(ctx, p):
        raise ToolError("That's outside the folders I'm allowed to touch.")
    return p


def _search(ctx, name: str, dirs: bool = False, limit: int = 8) -> list[Path]:
    """Names that match (exact first, then 'contains'), inside the allowed folders, skipping hidden and build folders."""
    want = name.lower()
    exact, partial, seen = [], [], 0
    skip = {"node_modules", ".git", ".venv", "venv", "__pycache__", "appdata", "$recycle.bin"}
    for root in roots(ctx):
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in skip]
            for n in (dirnames if dirs else dirnames + filenames):
                seen += 1
                ln = n.lower()
                if ln == want or Path(ln).stem == want:
                    exact.append(Path(dirpath) / n)
                elif want in ln and len(partial) < limit:
                    partial.append(Path(dirpath) / n)
            if seen > MAX_SCAN or len(exact) >= limit:
                break
    return (exact + partial)[:limit]


def protected(ctx, p: Path) -> bool:
    """Folders that are never deleted, moved or renamed whole: every allowed folder, every named folder
    (downloads, documents, desktop, projects, ...), your home folder, and anything above them."""
    n = _norm(p)
    keep = {_norm(r) for r in roots(ctx)} | {_norm(f) for f in known_folders(ctx).values()} | {_norm(Path.home())}
    return any(n == k or k.startswith(n + "/") for k in keep)


def _count(p: Path) -> int:
    if p.is_file():
        return 1
    n = 0
    for _, _, files in os.walk(p):
        n += len(files)
        if n > 100000:
            break
    return n


def _size(p: Path) -> str:
    b = p.stat().st_size if p.is_file() else 0
    for unit in ("bytes", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}" if unit == "bytes" else f"{b:.1f} {unit}"
        b /= 1024
    return ""


def _what(p: Path) -> str:
    if p.is_dir():
        n = _count(p)
        return f"the folder {p.name} ({n} file{'s' if n != 1 else ''})"
    return f"{p.name} ({_size(p)})"


def _bulk(ctx, p: Path) -> bool:
    return p.is_dir() and _count(p) > int((ctx.cfg.allowlists or {}).get("bulk_file_limit", 10))


def _same(pin: str, p: Path) -> None:
    """The approval was for this exact item; refuse if it changed in between."""
    if pin and pin != _fingerprint(p):
        raise ToolError("That file changed since you approved it, so I left it alone.")


def _fingerprint(p: Path) -> str:
    try:
        st = p.stat()
        return f"{_norm(p)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        return f"{_norm(p)}|missing"


# ---------- read ----------
async def _plan_list(ctx, folder: str) -> CallPlan:
    p = folder_path(ctx, folder)
    return CallPlan(Tier.READ, f"List {p.name}", "", {"folder": str(p)})


@registry.tool("list_folder", "List what's in a folder such as downloads or desktop", Tier.READ,
               params={"folder": {"type": "string"}, "_pin": PIN}, required=["folder"], group="files", plan=_plan_list)
def list_folder(ctx, folder: str, _pin: str = "") -> dict:
    p = folder_path(ctx, folder)
    if not p.is_dir():
        raise ToolError(f"{p.name} isn't a folder.")
    items = sorted((i for i in p.iterdir() if not i.name.startswith(".")), key=lambda i: i.stat().st_mtime, reverse=True)
    if not items:
        return {"ok": True, "say": f"{p.name} is empty."}
    names = ", ".join(i.name for i in items[:4])
    return {"ok": True, "say": f"{p.name} has {len(items)} item{'s' if len(items) != 1 else ''}. Newest: {names}.",
            "data": {"folder": str(p), "items": [i.name for i in items[:50]]}}


@registry.tool("find_file", "Find a file or folder by name in your allowed folders", Tier.READ,
               params={"name": {"type": "string"}}, required=["name"], group="files", timeout_s=30)
def find_file(ctx, name: str) -> dict:
    hits = _search(ctx, _clean(name))
    if not hits:
        return {"ok": True, "say": f"I couldn't find anything called {_clean(name)}."}
    top = hits[0]
    more = f" and {len(hits) - 1} more" if len(hits) > 1 else ""
    return {"ok": True, "say": f"Found {top.name} in {top.parent.name}{more}.",
            "data": {"matches": [str(h) for h in hits]}}


# ---------- create / rename / move / copy ----------
async def _plan_create(ctx, name: str, folder: str = "desktop") -> CallPlan:
    base = folder_path(ctx, folder)
    n = _clean(name)
    if not n or _BAD_NAME.search(n) or n in (".", ".."):
        raise ToolError("That name has characters Windows doesn't allow in a folder name.")
    if (base / n).exists():
        raise ToolError(f"There's already something called {n} in {base.name}.")
    return CallPlan(Tier.REVERSIBLE, f"Create the folder {n} in {base.name}", "", {"folder": str(base)})


@registry.tool("create_folder", "Create a new folder", Tier.REVERSIBLE,
               params={"name": {"type": "string"}, "folder": {"type": "string"}, "_pin": PIN}, required=["name"],
               group="files", plan=_plan_create)
def create_folder(ctx, name: str, folder: str = "desktop", _pin: str = "") -> dict:
    base = folder_path(ctx, folder)
    p = base / _clean(name)
    p.mkdir(parents=False, exist_ok=False)
    return {"ok": True, "say": f"Made a folder called {p.name} in {base.name}.", "verified": p.is_dir()}


async def _plan_rename(ctx, path: str, new_name: str) -> CallPlan:
    p = file_path(ctx, path)
    if protected(ctx, p):
        raise ToolError(f"I won't rename the {p.name} folder itself.")
    n = _clean(new_name)
    if p.is_file() and not Path(n).suffix and p.suffix:
        n += p.suffix                                    # "rename report.pdf to final" keeps .pdf
    if not n or _BAD_NAME.search(n):
        raise ToolError("That name has characters Windows doesn't allow.")
    if (p.parent / n).exists():
        raise ToolError(f"There's already something called {n} there.")
    tier = Tier.RISKY if _bulk(ctx, p) else Tier.REVERSIBLE
    return CallPlan(tier, f"Rename {_what(p)} to {n}", _fingerprint(p), {"path": str(p), "new_name": n})


@registry.tool("rename_file", "Rename a file or folder", Tier.REVERSIBLE,
               params={"path": {"type": "string"}, "new_name": {"type": "string"}, "_pin": PIN},
               required=["path", "new_name"], group="files", plan=_plan_rename)
def rename_file(ctx, path: str, new_name: str, _pin: str = "") -> dict:
    p = file_path(ctx, path)
    if protected(ctx, p):
        raise ToolError(f"I won't rename the {p.name} folder itself.")
    _same(_pin, p)
    dst = p.parent / _clean(new_name)
    if dst.exists():
        raise ToolError(f"There's already something called {dst.name} there.")
    p.rename(dst)
    return {"ok": True, "say": f"Renamed it to {dst.name}.", "verified": dst.exists() and not p.exists()}


def _plan_transfer(verb: str):
    async def plan(ctx, path: str, folder: str) -> CallPlan:
        p = file_path(ctx, path)
        if verb == "Move" and protected(ctx, p):
            raise ToolError(f"I won't move the {p.name} folder itself.")
        dst_dir = folder_path(ctx, folder, default="")
        if not dst_dir.is_dir():
            raise ToolError(f"{dst_dir.name} isn't a folder.")
        if (dst_dir / p.name).exists():
            raise ToolError(f"{dst_dir.name} already has something called {p.name}.")
        if p.is_dir() and _norm(dst_dir).startswith(_norm(p) + "/"):
            raise ToolError("I can't put a folder inside itself.")
        tier = Tier.RISKY if _bulk(ctx, p) else Tier.REVERSIBLE
        return CallPlan(tier, f"{verb} {_what(p)} from {p.parent.name} to {dst_dir.name}", _fingerprint(p),
                        {"path": str(p), "folder": str(dst_dir)})
    return plan


@registry.tool("move_file", "Move a file or folder into another folder", Tier.REVERSIBLE,
               params={"path": {"type": "string"}, "folder": {"type": "string"}, "_pin": PIN},
               required=["path", "folder"], group="files", plan=_plan_transfer("Move"), timeout_s=120)
def move_file(ctx, path: str, folder: str, _pin: str = "") -> dict:
    p, dst_dir = file_path(ctx, path), folder_path(ctx, folder)
    if protected(ctx, p):
        raise ToolError(f"I won't move the {p.name} folder itself.")
    _same(_pin, p)
    dst = dst_dir / p.name
    if dst.exists():
        raise ToolError(f"{dst_dir.name} already has something called {p.name}.")
    shutil.move(str(p), str(dst))
    return {"ok": True, "say": f"Moved {p.name} to {dst_dir.name}.", "verified": dst.exists() and not p.exists()}


@registry.tool("copy_file", "Copy a file or folder into another folder", Tier.REVERSIBLE,
               params={"path": {"type": "string"}, "folder": {"type": "string"}, "_pin": PIN},
               required=["path", "folder"], group="files", plan=_plan_transfer("Copy"), timeout_s=180)
def copy_file(ctx, path: str, folder: str, _pin: str = "") -> dict:
    p, dst_dir = file_path(ctx, path), folder_path(ctx, folder)
    _same(_pin, p)
    dst = dst_dir / p.name
    if dst.exists():
        raise ToolError(f"{dst_dir.name} already has something called {p.name}.")
    (shutil.copytree if p.is_dir() else shutil.copy2)(str(p), str(dst))
    return {"ok": True, "say": f"Copied {p.name} to {dst_dir.name}.", "verified": dst.exists()}


# ---------- delete (Recycle Bin) and open ----------
async def _plan_delete(ctx, path: str) -> CallPlan:
    p = file_path(ctx, path)
    if protected(ctx, p):
        raise ToolError(f"I won't delete the whole {p.name} folder.")
    return CallPlan(Tier.RISKY, f"Move {_what(p)} from {p.parent.name} to the Recycle Bin", _fingerprint(p),
                    {"path": str(p)})


@registry.tool("delete_file", "Move a file or folder to the Recycle Bin", Tier.RISKY,
               params={"path": {"type": "string"}, "_pin": PIN}, required=["path"], group="files",
               plan=_plan_delete, timeout_s=120)
def delete_file(ctx, path: str, _pin: str = "") -> dict:
    p = file_path(ctx, path)
    if protected(ctx, p):
        raise ToolError(f"I won't delete the whole {p.name} folder.")
    _same(_pin, p)
    try:
        from send2trash import send2trash
    except ImportError as e:
        raise ToolError("Deleting needs the send2trash package: pip install send2trash") from e
    send2trash(str(p))
    return {"ok": True, "say": f"{p.name} is in the Recycle Bin. You can restore it from there.", "verified": not p.exists()}


async def _plan_open(ctx, path: str) -> CallPlan:
    p = file_path(ctx, path)
    if p.is_file() and p.suffix.lower() in RUNNABLE:
        return CallPlan(Tier.RISKY, f"Open {p.name}, which is a program or script and will run", _fingerprint(p),
                        {"path": str(p)})
    return CallPlan(Tier.REVERSIBLE, f"Open {p.name}", _fingerprint(p), {"path": str(p)})


@registry.tool("open_file", "Open a file or folder with its usual app", Tier.REVERSIBLE,
               params={"path": {"type": "string"}, "_pin": PIN}, required=["path"], group="files", plan=_plan_open)
def open_file(ctx, path: str, _pin: str = "") -> dict:
    p = file_path(ctx, path)
    _same(_pin, p)
    if sys.platform == "win32":
        os.startfile(str(p))                             # noqa: S606 - opens with its associated app, no shell
    else:
        import subprocess
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "say": f"Opening {p.name}."}


# ---------- write (the island's Old / New file sheet) ----------
TEXT_TYPES = {".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".log", ".ini", ".toml", ".html", ".css", ".xml"}
MAX_WRITE = 20000                     # characters; a note or a list, not a dump
WRITE_MODES = ("create", "replace", "append")


def _name_from(about: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", about.lower())[:5]
    return ("-".join(words) or "note") + ".txt"


async def _generate(ctx, about: str) -> str:
    """Writes the text with the local 3B model, in the plan step, so the approval shows the exact words."""
    llm = getattr(ctx, "llm", None)
    if llm is None:
        raise ToolError("I need the language model to write that, and it isn't running. Tell me the exact text instead.")
    msgs = [{"role": "system", "content": "You write short plain-text notes and lists for a file. Output only the "
                                          "file's text: no preamble, no code fences, no closing remarks."},
            {"role": "user", "content": f"Write: {about}"}]
    text = await llm.chat(ctx.cfg.get("llm.agent_model", "qwen-3b"), msgs, temperature=0.4, max_tokens=500)
    text = re.sub(r"^```\w*\n?|```$", "", (text or "").strip()).strip()
    if not text:
        raise ToolError("The model didn't write anything. Try again, or tell me the exact text.")
    return text + "\n"


def _target(ctx, name: str, folder: str) -> Path:
    s = _clean(name)
    m = re.match(r"^(.+?)\s+(?:in|on|into)\s+(?:the\s+|my\s+)?(.+)$", s, re.I)
    if m and _clean(m.group(2)).lower() in known_folders(ctx):
        s, folder = m.group(1), m.group(2)
    p = Path(os.path.expanduser(s))
    if not p.is_absolute():
        parts = re.split(r"[\\/]", s, maxsplit=1)
        p = known_folders(ctx)[parts[0].lower()] / parts[1] if len(parts) == 2 and parts[0].lower() in known_folders(ctx) \
            else folder_path(ctx, folder or "documents") / s
    if not p.suffix:
        p = p.with_suffix(".txt")
    return p


async def _plan_write(ctx, name: str = "", content: str = "", about: str = "", folder: str = "documents",
                      mode: str = "create", open: bool = False, path: str = "") -> CallPlan:
    mode = mode if mode in WRITE_MODES else "create"
    name = name or path
    if not name and not about:
        raise ToolError("What should the file be called, or what should I write?")
    p = _target(ctx, name or _name_from(about), folder)
    if p.suffix.lower() in RUNNABLE or p.suffix.lower() not in TEXT_TYPES:
        raise ToolError(f"I only write plain text files (like .txt or .md), not {p.suffix} files.")
    if _BAD_NAME.search(p.name):
        raise ToolError("That name has characters Windows doesn't allow.")
    if not allowed(ctx, p.parent):
        raise ToolError("That folder is outside the ones I'm allowed to touch.")
    if not p.parent.is_dir():
        raise ToolError(f"There's no folder {p.parent.name} to put it in.")
    exists = p.exists()
    if exists and not p.is_file():
        raise ToolError(f"{p.name} is a folder, not a file.")
    if exists and mode == "create":
        mode = "replace"
    if not exists and mode == "append":
        mode = "create"
    text = content if content.strip() else await _generate(ctx, about)
    if len(text) > MAX_WRITE:
        raise ToolError("That's longer than I write in one go. Ask for a shorter file.")
    lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    verb = {"create": "Write a new file", "replace": "Replace the text of", "append": "Add to"}[mode]
    shown = f"{p.name} in {p.parent.name}"
    preview = f"{verb} {shown} ({lines} line{'s' if lines != 1 else ''})" if mode == "create" \
        else f"{verb} {shown} ({lines} new line{'s' if lines != 1 else ''})"
    tier = Tier.REVERSIBLE if mode == "create" else Tier.RISKY      # changing an existing file shows Old / New first
    return CallPlan(tier, preview + (" and open it" if open else ""), _fingerprint(p),
                    {"path": str(p), "name": p.name, "folder": str(p.parent), "about": "", "content": text,
                     "mode": mode, "open": bool(open)})


def preview_change(path: str, content: str, mode: str, limit: int = 12000) -> dict:
    """Old and New text for the island's file sheet."""
    p = Path(path)
    old = ""
    if p.is_file():
        try:
            old = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            old = ""
    new = old + ("" if not old or old.endswith("\n") else "\n") + content if mode == "append" else content
    return {"path": str(p), "name": p.name, "folder": p.parent.name, "mode": mode, "exists": p.is_file(),
            "old": old[:limit], "new": new[:limit], "cut": len(old) > limit or len(new) > limit}


@registry.tool("write_file", "Write a text file or note (new, replace or add to it) in an allowed folder; "
               "give the exact text, or say what to write about and Vyasa writes it", Tier.REVERSIBLE,
               params={"name": {"type": "string"}, "content": {"type": "string"}, "about": {"type": "string"},
                       "folder": {"type": "string"}, "mode": {"type": "string", "enum": list(WRITE_MODES)},
                       "open": {"type": "boolean"}, "path": {"type": "string"}, "_pin": PIN},
               group="files", plan=_plan_write, timeout_s=30)
def write_file(ctx, name: str = "", content: str = "", about: str = "", folder: str = "documents",
               mode: str = "create", open: bool = False, path: str = "", _pin: str = "") -> dict:
    p = Path(path) if path else _target(ctx, name, folder)
    if not allowed(ctx, p.parent):
        raise ToolError("That folder is outside the ones I'm allowed to touch.")
    if _pin and not _pin.endswith("|missing"):
        _same(_pin, p)                                           # the file changed since you approved it
    if mode == "create" and p.exists():
        raise ToolError(f"{p.name} appeared while I was waiting, so I didn't overwrite it.")
    if p.exists() and mode in ("replace", "append"):            # keep the old text, so a change can be undone
        backups = ctx.cfg.data_dir / "file-backups"
        backups.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, backups / f"{int(time.time())}-{p.name}")
    want = preview_change(str(p), content, mode, limit=MAX_WRITE * 4)["new"]
    p.write_text(want, encoding="utf-8")
    ok = p.read_text(encoding="utf-8") == want
    if open and ok:
        if sys.platform == "win32":
            os.startfile(str(p))                                 # noqa: S606 - opens in its usual app (Notepad)
    done = {"create": "Wrote", "replace": "Updated", "append": "Added to"}[mode]
    return {"ok": ok, "say": f"{done} {p.name} in {p.parent.name}." + (" It's open." if open and ok else ""),
            "verified": ok}
