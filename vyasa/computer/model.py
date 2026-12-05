"""Shared shapes for UI elements and a fingerprint that pins an approved target."""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass, field


class ControlError(Exception):
    """A control action that can't be done. The message is safe to speak."""


@dataclass
class Element:
    name: str
    control_type: str                                   # Button, Edit, MenuItem, link, textbox ...
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)      # left, top, right, bottom (screen pixels)
    enabled: bool = True
    is_password: bool = False
    value: str = ""
    automation_id: str = ""
    handle: object = field(default=None, repr=False, compare=False)   # backend object

    def fingerprint(self, window_title: str = "") -> str:
        """Identity of this exact control. Approval is bound to it, so if the screen changes
        between "confirm" and the click, the action is refused instead of hitting something else."""
        blob = f"{window_title}|{self.control_type}|{self.name}|{self.automation_id}|{self.rect}"
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    def label(self) -> str:
        kind = self.control_type.lower().replace("edit", "text box").replace("textbox", "text box")
        return f"“{self.name}” {kind}".strip() if self.name else kind

    def public(self) -> dict:
        return {"name": self.name, "type": self.control_type, "rect": list(self.rect),
                "enabled": self.enabled, "password": self.is_password}


CLICKABLE = {"button", "menuitem", "hyperlink", "link", "checkbox", "radiobutton", "tabitem", "listitem",
             "treeitem", "splitbutton", "combobox", "menu", "option", "tab", "switch", "dataitem"}
TYPABLE = {"edit", "textbox", "document", "combobox", "searchbox", "spinbutton"}


def best_match(query: str, elements: list[Element], kinds: set[str] | None = None) -> list[Element]:
    """Exact name first, then starts-with, then close spelling. Returns every candidate at the
    best level, so the caller can refuse when more than one control fits."""
    q = " ".join(query.lower().split())
    pool = [e for e in elements if e.name and (kinds is None or e.control_type.lower() in kinds)]
    for level in (lambda n: n == q, lambda n: n.startswith(q) or q.startswith(n) and len(n) > 2,
                  lambda n: q in n):
        hits = [e for e in pool if level(" ".join(e.name.lower().split()))]
        if hits:
            return hits
    names = {e.name.lower(): e for e in pool}
    close = difflib.get_close_matches(q, list(names), n=3, cutoff=0.8)
    return [names[c] for c in close]
