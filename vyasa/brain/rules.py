"""Tier 1 of the brain: instant pattern rules for the most common commands. No LLM at all."""
from __future__ import annotations

import math
import re
from typing import Callable

_PREFIX = re.compile(r"^(?:(?:hey|hi|hello|ok|okay)\W+)?(?:vyasa|vyaasa|vyas|viasa|via sa)\b\W*"
                     r"|^(?:please|could you|can you|would you|will you)\s+")
_SUFFIX = re.compile(r"\s*(please|for me|now|right now)$")

WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
         "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
         "a": 1, "an": 1, "half": 0}


def normalize(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[!?]", "", t).rstrip(".,").strip()
    t = t.replace("%", " percent")
    for _ in range(3):
        t = _PREFIX.sub("", t).strip()
        t = _SUFFIX.sub("", t).strip()
    return re.sub(r"\s+", " ", t)


def num_f(s: str) -> float:
    """'25' -> 25, 'twenty five' -> 25, 'one hundred' -> 100, 'half an' -> 0.5, 'one and a half' -> 1.5."""
    s = s.strip()
    try:
        return float(s)
    except ValueError:
        pass
    words = s.replace("-", " ").split()
    frac = 0.0
    if "half" in words:                       # "half an (hour)", "one and a half", "two and a half"
        i = words.index("half")
        frac = 0.5
        before, after = words[:i], words[i + 1:]
        while before and before[-1] in ("a", "an", "and"):
            before.pop()
        while after and after[0] in ("a", "an"):
            after.pop(0)
        words = before + after
    total = 0.0
    for w in words:
        if w == "hundred":
            total = max(total, 1) * 100
        else:
            total += WORDS.get(w, 0)
    return total + frac


def num(s: str) -> int:
    return int(round(num_f(s)))


Rule = tuple[re.Pattern, str, Callable[[re.Match], dict]]
NUM = r"(\d+(?:\.\d+)?|[a-z]+(?:[ -][a-z]+)*?)"

RULES: list[Rule] = [
    # voices (before "switch to <window>")
    (re.compile(r"^(?:switch|change|go|turn)(?: back)? to (?:the |a |your )?(.+?) voice$|^(?:use|try) (?:the |a |your )?(.+?) voice$"
                r"|^(?:speak|talk) (?:as|like|in) (?:the |a )?(.+?)(?: voice)?$"), "switch_voice",
     lambda m: {"voice": next(g for g in m.groups() if g)}),
    (re.compile(r"^(?:what|which) voices? (?:do you have|can you (?:do|use)|are there)$|^list (?:your |the )?voices$"),
     "list_voices", lambda m: {}),
    # "switch to sarah", "use harry", "change to maya": a bare voice name (an app or window name still goes on below)
    (re.compile(r"^(?:switch|change|go)(?: back)? to (.+)$|^use (.+)$"), "switch_voice",
     lambda m: (lambda k: {"voice": k} if k else None)(_voice_name(next(g for g in m.groups() if g)))),
    # "write a packing list for goa in notepad", "make a note called ideas: buy milk"
    (re.compile(r"^(?:write|make|create|jot down) (?:me )?(?:a |an )?(.+?) (?:in|into|on|as) (?:a )?(?:notepad|new note|"
                r"text file|new file|file|note)(?: called (.+))?$"), "write_file",
     lambda m: {"about": m.group(1), "name": m.group(2) or "", "open": True}),
    (re.compile(rf"^(?:set |turn )?(?:the )?volume (?:to |at )?{NUM}(?: percent)?$"), "set_volume",
     lambda m: {"level": num(m.group(1))}),
    (re.compile(r"^(?:turn (?:it |the volume )?up|volume up|louder|increase (?:the )?volume)$"),
     "change_volume", lambda m: {"delta": 10}),
    (re.compile(r"^(?:turn (?:it |the volume )?down|volume down|quieter|decrease (?:the )?volume|lower (?:the )?volume)$"),
     "change_volume", lambda m: {"delta": -10}),
    (re.compile(r"^(?:mute|mute (?:the )?(?:sound|audio|speakers|volume))$"), "mute", lambda m: {"on": True}),
    (re.compile(r"^(?:unmute|unmute (?:the )?(?:sound|audio|speakers))$"), "mute", lambda m: {"on": False}),
    (re.compile(r"^(?:play|pause|resume)(?: (?:the )?(?:music|song|video|it))?$"), "media_key",
     lambda m: {"key": "play_pause"}),
    (re.compile(r"^(?:next|skip)(?: (?:song|track|one))?$|^skip (?:this )?(?:song|track)$"), "media_key",
     lambda m: {"key": "next"}),
    (re.compile(r"^previous(?: (?:song|track))?$|^go back a (?:song|track)$"), "media_key",
     lambda m: {"key": "previous"}),
    (re.compile(rf"^(?:set )?(?:the )?(?:screen )?brightness (?:to |at )?{NUM}(?: percent)?$"),
     "set_brightness", lambda m: {"level": num(m.group(1))}),
    (re.compile(r"^(?:what(?:'s| is) the time|what time is it|time|what(?:'s| is) the date|what day is it)$"),
     "get_time", lambda m: {}),
    (re.compile(r"^(?:system status|status report|how(?:'s| is) my (?:pc|computer|system|ram|memory|cpu|battery)(?: doing)?|how much (?:ram|memory|battery)(?: is left| do i have)?)$"),
     "system_status", lambda m: {}),
    (re.compile(r"^lock(?: the)? (?:pc|computer|screen|laptop)$|^lock it$"), "lock_pc", lambda m: {}),
    (re.compile(rf"^(?:shut ?down|turn off)(?: the)?(?: pc| computer| laptop)?(?: in {NUM} minutes?)?$"),
     "shutdown", lambda m: {"minutes": math.ceil(num_f(m.group(1))) if m.group(1) else 0}),
    (re.compile(r"^restart(?: the)?(?: pc| computer| laptop)?$|^reboot$"), "restart", lambda m: {}),
    (re.compile(r"^(?:cancel|abort|stop) (?:the )?(?:shutdown|restart)$"), "cancel_shutdown", lambda m: {}),
    (re.compile(r"^(?:go to sleep|sleep mode|put (?:the )?(?:pc|computer) to sleep)$"), "sleep_pc", lambda m: {}),
    (re.compile(rf"^(?:set |start )?(?:a )?timer (?:for )?{NUM} (minutes?|seconds?|hours?)(?: (?:for|called) (.+))?$"),
     "set_timer", lambda m: _timer(m)),
    (re.compile(rf"^(?:set |start )?(?:a )?{NUM} (minutes?|seconds?|hours?) timer(?: (?:for|called) (.+))?$"),
     "set_timer", lambda m: _timer(m)),
    (re.compile(r"^(?:remember|don't forget|keep in mind|learn)(?: that)?[:,]? .+$"), "remember",
     lambda m: {"text": m.string}),
    (re.compile(r"^(?:what do you (?:know|remember)(?: about (?:me|myself))?|what have you (?:learned|remembered) about me)$"),
     "recall", lambda m: {"query": ""}),
    (re.compile(r"^what do you (?:know|remember) about (.+)$"), "recall", lambda m: {"query": m.group(1)}),
    (re.compile(r"^forget (?:that |about |what i said about |everything about |that i )?(.+)$"), "forget",
     lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:review (?:my )?memor(?:y|ies)|show (?:me )?(?:the )?memory review|any memories to review)$"),
     "review_memories", lambda m: {}),
    (re.compile(r"^export (?:my |all )?memor(?:y|ies)$"), "export_memory", lambda m: {}),
    (re.compile(r"^(?:browse to|surf to|(?:open|go to) (.+?) in (?:your|the|vyasa's) browser)(?: (.+))?$"),
     "browse", lambda m: {"url": m.group(1) or m.group(2) or ""}),
    (re.compile(r"^read (?:the |this )?(?:web ?page|browser page|page in (?:your|the) browser|your browser)$"),
     "read_page", lambda m: {}),
    (re.compile(r"^close (?:your|the|vyasa's) browser$"), "close_browser", lambda m: {}),
    (re.compile(r"^(click|tap|press) (?:on )?(?:the )?(.+?)(?: button| link| tab| checkbox| menu)?( on the page| in (?:the|your|vyasa's) browser)?$"),
     "click", lambda m: None if m.group(1) == "press" and _is_keys(m.group(2))     # "press enter" = keys,
     and not re.search(r" (?:button|link|tab|checkbox|menu)(?: on the page| in .+ browser)?$", m.string)   # "press the delete button" = click
     else {"target": m.group(2), "where": "browser" if m.group(3) else "app"}),
    (re.compile(r"^(?:tick|check|untick|uncheck) (?:the )?(.+?)(?: box| checkbox)?( on the page| in (?:the|your|vyasa's) browser)?$"),
     "click", lambda m: {"target": m.group(1), "where": "browser" if m.group(2) else "app"}),
    (re.compile(r"^type (.+?) (?:into|in) (?:the )?(.+?)(?: box| field)?( on the page| in (?:the|your|vyasa's) browser)?( and (?:press enter|submit|search))?$"),
     "type_text", lambda m: {"text": m.group(1), "field": m.group(2), "where": "browser" if m.group(3) else "app",
                             "submit": bool(m.group(4))}),
    (re.compile(r"^type (.+?)( and (?:press enter|submit))?$"), "type_text",
     lambda m: {"text": m.group(1), "submit": bool(m.group(2))}),
    (re.compile(r"^press (.+?)( on the page| in (?:the|your|vyasa's) browser)?$"), "press_keys",
     lambda m: {"keys": m.group(1), "where": "browser" if m.group(2) else "app"}),
    (re.compile(r"^scroll (up|down)(?: a (?:lot|bit|little))?( on the page| in (?:the|your|vyasa's) browser)?$"),
     "scroll", lambda m: {"direction": m.group(1), "where": "browser" if m.group(2) else "app"}),
    (re.compile(r"^(?:switch to|bring up|focus(?: on)?) (?!(?:dark|light) (?:mode|theme)$)(?:the )?(.+?)(?: window)?$"), "switch_to",
     lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:what can i click|what (?:buttons|controls) (?:are there|do you see|can you see)|list (?:the )?controls)( on the page| in (?:the|your|vyasa's) browser)?$"),
     "list_controls", lambda m: {"where": "browser" if m.group(1) else "app"}),
    (re.compile(r"^(?:read (?:this|that|it|the screen|my screen|the whole screen|the window|this window|this page|the page)(?: to me| out| aloud| out loud)?|what does (?:this|it|the screen) say)$"),
     "read_screen", lambda m: {"scope": "screen"} if "screen" in m.string else {}),
    (re.compile(r"^(?:what(?:'s| is) (?:this|that) error|explain (?:this|that)(?: error| screen| window| page)?|what(?:'s| is) wrong (?:here|with this(?: page| window| screen)?)|what am i looking at|what(?:'s| is) on (?:my|the) screen|summari[sz]e (?:this|the) (?:page|window|screen|article)|help me (?:debug|fix) this(?: error)?)$"),
     "explain_screen", lambda m: {"question": m.string, **({"scope": "screen"} if "screen" in m.string else {})}),
    (re.compile(r"^(?:what(?:'s| is) open(?: on my (?:pc|computer))?|what windows are open|list (?:the |my )?(?:open )?windows|which apps are open)$"),
     "list_windows", lambda m: {}),
    (re.compile(r"^(?:cancel|stop|delete) (?:the |my |all |all the )?timers?$"), "cancel_tasks",
     lambda m: {"kind": "timer"}),
    (re.compile(r"^(?:cancel|stop) (?:all )?(?:background )?tasks$"), "cancel_tasks", lambda m: {"kind": "all"}),
    (re.compile(r"^(?:what are you (?:doing|working on)|what(?:'s| is) running|(?:list |show )?(?:my |active )?(?:tasks|timers)|any timers(?: running)?|how long (?:is )?left(?: on (?:the|my) timer)?)$"),
     "list_tasks", lambda m: {}),
    (re.compile(r"^(?:take a note|note|make a note|write down)[:,]? (?:that )?(.+)$"), "add_note",
     lambda m: {"text": m.group(1)}),
    (re.compile(r"^add (.+?) to (?:my )?(?:to-?do|to do|todo) ?(?:list)?$"), "add_todo",
     lambda m: {"text": m.group(1)}),
    (re.compile(r"^(?:what(?:'s| is) on my (?:to-?do|to do|todo) ?(?:list)?|read (?:my )?(?:to-?do|to do|todo) ?(?:list)?|my (?:to-?do|to do|todo)s?)$"),
     "list_todos", lambda m: {}),
    (re.compile(r"^(?:search|google|look up)(?: for)? (.+)$"), "web_search", lambda m: {"query": m.group(1)}),
    (re.compile(r"^(?:open|go to|visit) ((?:https?://)?[\w-]+(?:\.| dot )[a-z]{2,}(?:/\S*)?)$"), "open_url",
     lambda m: {"url": m.group(1)}),
    # ---- Windows settings ----
    (re.compile(r"^(?:turn |switch )?(on|off) (?:the )?dark mode$|^(?:turn |switch )?(?:the )?dark mode (on|off)$"),
     "set_dark_mode", lambda m: {"on": (m.group(1) or m.group(2)) == "on"}),
    (re.compile(r"^(?:switch|change|go) to (dark|light) (?:mode|theme)$|^(?:enable|use) (dark|light) mode$"), "set_dark_mode",
     lambda m: {"on": (m.group(1) or m.group(2)) == "dark"}),
    (re.compile(r"^(?:turn|switch) (on|off) (?:the |my )?(wi-?fi|wifi|wireless|bluetooth)$"), "set_wireless",
     lambda m: {"radio": "bluetooth" if "blue" in m.group(2) else "wifi", "on": m.group(1) == "on"}),
    (re.compile(r"^(?:turn|switch) (?:the |my )?(wi-?fi|wifi|wireless|bluetooth) (on|off)$"), "set_wireless",
     lambda m: {"radio": "bluetooth" if "blue" in m.group(1) else "wifi", "on": m.group(2) == "on"}),
    (re.compile(r"^(?:open|show|go to) (?:the |my )?(.+?) settings$"), "open_settings", lambda m: {"page": m.group(1)}),
    # ---- windows ----
    (re.compile(r"^(minimi[sz]e|maximi[sz]e|restore)(?: (?:the |this )?window| (?:the )?(.+?)(?: window)?)?$"), "window",
     lambda m: {"action": m.group(1).replace("s", "z") if m.group(1).startswith(("minimis", "maximis")) else m.group(1),
                **({"app": m.group(2)} if m.group(2) else {})}),
    (re.compile(r"^snap (?:(?:the |this )?window |(?:the )?(.+?) )?(?:to (?:the )?)?(left|right)$"), "window",
     lambda m: {"action": "snap_" + m.group(2), **({"app": m.group(1)} if m.group(1) else {})}),
    (re.compile(r"^move (?:(?:this|the) window|(?:the )?(.+?)) to (?:the )?(?:other|next|second) (?:screen|monitor|display)$"),
     "window", lambda m: {"action": "next_screen", **({"app": m.group(1)} if m.group(1) else {})}),
    (re.compile(r"^(?:show|go to) (?:the |my )?desktop$|^minimi[sz]e (?:everything|all(?: windows)?)$"), "window",
     lambda m: {"action": "show_desktop"}),
    (re.compile(r"^force (?:close|quit|kill|stop) (.+)$"), "end_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:the )?(.+?) (?:is|has) (?:frozen|stuck|hung|not responding|stopped responding)$"), "end_app",
     lambda m: {"name": m.group(1)}),
    # ---- allowlisted commands (before "run X" opens an app) ----
    (re.compile(r"^run (?:the command )?((?:git|python|pip|npm|pytest)\b.*?)(?: in (?:the |my )?([\w .-]+?)(?: folder| project)?)?$"),
     "run_command", lambda m: {"command": m.group(1), **({"folder": m.group(2)} if m.group(2) else {})}),
    # ---- files and folders ----
    (re.compile(r"^(?:create|make) (?:a )?(?:new )?folder (?:called |named )?(.+?)(?: (?:in|on|inside) (?:the |my )?(.+?))?$"),
     "create_folder", lambda m: {"name": m.group(1), **({"folder": m.group(2)} if m.group(2) else {})}),
    (re.compile(r"^(?:what(?:'s| is) in|list|show(?: me)?) (?:my |the )?(downloads|documents|desktop|projects|pictures|music|videos)(?: folder)?$"),
     "list_folder", lambda m: {"folder": m.group(1)}),
    (re.compile(r"^(?:find|locate|search for) (?:the |my )?(?:file|folder|document) (?:called |named )?(.+)$|^(?:find|locate|where(?:'s| is)) (?:the |my )?([\w .-]+\.[a-z0-9]{2,5})$"),
     "find_file", lambda m: {"name": m.group(1) or m.group(2)}),
    (re.compile(r"^rename (?:the )?(?:file |folder )?(.+?) to (.+)$"), "rename_file",
     lambda m: {"path": m.group(1), "new_name": m.group(2)}),
    (re.compile(r"^(move|copy) (?:the )?(?:file |folder )?(.+?) (?:to|into) (?:the |my )?(.+?)(?: folder)?$"), "move_file",
     lambda m: {"path": m.group(2), "folder": m.group(3), "_tool": m.group(1) + "_file"}),
    (re.compile(r"^(?:delete|remove|trash|bin) (?:the )?(?:file |folder )?(.+?)(?: from (?:the |my )?(.+?)(?: folder)?)?$"), "delete_file",
     lambda m: {"path": m.group(1) + (f" in {m.group(2)}" if m.group(2) else "")}),
    (re.compile(r"^open (?:the )?(?:file |document )?([\w .()-]+\.[a-z0-9]{2,5})(?: (?:in|from) (?:the |my )?(.+?)(?: folder)?)?$"), "open_file",
     lambda m: {"path": m.group(1) + (f" in {m.group(2)}" if m.group(2) else "")}),
    (re.compile(r"^(?:open|launch|start|run) (?:my |the )?(.+?) folder$"), "open_folder",
     lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:open|launch|start|run) (.+)$"), "open_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(.+?) (?:kholo|khol do|open karo|chalu karo)$"), "open_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(?:close|quit|exit|kill) (.+)$"), "close_app", lambda m: {"name": m.group(1)}),
    (re.compile(r"^(.+?) band karo$"), "close_app", lambda m: {"name": m.group(1)}),
]


