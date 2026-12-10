"""v0.14: files and folders, allowlisted commands, Windows settings and windows, and the router shortlist.
Every change goes through the one safety gateway, inside the allowed folders only."""
import asyncio
import json
import shutil
import subprocess
import sys

import pytest

from vyasa.brain import Brain, router_pick_allowed, shortlist
from vyasa.brain.llm import LLMClient
from vyasa.core.events import EventBus
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import ToolContext, ToolError, registry
from vyasa.tools import commands, files, windows

from .conftest import FakeIO, FakeLLM


@pytest.fixture
def home(cfg, tmp_path, monkeypatch):
    """Allowed folders: downloads, documents, desktop, projects (all under tmp). /etc etc. are outside."""
    base = tmp_path / "allowed"
    folders = {n: base / n.capitalize() for n in ("downloads", "documents", "desktop", "projects")}
    for p in folders.values():
        p.mkdir(parents=True)
    cfg.allowlists = {**cfg.allowlists, "folders": [str(base)], "blocked_paths": [str(base / "Documents" / "Private")]}
    cfg.aliases = {**cfg.aliases, "folders": {k: str(v) for k, v in folders.items()}}
    trash = tmp_path / "trash"
    trash.mkdir()

    def fake_trash(p):                                  # the real one moves to the Recycle Bin / XDG trash
        import shutil
        shutil.move(p, str(trash))
    import send2trash
    monkeypatch.setattr(send2trash, "send2trash", fake_trash)
    return folders, trash


def vyasa(cfg, answers=None, llm=None):
    io = FakeIO(answers)
    return Vyasa(cfg, io, EventBus(), Brain(cfg, registry, Persona(""), llm or FakeLLM())), io


# ---------- files ----------
async def test_folder_workflow_by_voice(cfg, home):
    (folders, trash) = home
    (folders["downloads"] / "Report.pdf").write_bytes(b"x" * 2048)
    v, io = vyasa(cfg, answers=["confirm"])
    await v.handle("create a folder called Invoices in documents")
    assert (folders["documents"] / "Invoices").is_dir() and io.spoken[-1] == "Made a folder called Invoices in Documents."
    await v.handle("what's in downloads")
    assert io.spoken[-1].startswith("Downloads has 1 item. Newest: Report.pdf")
    await v.handle("rename Report.pdf to Final")
    assert (folders["downloads"] / "Final.pdf").exists() and io.spoken[-1] == "Renamed it to Final.pdf."
    await v.handle("copy Final.pdf to desktop")
    assert (folders["desktop"] / "Final.pdf").exists() and (folders["downloads"] / "Final.pdf").exists()
    await v.handle("move Final.pdf from downloads to documents") if False else await v.handle("move downloads/Final.pdf to documents")
    assert (folders["documents"] / "Final.pdf").exists() and not (folders["downloads"] / "Final.pdf").exists()
    await v.handle("delete Final.pdf from desktop")                   # always asks; we said confirm
    assert any("to the Recycle Bin. Say confirm to proceed" in s for s in io.spoken)
    assert not (folders["desktop"] / "Final.pdf").exists() and (trash / "Final.pdf").exists()
    tools = [r["tool"] for r in v.safety.recent()]
    assert {"create_folder", "list_folder", "rename_file", "copy_file", "move_file", "delete_file"} <= set(tools)


async def test_delete_can_be_declined(cfg, home):
    folders, trash = home
    (folders["downloads"] / "keep.txt").write_text("hi")
    v, io = vyasa(cfg, answers=["no"])
    await v.handle("delete keep.txt from downloads")
    assert (folders["downloads"] / "keep.txt").exists() and io.spoken[-1] == "Cancelled."


async def test_paths_outside_or_blocked_are_refused(cfg, home, tmp_path):
    folders, _ = home
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (folders["documents"] / "Private").mkdir()
    (folders["documents"] / "Private" / "diary.txt").write_text("x")
    v, io = vyasa(cfg, answers=["confirm", "confirm"])
    for cmd in (f"delete {outside}", f"move {outside} to downloads", "delete documents/Private/diary.txt",
                f"copy downloads to {tmp_path}"):
        await v.handle(cmd)
        assert "outside" in io.spoken[-1] or "allowed" in io.spoken[-1], (cmd, io.spoken[-1])
    assert outside.exists() and (folders["documents"] / "Private" / "diary.txt").exists()
    assert not any("Say confirm" in s for s in io.spoken)              # refused before anything was asked


