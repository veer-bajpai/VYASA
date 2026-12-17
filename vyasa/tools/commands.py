"""Allowlisted commands: run git, python, pip, npm or pytest (config/allowlists.yaml, shell_commands) in one of your
allowed project folders, after you confirm each one.

This is not a shell. The command is split into words and started directly (no cmd.exe, no PowerShell), so pipes,
redirects, chaining (&&, ;) and variables don't exist. Options that would run arbitrary code are refused
(python -c, git -c, npm exec, ...), and the output is redacted before it's shown, spoken or logged.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from ..safety import Tier
from ..safety.redact import redact_text
from .base import CallPlan, ToolError, registry
from .files import folder_path

PIN = {"type": "string"}
SHELL_CHARS = re.compile(r"[|&;<>`$%^\n\r]")
# options and sub-commands that would turn an allowed program into "run anything"
BLOCKED_ARGS = {"-c", "-e", "--eval", "--exec", "--upload-pack", "--receive-pack", "--config-env", "-x"}
BLOCKED_TEXT = re.compile(r"sshcommand|core\.pager|core\.editor|core\.hookspath|alias\.|credential\.helper|--ext-diff|"
                          r"filter\.[^.]+\.(?:clean|smudge)", re.I)
NPM_BLOCKED = {"exec", "x", "explore", "edit", "rebuild"}
PYTHON_MODULES = {"pip", "pytest", "unittest", "venv", "black", "ruff", "flake8", "mypy", "isort", "pylint", "build",
                  "vyasa"}
# your API keys and tokens are not passed to the command (GIT_CONFIG_KEY_0 and the like are git's own settings)
SECRET_ENV = re.compile(r"(?:^|_)(?:API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIALS?)(?:_|$)", re.I)
TIMEOUT_S = 300
OUTPUT_CHARS = 4000


def parse(ctx, command: str) -> list[str]:
    """The command as a word list, or ToolError saying plainly why it can't run."""
    cmd = command.strip()
    if not cmd:
        raise ToolError("Which command?")
    if SHELL_CHARS.search(cmd):
        raise ToolError("I only run one plain command, without pipes, redirects, chaining or variables.")
    try:
        argv = shlex.split(cmd, posix=True)
    except ValueError as e:
        raise ToolError("I couldn't read that command; check the quotes.") from e
    prog = Path(argv[0]).name.lower().removesuffix(".exe").removesuffix(".cmd")
    allowed = [str(c).lower() for c in (ctx.cfg.allowlists or {}).get("shell_commands", [])]
    if prog not in allowed:
        raise ToolError(f"I only run {', '.join(allowed)} commands, not {prog}.")
    if argv[0] != prog and ("/" in argv[0] or "\\" in argv[0]):
        raise ToolError("Say just the program name, like git or python, not a path to it.")
    for a in argv[1:]:
        if a.lower() in BLOCKED_ARGS or a.lower().startswith(("--exec=", "--upload-pack=", "-c=")) or BLOCKED_TEXT.search(a):
            raise ToolError(f"I don't run commands with {a}: it could run anything.")
    if prog == "python":
        rest = argv[1:]
        if not rest or rest[0] == "-":
            raise ToolError("Tell me which script or module to run, like python app.py.")
        if rest[0] == "-m":
            if len(rest) < 2 or rest[1].split(".")[0] not in PYTHON_MODULES:
                raise ToolError(f"With python -m I only run {', '.join(sorted(PYTHON_MODULES))}.")
        elif rest[0].startswith("-"):
            raise ToolError(f"I don't run python with {rest[0]}.")
        elif not rest[0].lower().endswith(".py"):
            raise ToolError("I run python scripts (.py files) or python -m with a known module.")
    if prog == "npm" and len(argv) > 1 and argv[1].lower() in NPM_BLOCKED:
        raise ToolError(f"I don't run npm {argv[1]}: it can run any package's code.")
    return [prog] + argv[1:]


def _folder(ctx, folder: str) -> Path:
    p = folder_path(ctx, folder or "projects", default="projects")
    if not p.is_dir():
        raise ToolError(f"{p.name} isn't a folder.")
    return p


async def _plan(ctx, command: str, folder: str = "") -> CallPlan:
    argv = parse(ctx, command)
    where = _folder(ctx, folder)
    line = " ".join(shlex.quote(a) for a in argv)
    return CallPlan(Tier.RISKY, f"Run “{line}” in {where.name}", f"{line}|{where}", {"command": line, "folder": str(where)})


@registry.tool("run_command", "Run an allowlisted command (git, python, pip, npm, pytest) in a project folder",
               Tier.RISKY, params={"command": {"type": "string"}, "folder": {"type": "string"}, "_pin": PIN},
               required=["command"], group="system", plan=_plan, timeout_s=TIMEOUT_S + 10)
async def run_command(ctx, command: str, folder: str = "", _pin: str = "") -> dict:
    argv, where = parse(ctx, command), _folder(ctx, folder)
    if _pin and _pin != f"{' '.join(shlex.quote(a) for a in argv)}|{where}":
        raise ToolError("The command changed after you approved it, so I didn't run it.")
    exe = _which(argv[0])
    env = {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}
    env["PYTHONIOENCODING"] = "utf-8"
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    def run() -> subprocess.CompletedProcess:
        return subprocess.run([exe] + argv[1:], cwd=str(where), env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=TIMEOUT_S, shell=False, creationflags=flags)
    try:
        r = await asyncio.get_running_loop().run_in_executor(None, run)
    except subprocess.TimeoutExpired:
        return {"ok": False, "say": f"{argv[0]} took longer than {TIMEOUT_S // 60} minutes, so I stopped it."}
    out = redact_text(((r.stdout or "") + (r.stderr or ""))[-OUTPUT_CHARS:])
    last = next((l.strip() for l in reversed(out.splitlines()) if l.strip()), "")
    if r.returncode == 0:
        say = f"Done, {argv[0]} finished." + (f" Last line: {last[:140]}" if last else "")
    else:
        say = f"{argv[0]} failed with code {r.returncode}." + (f" {last[:160]}" if last else "")
    return {"ok": r.returncode == 0, "say": say, "data": {"output": out, "code": r.returncode, "folder": str(where)}}


def _which(prog: str) -> str:
    import shutil
    found = shutil.which(prog)
    if found is None:
        raise ToolError(f"{prog} isn't installed or isn't on your PATH.")
    return found