_KEY_WORDS = {"enter", "escape", "esc", "tab", "space", "backspace", "delete", "home", "end", "up", "down",
              "left", "right", "pageup", "pagedown", "page up", "page down"}


def _is_keys(s: str) -> bool:
    """'press ctrl+s' / 'press enter' are key presses, not clicks on a control called 'enter'."""
    t = s.lower().strip()
    return "+" in t or t in _KEY_WORDS or bool(re.fullmatch(r"f(?:[1-9]|1[0-2])", t))


def _timer(m: re.Match) -> dict:
    n, unit = num_f(m.group(1)), m.group(2)
    secs = round(n * (3600 if unit.startswith("hour") else 60 if unit.startswith("minute") else 1))
    args = {"minutes": secs // 60, "seconds": secs % 60}
    if m.lastindex and m.lastindex >= 3 and m.group(3):
        args["label"] = m.group(3)
    return args


STOP_WORDS = {"stop", "stop it", "cancel", "never mind", "nevermind", "forget it", "shut up", "quiet",
              "stop everything", "be quiet", "thats all", "that's all", "nothing"}


def is_stop(text: str) -> bool:
    return normalize(text) in STOP_WORDS


_KEEP_CASE = ("text", "query", "label", "target", "field", "path", "new_name", "command", "folder")
_KEEP_CASE_FOR = {"create_folder": ("name",)}           # a new folder's name keeps your capitals; app names don't


def _restore_case(original: str, value: str) -> str:
    """Rules match on lowercased text; give free-text values back their original capitals."""
    i = original.lower().find(value)
    return original[i:i + len(value)] if i >= 0 else value


def _voice_name(text: str) -> str | None:
    from ..voice.presets import is_voice_name
    return is_voice_name(text)


def match(text: str) -> tuple[str, dict] | None:
    t = normalize(text)
    for pattern, tool, build in RULES:
        m = pattern.match(t)
        if m:
            args = build(m)
            if args is None:              # the rule declined (e.g. "press enter" is keys, not a click)
                continue
            tool = args.pop("_tool", tool)
            for k in _KEEP_CASE + _KEEP_CASE_FOR.get(tool, ()):
                if isinstance(args.get(k), str):
                    args[k] = _restore_case(text, args[k])
            return tool, args
    return None
