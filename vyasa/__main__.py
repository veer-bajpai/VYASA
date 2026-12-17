"""Command line:
    python -m vyasa            voice mode (wake word / push-to-talk) + face at http://127.0.0.1:8765
    python -m vyasa --text     type commands instead of speaking (no audio needed)
    python -m vyasa desktop    the desktop app window (add --text to type instead of speaking)
    python -m vyasa island     the island: a small bar at the top of the screen (add --text to type)
    python -m vyasa wake-test  live wake-word meter: test "Hey Vyasa" with your microphone
    python -m vyasa setup-listening  download the listening models once (Silero VAD, Smart Turn)
    python -m vyasa tui        the animated hex hive face in this terminal (add --text to type)
    python -m vyasa check      check models, llama-swap, audio devices
    python -m vyasa latency    p50 / p95 voice latency from your logged turns
    python -m vyasa bench      Vyasa's own overhead (rules, planner, gateway, memory, API) vs budgets

The `vyasa` command (vyasa, vyasa text, vyasa app, vyasa web, ...) is cli() below: on Windows it runs
scripts/vyasa.ps1, the same launcher install-command.ps1 puts on PATH, so both behave the same.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path

from .config import expand, load_config


class _Redact(logging.Filter):
    """Log lines can quote what you said or what was on screen: secrets are blanked first."""
    def filter(self, record: logging.LogRecord) -> bool:
        from .safety.redact import PATTERNS
        try:
            msg = record.getMessage()
        except Exception:
            return True
        clean = msg
        for rx, repl in PATTERNS:                   # same patterns as the audit log, without its length cut
            clean = rx.sub(repl, clean)
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def _setup_logging(verbose: bool) -> None:
    """Console plus data/logs/vyasa.log (rotating: 2 MB x 3), both redacted."""
    from logging.handlers import RotatingFileHandler
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    handlers = [logging.StreamHandler()]
    try:
        logs = load_config().data_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(logs / "vyasa.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        handlers.append(fh)
    except OSError:
        pass                                        # no log file is not a reason to not start
    for h in handlers:
        if h.formatter is None:
            h.setFormatter(fmt)
        h.addFilter(_Redact())
        root.addHandler(h)
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def _run(text_mode: bool, api: bool, stop=None, headless: bool = False) -> None:
    from .core.events import EventBus
    from .core.orchestrator import Vyasa

    cfg = load_config()
    bus = EventBus()
    bus.bind_loop(asyncio.get_running_loop())
    if text_mode and headless:
        from .voice.io import SilentIO
        io = SilentIO(bus)
    elif text_mode:
        from .voice.io import TextIO
        io = TextIO(bus)
    else:
        from .core.latency import LatencyLog
        from .voice.io import VoiceIO
        io = VoiceIO(cfg, bus, LatencyLog(cfg.data_dir / "latency.jsonl"))
    vyasa = Vyasa(cfg, io, bus)
    if not text_mode:
        io.latency = vyasa.latency          # one shared latency log

    tasks = [asyncio.create_task(vyasa.run())]
    if api and cfg.get("api.enabled", True):
        from .api.server import serve
        host, port = cfg.get("api.host", "127.0.0.1"), int(cfg.get("api.port", 8765))
        tasks.append(asyncio.create_task(serve(vyasa, host, port)))
        logging.getLogger("vyasa").info("Face: http://%s:%s", host, port)
    if stop is not None:                    # the desktop window closed (threading.Event)
        tasks.append(asyncio.create_task(asyncio.to_thread(stop.wait)))
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    vyasa.running = False
    for t in pending:
        t.cancel()
    for t in pending:
        try:
            await t
        except (asyncio.CancelledError, Exception):
            pass
    vyasa.flush_session()
    for t in done:
        if t.exception():
            raise t.exception()


async def _check() -> int:
    from .brain.llm import LLMClient, LLMUnavailable
    from .tools import registry
    from .voice.io import list_devices

    cfg = load_config()
    ok = True

    def line(good: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"  [{'ok' if good else '!!'}] {label}" + (f"  {detail}" if detail else ""))

    print("Vyasa check")
    print(f"  Python {sys.version.split()[0]} on {sys.platform}")
    line(sys.platform == "win32", "Windows", "" if sys.platform == "win32" else "PC-control tools need Windows")
    llm = LLMClient(cfg.get("llm.base_url"), 5)
    try:
        models = await llm.models()
        for key in ("llm.agent_model", "llm.router_model"):
            name = cfg.get(key)
            line(name in models, f"model '{name}' in llama-swap", "" if name in models else f"found: {models}")
    except LLMUnavailable as e:
        line(False, "llama-swap reachable", f"{cfg.get('llm.base_url')} ({e.__class__.__name__}); start llama-swap")
    voice = expand(cfg.get("voice.tts.voice_path"))
    line(voice.exists(), "Piper voice", str(voice))
    raw_wake = str(cfg.get("voice.wake_word.model_path", "models/hey_vyasa.onnx"))
    if raw_wake.endswith((".onnx", ".tflite")):
        wake = expand(raw_wake)
        spoken = str(cfg.get("voice.wake_word.spoken", "auto")).lower()
        if wake.exists():
            line(True, "Wake word “Hey Vyasa”", f"trained model {wake}" + (", plus whisper" if spoken in ("on", "true", "always") else ""))
        elif spoken == "off":
            line(True, "Wake word “Hey Vyasa”", "model not trained and spoken check off: push-to-talk only")
        else:
            line(True, "Wake word “Hey Vyasa”", "on, heard by whisper (train models/hey_vyasa.onnx for a lighter check)")
    else:
        from .voice.wakeword import phrase_for
        line(True, "Wake word", f"openWakeWord's built-in “{phrase_for(raw_wake)}” (downloads once)")
    from .voice import presets
    presets.register(cfg.get("voice.voices") or {}, cfg.get("voice.fish.api_key_env"))
    choice = presets.load_choice(cfg.data_dir, str(cfg.get("voice.preset", "") or ""))
    if not presets.ORDER:
        line(True, "Voices", "none set up yet (voice.voices in settings.yaml): the local voice speaks")
    for k in presets.ORDER:
        env = presets.key_env(k)
        has = presets.fish_key(env) is not None
        line(True, f"Voice {k.title()}" + (" (current)" if k == choice else ""),
             f"{env} {'set' if has else 'not set: falls back to the local voice'}")
    from .voice import listening as L
    for f, label, why in ((L.SILERO_FILE, "Silero VAD (hears speech)", "WebRTC VAD"),
                          (L.TURN_FILE, "Smart Turn (knows when you've finished)", "a fixed pause")):
        p = L.model_path(f)
        line(True, label, str(p) if p.exists() else f"not downloaded: run  vyasa setup-listening  (until then: {why})")
    try:
        import onnxruntime  # noqa: F401
        line(True, "onnxruntime")
    except Exception:
        line(False, "onnxruntime", "pip install -r requirements.txt")
    local = expand(cfg.get("voice.tts.voice_path")) if cfg.get("voice.tts.voice_path") else None
    line(True, "Local fallback voice", str(local) if local and local.exists() else "built-in Windows voice")
    for mod, label in (("pywhispercpp", "whisper.cpp (pywhispercpp)"), ("piper", "Piper TTS"),
                       ("openwakeword", "openWakeWord"), ("webrtcvad", "WebRTC VAD"),
                       ("sounddevice", "sounddevice")):
        try:
            __import__(mod)
            line(True, label)
        except Exception as e:
            line(False, label, f"not importable ({e.__class__.__name__}); pip install -r requirements.txt")
    if sys.platform == "win32":
        for mod, label in (("pycaw", "pycaw (volume)"), ("screen_brightness_control", "brightness"),
                           ("keyboard", "hotkeys")):
            try:
                __import__(mod)
                line(True, label)
            except Exception:
                line(False, label, "pip install -r requirements.txt")
    print(f"  {len(registry.tools)} tools registered")
    print("\nAudio devices:\n" + list_devices())
    print("\nAll good." if ok else "\nFix the [!!] lines above, then run: python -m vyasa")
    return 0 if ok else 1


def _tui(tui_run, port: int) -> bool:
    try:
        asyncio.run(tui_run(port))
    except KeyboardInterrupt:
        pass
    return True


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="vyasa", description="Vyasa, your local voice agent")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "desktop", "island", "tui", "check", "latency", "bench", "wake-test",
                                                               "setup-listening"])
    ap.add_argument("--text", action="store_true", help="type commands instead of speaking")
    ap.add_argument("--no-api", action="store_true", help="don't start the face / web server")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    _setup_logging(a.verbose)
    if a.command == "check":
        sys.exit(asyncio.run(_check()))
    if a.command == "bench":
        from .bench import main as bench_main
        sys.exit(bench_main(load_config().data_dir / "bench.json"))
    if a.command == "tui":
        from . import desktop
        from .tui.app import run as tui_run
        port = int(load_config().get("api.port", 8765))
        logging.getLogger().handlers = [h for h in logging.getLogger().handlers
                                        if not isinstance(h, logging.StreamHandler) or isinstance(h, logging.FileHandler)]
        sys.exit(desktop.run(a.text, port, lambda stop: asyncio.run(_run(a.text, True, stop, headless=True)),
                             open_ui=lambda url: _tui(tui_run, port)))
    if a.command == "setup-listening":
        from .voice.listening import fetch
        got = fetch(force=False)
        print("Silero VAD:  " + (str(got["silero"]) if "silero" in got else "not downloaded (see the message above)"))
        print("Smart Turn:  " + (str(got["smart_turn"]) if "smart_turn" in got else "not downloaded (see the message above)"))
        sys.exit(0 if len(got) == 2 else 1)
    if a.command == "wake-test":
        from .voice.wake_test import run as wake_test
        sys.exit(wake_test())
    if a.command == "island":
        from . import desktop
        port = int(load_config().get("api.port", 8765))
        sys.exit(desktop.run(a.text, port, lambda stop: asyncio.run(_run(a.text, True, stop)),
                             open_ui=desktop.open_island, path="/island"))
    if a.command == "desktop":
        from . import desktop
        port = int(load_config().get("api.port", 8765))
        sys.exit(desktop.run(a.text, port, lambda stop: asyncio.run(_run(a.text, True, stop))))
    if a.command == "latency":
        from .core.latency import report
        print(report(load_config().data_dir / "latency.jsonl"))
        return
    try:
        asyncio.run(_run(a.text, not a.no_api))
    except KeyboardInterrupt:
        print("\nGoodbye.")


# ---------- the `vyasa` command ----------
SHORT = {"": ["tui"], "tui": ["tui"], "terminal": ["tui"], "text": ["tui", "--text"], "app": ["desktop"],
         "desktop": ["desktop"], "island": ["island"], "bar": ["island"], "web": ["run"], "wake-test": ["wake-test"],
         "setup-listening": ["setup-listening"], "voice": ["run"], "check": ["check"], "bench": ["bench"],
         "latency": ["latency"]}
USAGE = "vyasa [text | app | island | web | check | wake-test | setup-listening | bench | latency | help] [--text] [-v]"


def translate(args: list[str]) -> list[str] | None:
    """`vyasa` words -> `python -m vyasa` arguments. Plain `vyasa` opens the terminal screen."""
    if args and not args[0].startswith("-"):
        first, rest = args[0].lower(), args[1:]
    else:
        first, rest = "", args
    return SHORT[first] + rest if first in SHORT else None


def _on_windows() -> bool:
    return os.name == "nt"


def launcher() -> Path | None:
    p = Path(__file__).resolve().parent.parent / "scripts" / "vyasa.ps1"
    return p if p.is_file() else None


def cli(argv: list[str] | None = None) -> int:
    """Entry point of the `vyasa` program pip puts in .venv\\Scripts. With .venv active that program comes
    first on PATH, so it must do what the installed `vyasa` command does: on Windows, run the same launcher
    (it also starts llama-swap). Arguments go to it as a list, never through a shell."""
    args = list(sys.argv[1:] if argv is None else argv)
    ps1 = launcher()
    if _on_windows() and ps1:
        child = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), *args])
        while True:
            try:
                return child.wait()
            except KeyboardInterrupt:          # Ctrl+C reaches Vyasa too; wait for it to close cleanly
                continue
    mapped = translate(args)
    if mapped is None:
        print("usage: " + USAGE)
        return 0 if args and args[0].lower() in ("help", "-h", "--help", "/?") else 2
    main(mapped)
    return 0


if __name__ == "__main__":
    main()
