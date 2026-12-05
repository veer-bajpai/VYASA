"""The Kali-style terminal face, shared by `python -m vyasa tui` and the Ghostty desktop window.

It is a pure screen: it turns Vyasa's live events and a data snapshot into ANSI frames of any
size, and turns keystrokes into actions. It never runs anything itself; the caller sends each
action through Vyasa's public API, so every command still goes through the one safety gateway.

Views (one per workspace): home, swarm, tasks, memory, vision, safety, settings.
Keys: type + Enter (command), Tab / Shift+Tab (next / previous view), y / n (approval, when the
line is empty), k / d (keep / discard the first memory waiting for review, Memory view),
1-3 (switch a setting, Settings view), F9 or Ctrl+K (kill switch), Ctrl+C (quit, terminal only).
"""
from __future__ import annotations

import getpass
import time
import unicodedata
from dataclasses import dataclass, field

from .hive import HiveRenderer

VIEWS = ["home", "swarm", "tasks", "memory", "vision", "safety", "settings"]
E = "\x1b["
RESET = E + "0m"
BOLD = E + "1m"
G, B, W, Y, R, C, D, M = (E + "38;2;76;226;106m", E + "38;2;54;123;240m", E + "38;2;220;223;228m",
                          E + "38;2;243;199;75m", E + "38;2;255;92;87m", E + "38;2;88;198;240m",
                          E + "38;2;127;133;146m", E + "38;2;180;142;173m")
# Themes: the screen is drawn in the Kali colours above; another theme swaps them as the frame is sent.
HORIZON_COLORS = {"76;226;106": "41;211;152", "54;123;240": "38;187;217", "220;223;228": "218;218;218",
                  "243;199;75": "250;183;149", "255;92;87": "233;86;120", "88;198;240": "89;225;227",
                  "127;133;146": "108;111;147", "180;142;173": "238;100;172"}
THEMES = {"kali": {}, "horizon": HORIZON_COLORS}
MARK = {"*": B + "[*]", "+": G + "[+]", "!": Y + "[!]", "-": R + "[-]", " ": D + "[ ]"}
TOGGLES = [("memory.enabled", "memory", "learn facts from chat"),
           ("vision.save_captures", "save captures", "keep screenshots on disk"),
           ("computer.enabled", "computer control", "click and type in apps")]


def cell_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def width(s: str) -> int:
    out, i = 0, 0
    while i < len(s):
        if s[i] == "\x1b":                                    # skip colour codes
            j = s.find("m", i)
            i = len(s) if j < 0 else j + 1
            continue
        out += cell_width(s[i])
        i += 1
    return out


# 3-row digits for the eDEX-style clock
DIGITS = {"0": ("┏━┓", "┃ ┃", "┗━┛"), "1": ("  ┓", "  ┃", "  ┻"), "2": ("┏━┓", "┏━┛", "┗━━"), "3": ("┏━┓", " ━┫", "┗━┛"),
          "4": ("╻ ╻", "┗━┫", "  ╹"), "5": ("┏━━", "┗━┓", "┗━┛"), "6": ("┏━━", "┣━┓", "┗━┛"), "7": ("━━┓", "  ┃", "  ╹"),
          "8": ("┏━┓", "┣━┫", "┗━┛"), "9": ("┏━┓", "┗━┫", "┗━┛"), ":": ("   ", " ╸ ", " ╸ ")}
SPARK = " ▁▂▃▄▅▆▇█"
EDEX_MIN = (110, 28)            # columns and rows for the hive panel beside the terminal
EDEX_FULL = 150                 # and from this width, the system panel too


def pad(s: str, w: int) -> str:
    """A coloured string clipped and padded to exactly w columns."""
    s = clip(s, w)
    return s + " " * max(0, w - width(s))


def clip(s: str, w: int) -> str:
    """A coloured line cut to w columns, colour codes kept, so no line ever wraps."""
    if width(s) <= w:
        return s
    out, used, i = [], 0, 0
    while i < len(s):
        if s[i] == "\x1b":
            j = s.find("m", i)
            j = len(s) - 1 if j < 0 else j
            out.append(s[i:j + 1])
            i = j + 1
            continue
        cw = cell_width(s[i])
        if used + cw > w:
            break
        out.append(s[i])
        used += cw
        i += 1
    return "".join(out) + RESET


def fit(s: str, w: int) -> str:
    """Plain text cut to w columns (with an ellipsis), never wider."""
    s = " ".join(str(s).split())
    if width(s) <= w:
        return s
    out, used = "", 0
    for ch in s:
        cw = cell_width(ch)
        if used + cw > w - 1:
            break
        out, used = out + ch, used + cw
    return out + "…"


def wrap(text: str, w: int) -> list[str]:
    words, lines, cur = str(text).split(), [], ""
    for word in words:
        word = fit(word, w)
        if cur and width(cur) + 1 + width(word) > w:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    return lines + ([cur] if cur else []) or [""]


def bar(frac: float, n: int, color: str = G) -> str:
    k = max(0, min(n, round(frac * n)))
    return color + "█" * k + D + "░" * (n - k) + RESET