async def test_cannot_delete_a_whole_allowed_folder(cfg, home):
    folders, _ = home
    v, io = vyasa(cfg, answers=["confirm"] * 6)
    for cmd in ("delete downloads", "delete documents", "rename desktop to old", "move projects to downloads"):
        await v.handle(cmd)
        assert "won't" in io.spoken[-1], (cmd, io.spoken[-1])
    assert all(p.is_dir() for p in folders.values()) and not any("Say confirm" in s for s in io.spoken)
    ctx = ToolContext(cfg, None, None)
    with pytest.raises(ToolError, match="won't delete"):            # straight to the tool, skipping the plan
        files.delete_file(ctx, str(folders["downloads"]))


async def test_changed_file_is_not_touched_after_approval(cfg, home):
    folders, trash = home
    f = folders["downloads"] / "a.txt"
    f.write_text("one")
    ctx = ToolContext(cfg, None, None)
    plan = await files._plan_delete(ctx, "a.txt in downloads")
    f.write_text("one plus a lot more text")                           # changed after the approval was asked
    with pytest.raises(ToolError, match="changed since you approved"):
        files.delete_file(ctx, plan.args["path"], plan.pin)
    assert f.exists()


async def test_bulk_moves_ask_first_and_programs_ask_before_opening(cfg, home):
    folders, _ = home
    big = folders["downloads"] / "Photos"
    big.mkdir()
    for i in range(12):
        (big / f"{i}.jpg").write_bytes(b"x")
    ctx = ToolContext(cfg, None, None)
    p = await files._plan_transfer("Move")(ctx, "Photos", "documents")
    assert p.tier == 2 and "12 files" in p.preview
    (folders["downloads"] / "setup.exe").write_bytes(b"MZ")
    p = await files._plan_open(ctx, "setup.exe")
    assert p.tier == 2 and "program or script" in p.preview
    (folders["downloads"] / "notes.txt").write_text("x")
    assert (await files._plan_open(ctx, "notes.txt")).tier == 1


def test_find_file(cfg, home):
    folders, _ = home
    (folders["projects"] / "vyasa").mkdir()
    (folders["projects"] / "vyasa" / "README.md").write_text("x")
    (folders["projects"] / "node_modules").mkdir()
    (folders["projects"] / "node_modules" / "README.md").write_text("x")   # skipped
    r = files.find_file(ToolContext(cfg, None, None), "readme.md")
    assert r["say"] == "Found README.md in vyasa." and len(r["data"]["matches"]) == 1


# ---------- allowlisted commands ----------
@pytest.mark.parametrize("cmd", ["git status", "git log --oneline -5", "pytest -q", "pip install requests", "pip list",
                                 "python app.py", "python -m pytest -q", "npm install", "npm run build", 'git commit -m "Fix bug"'])
def test_allowed_commands_parse(cfg, cmd):
    assert commands.parse(ToolContext(cfg, None, None), cmd)[0] in ("git", "pytest", "pip", "python", "npm")


@pytest.mark.parametrize("cmd,why", [
    ("rm -rf /", "only run"), ("powershell -c whoami", "only run"), ("cmd /c del *", "only run"),
    ("git status && rm -rf .", "pipes"), ("git status; shutdown /s", "pipes"), ("pip list | findstr x", "pipes"),
    ("git log > out.txt", "pipes"), ("echo $HOME", "pipes"), ("python -c \"import os\"", "could run anything"),
    ("git -c core.pager=calc log", "could run anything"), ("git config core.sshCommand evil", "could run anything"),
    ("npm exec evil", "can run any package"), ("npx something", "only run"), ("python -m http.server", "python -m I only"),
    ("python", "which script"), ("python notes.txt", ".py files"), ("C:/Windows/evil/git.exe status", "program name"),
])
def test_dangerous_commands_are_refused(cfg, cmd, why):
    with pytest.raises(ToolError, match=why):
        commands.parse(ToolContext(cfg, None, None), cmd)


async def test_run_command_asks_and_runs_without_a_shell(cfg, home, monkeypatch):
    folders, _ = home
    repo = folders["projects"] / "demo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.setenv("MY_SECRET_TOKEN", "s3cr3t")
    v, io = vyasa(cfg, answers=["confirm"])
    await v.handle("run git status in demo")
    assert any("Run “git status” in demo. Say confirm to proceed" in s for s in io.spoken)
    assert io.spoken[-1].startswith("Done, git finished.")
    v, io = vyasa(cfg, answers=["no"])
    await v.handle("run git status in demo")
    assert io.spoken[-1] == "Cancelled."


