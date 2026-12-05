"""`python -m vyasa tui`: the hex hive face in your terminal, animating continuously and live.

It talks to Vyasa exactly like the desktop app does (the local API and /ws), so it has no
extra powers. If Vyasa isn't running yet, it starts it (typing mode with --text), like the
desktop window. The screen itself is vyasa/tui/face.py (Kali-style, 7 views). Keys:
  type + Enter   send a command          Tab / Shift+Tab   next / previous view
  y / n          approve or deny, when an approval is waiting and the line is empty
  F9 or Ctrl+K   kill switch             Ctrl+C / Ctrl+Q   quit
Works in Windows Terminal and modern consoles (24-bit colour and Braille characters).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
import threading
import time


GREEN, DIM, INK, AMBER, RED, CYAN = "\x1b[38;2;60;255;150m", "\x1b[38;2;111;143;128m", "\x1b[38;2;216;255;233m", \
    "\x1b[38;2;255;176;32m", "\x1b[38;2;255;93;108m", "\x1b[38;2;80;230;255m"
RESET, BOLD = "\x1b[0m", "\x1b[1m"
FPS = 20


def enable_vt() -> None:
    """Turn on ANSI escape handling in the Windows console (no-op elsewhere)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        for handle in (-11,):                                    # stdout
            h = k.GetStdHandle(handle)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)         # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        k.SetConsoleOutputCP(65001)
    except Exception:
        pass


class Keys:
    """Reads keys on a thread and hands them to the event loop. Normalised names:
    single characters, 'enter', 'backspace', 'esc', 'kill', 'quit'."""

    def __init__(self, loop: asyncio.AbstractEventLoop, q: asyncio.Queue) -> None:
        self.loop, self.q, self.stop = loop, q, threading.Event()
        self._restore = None

    def _put(self, k: str) -> None:
        self.loop.call_soon_threadsafe(self.q.put_nowait, k)

    def start(self) -> None:
        threading.Thread(target=self._win if os.name == "nt" else self._posix, daemon=True).start()

    def _win(self) -> None:
        import msvcrt
        while not self.stop.is_set():
            if not msvcrt.kbhit():
                time.sleep(.02)
                continue
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):
                code = msvcrt.getwch()
                if code == "C":                                  # F9
                    self._put("kill")
                continue
            if ch == "\t":
                self._put("tab")
                continue
            self._put(self._name(ch))

    def _posix(self) -> None:
        import select
        import termios
        import tty
        fd = sys.stdin.fileno()
        try:
            old = termios.tcgetattr(fd)
        except termios.error:
            return                                               # not a terminal (tests, pipes)
        self._restore = lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)
        tty.setcbreak(fd)
        try:
            while not self.stop.is_set():
                r, _, _ = select.select([fd], [], [], .05)
                if not r:
                    continue
                from .face import parse_keys
                for k in parse_keys(os.read(fd, 256).decode("utf-8", "ignore")):
                    self._put(k)
        finally:
            self._restore()

    @staticmethod
    def _name(ch: str) -> str:
        return {"\r": "enter", "\n": "enter", "\x08": "backspace", "\x7f": "backspace", "\x1b": "esc",
                "\x0b": "kill", "\x03": "quit", "\x11": "quit"}.get(ch, ch)

    def close(self) -> None:
        self.stop.set()


async def run(port: int, out=None, keys: bool = True, duration: float | None = None, theme: str | None = None) -> None:
    """Runs the Kali-style face until quit (or for `duration` seconds, for recordings and tests)."""
    import httpx
    import websockets

    from .face import KaliFace, perform, snapshot
    out = out or sys.stdout
    enable_vt()
    if theme is None:
        from ..config import load_config
        theme = str(load_config().get("ui.theme", "horizon"))
    face = KaliFace(tabs=True, theme=theme)
    running = True
    q: asyncio.Queue = asyncio.Queue()
    reader = Keys(asyncio.get_running_loop(), q) if keys else None
    if reader:
        reader.start()
    out.write("\x1b[?1049h\x1b[?25l\x1b[2J")                     # alternate screen, hide cursor
    out.flush()
    t0 = time.monotonic()

    async def listen() -> None:
        while running:
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws", open_timeout=3) as ws:
                    face.connected = True
                    async for msg in ws:
                        face.on_event(json.loads(msg), time.monotonic() - t0)
            except Exception:
                face.connected = False
                face.hive.set_state("muted", time.monotonic() - t0)
                await asyncio.sleep(1.5)

    async def refresh(client) -> None:
        while running:
            face.data = await snapshot(client)
            await asyncio.sleep(1.0)

    async def handle_keys(client) -> None:
        nonlocal running
        while running:
            action = face.key(await q.get())
            if action and action[0] == "quit":
                running = False
            elif action and action[0] != "view":
                await perform(client, face, action)
                face.data = await snapshot(client)

    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
        tasks = [asyncio.create_task(listen()), asyncio.create_task(handle_keys(client)),
                 asyncio.create_task(refresh(client))]
        next_frame = time.monotonic()
        try:
            while running:
                now = time.monotonic() - t0
                if duration is not None and now > duration:
                    break
                cols, rows = shutil.get_terminal_size((120, 40))
                try:
                    out.write(face.render(now, cols, rows - 1))
                except Exception:                              # a drawing bug must never kill the face
                    logging.getLogger("vyasa.tui").exception("Terminal face drawing failed")
                    out.write("\x1b[H\x1b[2J" + RED + "Drawing failed; details in data/logs/vyasa.log" + RESET)
                out.flush()
                next_frame += 1 / FPS
                await asyncio.sleep(max(0.0, next_frame - time.monotonic()))
                if time.monotonic() - next_frame > 0.5:
                    next_frame = time.monotonic()
        finally:
            running = False
            for t in tasks:
                t.cancel()
            if reader:
                reader.close()
            out.write("\x1b[0m\x1b[?25h\x1b[?1049l")
            out.flush()