@dataclass
class Entry:
    cmd: str
    cwd: str = "~"
    out: list[list] = field(default_factory=list)          # [kind, text]


class KaliFace:
    def __init__(self, user: str | None = None, host: str = "vyasa", tabs: bool = True, dot_aspect: float = 1.0,
                 theme: str = "horizon", home_hive: bool = True, edex: bool = True) -> None:
        name = (user or getpass.getuser() or "you").split()[0].lower()
        self.user, self.host, self.tabs = "".join(c for c in name if c.isalnum() or c in "-_.") or "you", host, tabs
        self.theme = theme if theme in THEMES else "horizon"
        self._swap = [(f"2;{a}m", f"2;{b}m") for a, b in THEMES[self.theme].items()]
        self.hive = HiveRenderer(self.theme)
        self.home_hive = home_hive             # off in the window, whose side panels show the hive and the stats
        self.edex = edex                       # the eDEX-style panel layout in big terminals (Horizon theme)
        self.cpu_hist: list[float] = []
        self._sys: dict = {}
        self._sys_at = -9.0
        self.dot_aspect = dot_aspect          # on-screen width / height of one Braille dot in the font in use
        self.view = "home"
        self.state, self.connected, self.paused = "idle", False, False
        self.history: list[Entry] = []
        self.line = ""
        self.approval: dict | None = None
        self.approval_line: list | None = None
        self.tasks: dict[str, dict] = {}
        self.vision: dict | None = None
        self.data: dict = {}
        self.note, self.note_until = "", 0.0
        self._sent: list[str] = []
        self._plans: dict[str, dict] = {}
        self._say: list | None = None

    # ---------- events ----------
    def _entry(self) -> Entry:
        if not self.history:
            self.history.append(Entry(cmd="", cwd="~"))
        return self.history[-1]

    def _out(self, kind: str, text: str) -> None:
        self._entry().out.append([kind, text])
        if len(self.history) > 60:
            self.history = self.history[-60:]

    def on_event(self, e: dict, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        t = e.get("type")
        if t == "state":
            self.state = e.get("state", "idle")
            self.hive.set_state(self.state, now)
            if self.state == "muted":
                self.paused = True
            elif self.state == "idle":
                self.paused = False
        elif t == "level":
            self.hive.set_level(e.get("level", 0))
        elif t == "heard":
            text = e.get("text", "")
            if text in self._sent:                            # typed here: the entry already exists
                self._sent.remove(text)
            else:
                self.history.append(Entry(cmd=text))
        elif t == "say":                                       # sentences of one reply join one [*] line
            if self.approval and e.get("text", "") and e["text"] in self.approval.get("prompt", ""):
                return                                         # the approval line already shows it
            entry = self._entry()
            if self._say is not None and entry.out and entry.out[-1] is self._say:
                self._say[1] = (self._say[1] + " " + e.get("text", "")).strip()
            else:
                self._out("*", e.get("text", ""))
                self._say = entry.out[-1]
        elif t == "action" and e.get("status") == "unverified" and (e.get("by") or "user") == "user":
            self._out("!", f"{e.get('tool', '').replace('_', ' ')}: couldn't confirm it worked")
        elif t == "log" and not str(e.get("text", "")).startswith("Plan ("):
            self._out("!", e.get("text", ""))
        elif t == "approval":
            self._approval(e, now)
        elif t == "task":
            self.tasks[e["id"]] = e
            done = [k for k, v in self.tasks.items() if v.get("status") not in ("queued", "running")]
            for k in done[:-30]:
                self.tasks.pop(k, None)
        elif t == "vision":
            self.vision = e
            lines = (e.get("ocr") or {}).get("lines") or []
            title = (e.get("window") or {}).get("title") or e.get("scope", "screen")
            self._out("*", f"read “{title}” · {len(lines)} lines · image not saved")
            if e.get("flags"):
                self._out("!", "screen text tried to give instructions: ignored")
        elif t == "agent_run":
            self._plan(e)

    def _approval(self, e: dict, now: float) -> None:
        if e.get("status") == "pending":
            self.approval = {**e, "_until": time.monotonic() + float(e.get("expires_in", 30))}
            self.approval_line = ["!", e.get("prompt", "").replace(" Say confirm to proceed.", "") + " · approve? [y/N]"]
            self._entry().out.append(self.approval_line)
        elif self.approval and (e.get("id") == self.approval.get("id") or e.get("status") == "cancelled"):
            if self.approval_line is not None:
                st = {"used": "approved"}.get(e.get("status"), e.get("status") or "closed")
                self.approval_line[0] = "+" if st == "approved" else "-"
                self.approval_line[1] = f"{st}: " + self.approval.get("prompt", "").replace(" Say confirm to proceed.", "")
            self.approval, self.approval_line = None, None

    def _plan(self, run: dict) -> None:
        rid = run.get("id", "")
        seen = self._plans.setdefault(rid, {"started": False, "steps": {}})
        if not seen["started"]:
            seen["started"] = True
            self._entry().cwd = "~/agents"
            self._out("*", f"plan: {len(run.get('steps', []))} steps, "
                           f"{'planned by the model' if run.get('source') == 'model' else 'from your words'}")
        for s in run.get("steps", []):
            st = s.get("status")
            if st in ("succeeded", "failed", "refused", "skipped", "cancelled") and seen["steps"].get(s["id"]) != st:
                seen["steps"][s["id"]] = st
                kind = "+" if st == "succeeded" else "-"
                self._out(kind, f"{s.get('agent')}: {s.get('say') or s.get('tool')}"
                                + ("" if st == "succeeded" else f" · {st}") + (f" · {s['result']}" if st != "succeeded" and s.get("result") else ""))

    # ---------- keys -> actions ----------
    def key(self, k: str) -> tuple | None:
        """Returns an action for the caller to send through the API, or None."""
        if k == "quit":
            return ("quit",)
        if k == "kill":
            return ("kill",)
        if k in ("tab", "backtab"):
            i = VIEWS.index(self.view)
            self.view = VIEWS[(i + (1 if k == "tab" else -1)) % len(VIEWS)]
            return ("view", self.view)
        if k.startswith("view:") and k[5:] in VIEWS:
            self.view = k[5:]
            return ("view", self.view)
        if k == "enter":
            text, self.line = self.line.strip(), ""
            if not text:
                return None
            self.history.append(Entry(cmd=text))
            self._sent = (self._sent + [text])[-5:]
            return ("command", text)
        if k == "backspace":
            self.line = self.line[:-1]
            return None
        if k == "esc":
            self.line = ""
            return None
        if not self.line:
            if self.approval and k in ("y", "Y", "n", "N"):
                return ("decide", self.approval["id"], k.lower() == "y")
            if self.view == "memory" and k in ("k", "d"):
                pending = self.data.get("pending") or []
                if pending:
                    return ("memory", pending[0]["id"], "keep" if k == "k" else "discard")
            if self.view == "settings" and k in ("1", "2", "3"):
                key = TOGGLES[int(k) - 1][0]
                cur = (self.data.get("settings") or {}).get("toggles", {}).get(key)
                if cur is not None:
                    return ("setting", key, not cur)
        if len(k) == 1 and k.isprintable() and len(self.line) < 500:
            self.line += k
        return None

    def say_note(self, s: str) -> None:
        self.note, self.note_until = s, time.monotonic() + 4

    # ---------- drawing ----------
    def prompt(self, cwd: str) -> list[str]:
        return [f"{G}┌──({BOLD}{B}{self.user}㉿{self.host}{RESET}{G})-[{BOLD}{W}{cwd}{RESET}{G}]{RESET}",
                f"{G}└─{BOLD}{B}$ {RESET}"]

    def edex_active(self, cols: int, rows: int) -> bool:
        """The eDEX-style panel layout: a big enough terminal, the Horizon theme, and not the window (which has its
        own HTML panels)."""
        return self.edex and self.tabs and self.theme == "horizon" and cols >= EDEX_MIN[0] and rows >= EDEX_MIN[1]

    def render(self, now: float, cols: int, rows: int) -> str:
        cols, rows = max(40, cols), max(14, rows)
        if self.edex_active(cols, rows):
            return self._finish(self._edex(now, cols, rows), cols)
        body: list[str] = []
        if self.tabs:
            body.append(self._tabline(cols))
        foot = self._footer(cols)
        avail = rows - len(body) - len(foot)
        body += (self._home(now, cols, avail) if self.view == "home" else self._screen(cols, avail))
        return self._finish((body[:rows - len(foot)] + [""] * rows)[:rows - len(foot)] + foot, cols)

    def _finish(self, lines: list[str], cols: int) -> str:
        lines = [clip(line, cols) for line in lines]
        frame = "\x1b[H" + "\x1b[K\r\n".join(lines) + "\x1b[K" + "\x1b[J"
        for a, b in self._swap:
            frame = frame.replace(a, b)
        return frame

    def _tabline(self, cols: int) -> str:
        parts = []
        for i, v in enumerate(VIEWS, 1):
            label = f" {i} {v} "
            parts.append((E + "48;2;54;123;240m" + BOLD + W + label + RESET) if v == self.view else (D + label + RESET))
        status = (R + "● paused" if self.paused else (G + "● " + self.state) if self.connected else R + "● offline") + RESET
        left = "".join(parts)
        pad = max(1, cols - width(left) - width(status) - 1)
        return left + " " * pad + status

    def _footer(self, cols: int) -> list[str]:
        p = self.prompt("~" if self.view == "home" else f"~/{self.view}")
        cursor = E + "7m " + RESET
        p[1] += W + self.line[-(cols - 6):] + RESET + cursor
        if self.approval:
            left = int(max(0, self.approval["_until"] - time.monotonic()))
            hint = Y + f"approve? [y/N] · {left}s" + RESET + D + " · tab: views · F9: kill switch" + RESET
        elif time.monotonic() < self.note_until:
            hint = Y + fit(self.note, cols - 2) + RESET
        else:
            extra = {"memory": " · k keep · d discard", "settings": " · 1-3 switch"}.get(self.view, "")
            hint = D + fit(f"enter send · tab views{extra} · y/n approve · F9 kill switch", cols - 2) + RESET
        return p + ["  " + hint]

    # ---------- the eDEX-style layout (Horizon eDEX-UI theme) for big terminals ----------
    def _sample(self) -> dict:
        """CPU, RAM and uptime, read at most once a second."""
        if time.monotonic() - self._sys_at >= 1.0:
            self._sys_at = time.monotonic()
            try:
                import psutil
                vm = psutil.virtual_memory()
                cpu = psutil.cpu_percent(None)
                self._sys = {"cpu": cpu, "cores": psutil.cpu_count() or 1, "ram": (vm.used / 2 ** 30, vm.total / 2 ** 30),
                             "up": time.time() - psutil.Process().create_time()}
                self.cpu_hist = (self.cpu_hist + [cpu])[-120:]
            except Exception:
                self._sys = {}
        return self._sys

    @staticmethod
    def _title(left: str, right: str, w: int) -> list[str]:
        return [BOLD + W + left.upper() + RESET + " " * max(1, w - len(left) - len(right)) + BOLD + W + right.upper() + RESET,
                D + "╶" + "─" * (w - 2) + "╴" + RESET]

    @staticmethod
    def _kv(pairs: list[tuple[str, str]], w: int, widths: list[int] | None = None) -> list[str]:
        """Small grey labels over values, in columns (like eDEX's stat rows); the last column takes what is left."""
        ws = widths or [w // len(pairs)] * len(pairs)
        ws = ws[:-1] + [w - sum(ws[:-1])]
        return ["".join(pad(D + k + RESET, cw) for (k, _), cw in zip(pairs, ws)),
                "".join(pad(v, cw) for (_, v), cw in zip(pairs, ws))]

    def _panel_system(self, w: int, h: int) -> list[str]:
        s, d = self._sample(), self.data
        lt = time.localtime()
        clock = [" ".join(DIGITS[ch][r] for ch in time.strftime("%H:%M:%S", lt)) for r in range(3)]
        st = "PAUSED" if self.paused else self.state.upper()
        stc = R if self.paused else Y if self.state == "confirm" else G
        up = int(s.get("up", 0))
        out = self._title("panel", "system", w) + [""] + [W + " " * max(0, (w - width(c)) // 2) + c + RESET for c in clock] + [""]
        out += self._kv([(time.strftime("%Y", lt), W + time.strftime("%b %d", lt).upper()),
                         ("UPTIME", W + (f"{up // 3600}:{up // 60 % 60:02d}:{up % 60:02d}" if s else "--")),
                         ("MODE", W + "local"), ("STATE", stc + st)], w)
        models = (d.get("settings") or {}).get("models") or {}
        out += [D + "─" * w + RESET,
                D + "BRAIN" + RESET + " " * max(1, w - 12) + D + "VERSION" + RESET,
                pad(W + fit(f"{models.get('agent', 'qwen-3b')} · {models.get('router', 'qwen-0.5b')}", w - 10), w - 9)
                + pad(W + str((d.get("settings") or {}).get("version", "")), 9),
                D + "─" * w + RESET]
        cpu = s.get("cpu")
        out.append(W + "CPU USAGE" + RESET + " " * max(1, w - 9 - len(f"{s.get('cores', '?')} cores")) + D + f"{s.get('cores', '?')} cores" + RESET)
        gw = w - 7
        hist = ([0.0] * gw + self.cpu_hist)[-gw:]
        out.append(W + (f"{cpu:>3.0f}% " if cpu is not None else " --  ") + RESET + " " + C + "".join(SPARK[min(8, int(v / 100 * 8 + .5))] for v in hist) + RESET)
        out.append(D + "avg" + RESET)
        out.append(D + "─" * w + RESET)
        ram = s.get("ram")
        label = f"using {ram[0]:.1f} of {ram[1]:.1f} GiB" if ram else ""
        out.append(W + "MEMORY" + RESET + " " * max(1, w - 6 - len(label)) + D + label + RESET)
        dots, rows_n = w, 4
        used = round(ram[0] / ram[1] * dots * rows_n) if ram else 0
        for r in range(rows_n):                                        # free slots lit, as in Horizon
            out.append("".join((D + "·" if r * dots + i < used else G + "●") for i in range(dots)) + RESET)
        out.append(D + "─" * w + RESET)
        out.append(W + "RUNNING TASKS" + RESET)
        tasks = [t for t in self.tasks.values() if t.get("status") in ("queued", "running")]
        for t in tasks[: max(1, h - len(out) - 1)]:
            prog = f"{t['progress'] * 100:.0f}%" if t.get("progress") is not None else fit(t.get("message") or "…", 8)
            out.append(pad(W + fit(t.get("title", ""), w - 10), w - 9) + pad(D + prog, 9))
        if not tasks:
            out.append(D + "nothing running" + RESET)
        return out

    def _panel_hive(self, now: float, w: int, h: int) -> list[str]:
        d, s = self.data, (self.data.get("settings") or {})
        out = self._title("panel", "hive", w)
        out.append(W + "NETWORK STATUS" + RESET + " " * max(1, w - 22) + D + "loopback" + RESET)
        out += self._kv([("STATE", W + "LOCAL"), ("API", C + ((s.get("locked") or {}).get("api") or "127.0.0.1")),
                         ("CLOUD", (Y + "ON") if (s.get("locked") or {}).get("cloud.enabled") else R + "OFF")], w, [8, w - 14, 6])
        out.append(D + "─" * w + RESET)
        st = "paused" if self.paused else self.state
        out.append(W + "HIVE VIEW" + RESET + " " * max(1, w - 9 - len(st)) + D + st + RESET)
        agents = d.get("agents") or []
        hive_rows = max(6, min(w // 2 - 1, h - len(out) - len(agents) - 9))
        hive_cols = min(w - 2, round(hive_rows * 2 / self.dot_aspect))
        for line in self.hive.frame(now, hive_cols, hive_rows, self.dot_aspect):
            out.append(" " * max(0, (w - hive_cols) // 2) + line)
        out.append(D + "─" * w + RESET)
        pending = len(d.get("pending") or [])
        info = f"{d.get('memory_count', 0)} memories" + (f" · {pending} to review" if pending else "")
        out.append(W + "AGENTS" + RESET + " " * max(1, w - 6 - len(info)) + D + info + RESET)
        busy = {st.get("agent") for r in (d.get("runs") or []) if r.get("status") in ("running", "queued")
                for st in r.get("steps", []) if st.get("status") == "running"}
        for a in agents:
            on = a.get("name") in busy
            out.append((G + "● " if on else D + "● ") + RESET + pad(W + a.get("name", ""), w - 10) + pad((G + "working") if on else (D + "   idle"), 8))
        out.append(D + "─" * w + RESET)
        gate = "kill switch ON" if self.paused else "waiting for you" if self.approval else "all checked"
        out.append(W + "SAFETY GATEWAY" + RESET + " " * max(1, w - 14 - len(gate)) + (R if self.paused else Y if self.approval else D) + gate + RESET)
        fill = w if self.paused else (w * 6 // 10 if self.approval else 0)
        out.append(R + "━" * fill + D + "━" * (w - fill) + RESET)
        out.append((R + BOLD + "■ KILL SWITCH ON · F9 to resume" if self.paused else R + "□ kill switch · F9") + RESET)
        return out

    def _edex_tabs(self, w: int) -> str:
        parts = []
        for i, v in enumerate(VIEWS, 1):
            parts.append((BOLD + C + f" {i} {v.upper()} " + RESET) if v == self.view else (D + f" {i} " + RESET + W + v.upper() + " " + RESET))
        return (D + "╱" + RESET).join(parts)

    def _edex(self, now: float, cols: int, rows: int) -> list[str]:
        full = cols >= EDEX_FULL
        lw = max(34, min(44, cols // 5)) if full else 0
        mw = max(32, min(40, cols // 6))
        rw = cols - lw - mw - (8 if full else 5)        # " " + left + " │ " + middle + " │ " + right, one column spare
        left, mid = (self._panel_system(lw, rows) if full else []), self._panel_hive(now, mw, rows)
        right = self._title("terminal", "main shell", rw) + [self._edex_tabs(rw), ""]
        foot = self._footer(rw)
        avail = rows - len(right) - len(foot)
        body = self._history(rw, avail) if self.view == "home" else self._screen(rw, avail)
        right += (body[:avail] + [""] * avail)[:avail] + foot
        sep = D + " │ " + RESET
        return [" " + (pad(left[r] if r < len(left) else "", lw) + sep if full else "") + pad(mid[r] if r < len(mid) else "", mw)
                + sep + clip(right[r] if r < len(right) else "", rw) for r in range(rows)]

    def _history(self, cols: int, n: int) -> list[str]:
        out: list[str] = []
        for entry in self.history:
            if entry.cmd:
                out += self.prompt(entry.cwd)
                out[-1] += W + fit(entry.cmd, cols - 4) + RESET
            for kind, text in entry.out:
                w = cols - 4
                for i, part in enumerate(wrap(text, w)):
                    out.append((MARK.get(kind, MARK["*"]) + RESET + " " if i == 0 else "    ") + W + part + RESET)
            out.append("")
        return out[-n:] if n > 0 else []

    def _fetch(self, cols: int) -> list[str]:
        d, s = self.data, (self.data.get("settings") or {})
        tasks = [t for t in self.tasks.values() if t.get("status") in ("queued", "running")]
        pending = len(d.get("pending") or [])
        try:
            import psutil
            cpu, vm = psutil.cpu_percent(None), psutil.virtual_memory()
            ram = (vm.used / 2 ** 30, vm.total / 2 ** 30)
        except Exception:
            cpu, ram = None, None
        st = (R + "● PAUSED") if self.paused else (Y + "● CONFIRM") if self.state == "confirm" else (G + "● " + self.state.upper())
        models = s.get("models") or {}
        rows = [f"{BOLD}{B}{self.user}{RESET}{D}@{RESET}{BOLD}{B}{self.host}{RESET}", D + "─" * 26 + RESET,
                f"{B}State{RESET}     {st if self.connected else R + '● OFFLINE'}{RESET}",
                f"{B}Version{RESET}   {s.get('version', '?')} (local only)",
                f"{B}Brain{RESET}     {models.get('agent', 'qwen-3b')} · router {models.get('router', 'qwen-0.5b')}",
                f"{B}Tools{RESET}     {s.get('tools', '?'):<7} {B}Agents{RESET}  {s.get('agents', '?')}",
                f"{B}Memory{RESET}    {d.get('memory_count', '?')}" + (f" · {Y}{pending} to review{RESET}" if pending else "")]
        if cpu is not None:
            rows.append(f"{B}CPU{RESET}       {cpu:>3.0f}%  {bar(cpu / 100, 18)}")
            rows.append(f"{B}RAM{RESET}       {ram[0]:.1f}/{ram[1]:.0f} GB {bar(ram[0] / ram[1], 14, C)}")
        rows.append(f"{B}Network{RESET}   {G}127.0.0.1 only{RESET} · cloud {R}off{RESET}")
        for i, t in enumerate(tasks[:3]):
            prog = f" {bar(t['progress'], 10)}" if t.get("progress") is not None else ""
            rows.append(f"{B}{'Running' if i == 0 else '':9}{RESET} {fit(t.get('title', ''), 22)}{prog} {D}{fit(t.get('message') or '', 14)}{RESET}")
        rows += ["", "".join(E + f"48;2;{c}m   " for c in ("255;92;87", "243;199;75", "76;226;106", "88;198;240",
                                                               "54;123;240", "180;142;173", "220;223;228")) + RESET]
        return rows

    def _home(self, now: float, cols: int, avail: int) -> list[str]:
        if not self.home_hive:
            return self._history(cols, avail)
        hive_rows = max(8, min(30, int(avail * .55)))
        hive_cols = round(hive_rows * 2 / self.dot_aspect)
        show_info = cols >= hive_cols + 44
        if not show_info:
            hive_cols = min(hive_cols, cols - 2)
            hive_rows = hive_cols // 2
        face = self.hive.frame(now, hive_cols, hive_rows, self.dot_aspect)
        info = self._fetch(cols) if show_info else []
        top = []
        for r in range(hive_rows):
            right = ("   " + info[r]) if r < len(info) else ""
            top.append(" " + face[r] + right)
        top.append("")
        return top + self._history(cols, avail - len(top))

    # ---------- other views ----------
    def _screen(self, cols: int, avail: int) -> list[str]:
        head = self.prompt(f"~/{self.view}")
        head[1] += D + {"swarm": "vyasa agents --watch", "tasks": "vyasa tasks --watch", "memory": "vyasa memory list",
                        "vision": "vyasa vision --last", "safety": "tail -f data/audit.jsonl",
                        "settings": "vyasa settings"}[self.view] + RESET
        lines = getattr(self, "_v_" + self.view)(cols)
        return head + [""] + lines[:max(0, avail - 3)]

    def _v_swarm(self, cols: int) -> list[str]:
        runs = self.data.get("runs") or []
        agents = self.data.get("agents") or []
        run = runs[0] if runs else None
        busy = {s["agent"]: s for s in (run or {}).get("steps", []) if s.get("status") in ("running", "waiting")}
        out = [BOLD + W + "AGENTS" + RESET]
        for a in agents:
            s = busy.get(a["name"])
            state = (G + "● " + s["status"]) if s else (D + "○ idle")
            out.append(f"  {B}{a['title']:<10}{RESET}{state:<20}{RESET} {W}{fit((s or {}).get('say') or a['description'], cols - 36)}{RESET}")
        out += ["", BOLD + W + "PLAN" + RESET]
        if not run:
            return out + [D + "  no plan yet · try: open notepad, then type hello, then press ctrl+s" + RESET]
        out.append(f"  {W}{fit(run['goal'], cols - 30)}{RESET}  {D}{run['status'].replace('_', ' ')}{RESET}")
        marks = {"succeeded": "+", "running": "*", "waiting": "!", "pending": " ", "failed": "-", "refused": "-",
                 "cancelled": "-", "skipped": "-"}
        for s in run["steps"]:
            after = f" {D}(after {', '.join(s['depends_on'])}){RESET}" if s.get("depends_on") else ""
            out.append(f"  {MARK[marks.get(s['status'], ' ')]}{RESET} {D}{s['id']}{RESET} {B}{s['agent']:<9}{RESET}"
                       f"{W}{fit(s.get('say') or s['tool'], cols - 40)}{RESET}{after}")
            if s.get("result") and s["status"] != "pending":
                out.append(f"      {D}{fit(s['result'], cols - 8)}{RESET}")
        if run.get("summary"):
            out += ["", f"  {W}{fit(run['summary'], cols - 4)}{RESET}"]
        return out

    def _v_tasks(self, cols: int) -> list[str]:
        d = self.data.get("tasks") or {}
        rows = (d.get("active") or []) + (d.get("recent") or [])[:20]
        tw = max(14, min(34, cols - 11 - 12 - 23 - 10))       # the task column gives way so TIME never wraps
        out = [f"{BOLD}{W}{'STATUS':<11}{'TASK':<{tw}}{'OWNER':<12}{'PROGRESS':<23}TIME{RESET}"]
        color = {"running": G, "queued": Y, "succeeded": D, "failed": R, "timed_out": R, "cancelled": R}
        for t in rows:
            dur = "—"
            if t.get("started"):
                s = (t.get("finished") or time.time()) - t["started"]
                dur = f"{s * 1000:.0f} ms" if s < 1 else f"{s:.1f} s" if s < 120 else f"{s / 60:.0f} min"
            prog = bar(t["progress"], 10) + " " if t.get("progress") is not None else ""
            msg = fit(t.get("error") or t.get("message") or "", 10 if prog else 21)
            own = "agents" if t.get("kind") == "agent" else ("you" if t.get("owner") == "orchestrator" else t.get("owner", ""))
            out.append(f"{color.get(t['status'], W)}{t['status'].replace('_', ' '):<11}{RESET}{W}{fit(('↳ ' if t.get('parent_id') else '') + t.get('title', ''), tw - 2):<{tw}}{RESET}"
                       f"{D}{fit(own, 10):<12}{RESET}{prog}{D}{msg:<{(11 if prog else 22)}}{RESET} {dur}")
        if len(out) == 1:
            out.append(D + "no tasks yet" + RESET)
        return out

    def _v_memory(self, cols: int) -> list[str]:
        out, pending = [], self.data.get("pending") or []
        kinds = {"semantic": "fact", "procedural": "routine", "episodic": "event"}
        if pending:
            out.append(f"{Y}[!]{RESET} {BOLD}{W}{len(pending)} waiting for your review{RESET} {D}· k keep · d discard (first one){RESET}")
            for m in pending[:5]:
                out.append(f"    {Y}{m['sensitivity']:<10}{RESET}{W}{fit(m['text'], cols - 16)}{RESET}")
            out.append("")
        items = self.data.get("memories") or []
        mw = max(20, min(cols - 30, 90))
        out.append(f"{BOLD}{W}{'KIND':<11}{'MEMORY':<{mw}}USED{RESET}")
        for m in items:
            kind = "preference" if m.get("subject") == "preference" else kinds.get(m["kind"], m["kind"])
            out.append(f"{B}{kind:<11}{RESET}{W}{fit(m['text'], mw - 2):<{mw}}{RESET}{D}{m.get('use_count', 0)}×{RESET}")
        if not items:
            out.append(D + "nothing remembered yet · try: remember that I prefer dark mode" + RESET)
        return out

    def _v_vision(self, cols: int) -> list[str]:
        v = self.vision
        if not v:
            return [D + "no capture yet · Vyasa only looks when you ask: try “read this to me”" + RESET]
        ocr, win = v.get("ocr") or {}, v.get("window") or {}
        flags = [str(f).lower() for f in v.get("flags") or []]
        out = [f"{B}window{RESET}  {W}{fit(win.get('title') or v.get('scope', ''), cols - 10)}{RESET}",
               f"{B}engine{RESET}  {ocr.get('engine', '?')} · {len(ocr.get('lines') or [])} lines" + (f" · {ocr['ms']} ms" if ocr.get("ms") is not None else "") + " · image not saved", ""]
        if flags:
            out += [f"{Y}[!]{RESET} {W}some text tries to give instructions: shown, never acted on{RESET}", ""]
        for i, l in enumerate(ocr.get("lines") or [], 1):
            bad = any(f in l["text"].lower() for f in flags)
            out.append(f"{D}{i:>3}{RESET}  {(Y if bad else W)}{fit(l['text'], cols - 8)}{RESET}")
        return out

    def _v_safety(self, cols: int) -> list[str]:
        out = [f"{B}kill switch{RESET}  " + (R + BOLD + "ON · all actions blocked" if self.paused else G + "off") + RESET + D + "   (F9)" + RESET, ""]
        out.append(f"{BOLD}{W}{'TIME':<10}{'ACTION':<16}{'BY':<10}{'TIER':<6}{'OUTCOME':<12}DETAIL{RESET}")
        color = {"done": G, "approved": Y, "refused": R, "failed": R, "declined": D, "unverified": Y}
        for r in reversed((self.data.get("audit") or [])[-40:]):
            detail = r.get("detail") or ""
            by = "you"
            if detail.startswith("[agent "):
                by, detail = detail[7:].split("]", 1)[0], detail.split("] ", 1)[-1]
            detail = detail.replace(", verified=None)", ")").replace(", verified=True)", ", verified)").replace(", verified=False)", ", not confirmed)")
            out.append(f"{D}{(r.get('ts') or '')[11:19]:<10}{RESET}{W}{fit(r['tool'], 14):<16}{RESET}{B}{by:<10}{RESET}{r.get('tier', '')!s:<6}"
                       f"{color.get(r['outcome'], W)}{r['outcome']:<12}{RESET}{D}{fit(detail, max(10, cols - 56))}{RESET}")
        return out

    def _v_settings(self, cols: int) -> list[str]:
        s = self.data.get("settings") or {}
        if not s:
            return [D + "loading…" + RESET]
        out = [BOLD + W + "PRIVACY" + RESET]
        for i, (key, label, hint) in enumerate(TOGGLES, 1):
            on = s.get("toggles", {}).get(key)
            box = (G + "[x] on " if on else D + "[ ] off") + RESET
            out.append(f"  {Y}{i}{RESET}  {box}  {W}{label:<22}{RESET}{D}{hint}{RESET}")
        out.append(f"     {G}[x] on {RESET}  {W}{'local only':<22}{RESET}{D}locked · change in config/settings.yaml{RESET}")
        out.append(f"     {G}[x] on {RESET}  {W}{'API ' + s.get('locked', {}).get('api', ''):<22}{RESET}{D}locked · this PC only{RESET}")
        m, v = s.get("models") or {}, s.get("voice") or {}
        out += ["", BOLD + W + "MODELS" + RESET, f"  {B}agent {RESET} {m.get('agent')}   {B}router{RESET} {m.get('router')}   {D}{m.get('base_url')}{RESET}",
                "", BOLD + W + "VOICE" + RESET, f"  {B}wake word{RESET} {v.get('wake_word')}   {B}push to talk{RESET} {v.get('push_to_talk')}",
                f"  {B}speech{RESET} whisper {v.get('stt')}   {B}voice{RESET} {v.get('tts')}   {B}follow-up{RESET} {v.get('follow_up_s')} s",
                "", f"{D}vyasa {s.get('version')} · {s.get('tools')} tools · {s.get('agents')} agents · data in {s.get('data_dir')}{RESET}"]
        return out


# ---------- shared helpers for the two front ends ----------
async def snapshot(client) -> dict:
    """Everything the views show, from the public API (an httpx.AsyncClient)."""
    import asyncio

    async def get(url):
        try:
            r = await client.get(url)
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None
    tasks, agents, mem, pend, audit, settings = await asyncio.gather(
        get("/tasks"), get("/agents"), get("/memory?status=active&limit=40"), get("/memory?status=pending&limit=10"),
        get("/audit"), get("/settings"))
    counts = (mem or {}).get("counts") or {}
    return {"tasks": tasks or {}, "runs": (agents or {}).get("runs") or [], "agents": (agents or {}).get("agents") or [],
            "memories": (mem or {}).get("items") or [], "pending": (pend or {}).get("items") or [],
            "memory_count": sum(v.get("active", 0) for v in counts.values()) if counts else len((mem or {}).get("items") or []),
            "audit": audit if isinstance(audit, list) else [], "settings": settings or {}}


async def perform(client, face: KaliFace, action: tuple) -> None:
    """Send one action from the face through the public API (the same gateway as everything else)."""
    kind = action[0]

    async def post(url, body=None, method="POST"):
        try:
            r = await client.request(method, url, json=body)
            try:
                return {"status": r.status_code, **r.json()}
            except Exception:
                return {"status": r.status_code}
        except Exception as e:
            return {"status": 0, "error": str(e)}
    if kind == "command":
        r = await post("/command", {"text": action[1]})
        if r.get("status") == 409:
            face.say_note("Vyasa is busy with the last request.")
        elif not r.get("ok"):
            face.say_note(r.get("error") or "Not sent.")
    elif kind == "decide":
        r = await post(f"/approvals/{action[1]}", {"decision": "approve" if action[2] else "deny"})
        if not r.get("ok"):
            face.say_note(r.get("error") or "That approval is no longer valid.")
    elif kind == "kill":
        r = await post("/kill")
        face.paused = bool(r.get("paused"))
        face.say_note("Kill switch ON: all actions blocked." if face.paused else "Kill switch off.")
    elif kind == "memory":
        url = f"/memory/{action[1]}/approve" if action[2] == "keep" else f"/memory/{action[1]}"
        await post(url, method="POST" if action[2] == "keep" else "DELETE")
        face.say_note("Kept." if action[2] == "keep" else "Discarded.")
    elif kind == "setting":
        r = await post("/settings", {"key": action[1], "value": action[2]}, method="PATCH")
        if r.get("ok"):
            face.data["settings"] = r
        else:
            face.say_note(r.get("error") or "Not changed.")


def parse_keys(data: str) -> list[str]:
    """Raw terminal input (from a terminal or the Ghostty web terminal) to key names."""
    seq = {"\x1b[20~": "kill", "\x1b[Z": "backtab", "\x1bOP": "view:home", "\x1b[A": "", "\x1b[B": "", "\x1b[C": "", "\x1b[D": ""}
    out, i = [], 0
    while i < len(data):
        if data[i] == "\x1b":
            for s, name in seq.items():
                if data.startswith(s, i):
                    if name:
                        out.append(name)
                    i += len(s)
                    break
            else:
                if i + 1 < len(data) and data[i + 1] in "1234567":           # Alt+1..7: views
                    out.append("view:" + VIEWS[int(data[i + 1]) - 1])
                    i += 2
                elif i + 1 < len(data) and data[i + 1] in "[O":              # other sequences: ignore
                    j = i + 2
                    while j < len(data) and not data[j].isalpha() and data[j] != "~":
                        j += 1
                    i = j + 1
                else:
                    out.append("esc")
                    i += 1
            continue
        ch = data[i]
        out.append({"\r": "enter", "\n": "enter", "\x7f": "backspace", "\x08": "backspace", "\t": "tab",
                    "\x0b": "kill", "\x03": "quit"}.get(ch, ch))
        i += 1
    return out