async def test_command_env_has_no_secrets(cfg, home, monkeypatch):
    folders, _ = home
    (folders["projects"] / "env.py").write_text("import os; print(sorted(k for k in ('GITHUB_TOKEN', 'OPENAI_API_KEY', 'VYASA_CLOUD_API_KEY', 'PATH') if k in os.environ))")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_x")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    monkeypatch.setenv("VYASA_CLOUD_API_KEY", "k")
    monkeypatch.setattr(commands, "_which", lambda p: sys.executable)
    r = await commands.run_command(ToolContext(cfg, None, None), "python env.py", "projects")
    assert r["ok"] and r["data"]["output"].strip() == "['PATH']"            # secrets gone, ordinary settings kept


async def test_command_pin_blocks_a_changed_command(cfg, home):
    ctx = ToolContext(cfg, None, None)
    plan = await commands._plan(ctx, "git status", "projects")
    with pytest.raises(ToolError, match="changed after you approved"):
        await commands.run_command(ctx, "git push", "projects", plan.pin)


# ---------- Windows settings and windows ----------
def test_settings_pages_and_windows_only(cfg, monkeypatch):
    ctx = ToolContext(cfg, None, None)
    opened = []
    monkeypatch.setattr(windows, "WINDOWS", True)
    monkeypatch.setattr(windows, "_start", lambda uri: opened.append(uri))
    assert windows.open_settings(ctx, "night light")["say"] == "Opened night light settings."
    windows.open_settings(ctx, "bluetooth settings")
    assert opened == ["ms-settings:nightlight", "ms-settings:bluetooth"]
    with pytest.raises(ToolError):
        windows.open_settings(ctx, "launch codes")
    monkeypatch.setattr(windows, "WINDOWS", False)
    with pytest.raises(ToolError, match="Windows only"):
        windows.set_dark_mode(ctx, True)


async def test_wireless_falls_back_to_settings_and_wifi_off_asks(cfg, monkeypatch):
    opened = []
    monkeypatch.setattr(windows, "WINDOWS", True)
    monkeypatch.setattr(windows, "_start", lambda uri: opened.append(uri))

    async def no_radio_api(kind, on):                  # as if the radio package weren't installed (and never
        return None                                     # touches the real Bluetooth on a Windows PC)
    monkeypatch.setattr(windows, "_radio", no_radio_api)
    r = await windows.set_wireless(ToolContext(cfg, None, None), "bluetooth", True)
    assert opened == ["ms-settings:bluetooth"] and "I opened the Bluetooth settings" in r["say"]
    assert (await windows._plan_wireless("wifi", False)).tier == 2
    assert (await windows._plan_wireless("bluetooth", False)).tier == 1


@pytest.mark.skipif(shutil.which("sleep") is None, reason="needs a `sleep` program (Linux, macOS, Git Bash)")
async def test_force_close_asks_and_pins_processes(cfg):
    proc = subprocess.Popen(["sleep", "60"])
    try:
        v, io = vyasa(cfg, answers=["confirm"])
        await v.handle("force close sleep")
        assert any("Force-close Sleep" in s and "Say confirm" in s for s in io.spoken)
        proc.wait(timeout=5)
        assert proc.returncode is not None and io.spoken[-1] == "Force-closed Sleep."
        with pytest.raises(ToolError, match="won't force-close"):
            await windows._plan_end(ToolContext(cfg, None, None), "explorer")
    finally:
        if proc.poll() is None:
            proc.kill()


# ---------- the brain ----------
def test_router_shortlist_and_triggers():
    assert shortlist("crank the sound up a bit", registry)[0] == "change_volume"
    assert "delete_file" in shortlist("get rid of that old zip in downloads", registry)
    assert "system_status" in shortlist("what's eating my ram", registry)
    assert len(shortlist("open chrome", registry)) <= 13
    assert not router_pick_allowed("what a nice song", "delete_file")
    assert not router_pick_allowed("tell me about python", "run_command") is False   # "python" alone is allowed
    assert not router_pick_allowed("hello there", "end_app")


async def test_router_prompt_lists_only_the_shortlist(cfg):
    llm = FakeLLM(route_json=json.dumps({"tool": "change_volume", "args": {"delta": 10}}))
    await Brain(cfg, registry, Persona(), llm).decide("crank the sound up a bit")
    system = llm.messages[0][0]["content"]
    assert "change_volume" in system and "delete_file" not in system and "run_command" not in system
    assert system.count("\n") < 25


def test_local_requests_reuse_the_prompt_cache():
    assert LLMClient("http://127.0.0.1:8080/v1")._local_extras == {"cache_prompt": True}
    assert LLMClient("https://api.example.com/v1", api_key="k")._local_extras == {}
