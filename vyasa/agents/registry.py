"""The agents and the tools each may use. Delegation can only narrow what a step may do.

Never delegated to any agent (you must ask for them directly): shutdown, restart, sleep,
forgetting or exporting memories, cancelling tasks, deleting files, running commands, force-closing apps
and switching Wi-Fi or Bluetooth (a plan the model made can't do those). Tier 3 actions stay refused everywhere.
"""
from __future__ import annotations

from .contracts import AgentSpec

AGENTS: dict[str, AgentSpec] = {a.name: a for a in [
    AgentSpec(name="desktop", title="Desktop", color="#3ce6a0",
              description="Opens apps, files and folders, arranges windows, clicks and types in apps, "
                          "creates, copies, moves and renames files.",
              tools=frozenset({"open_app", "close_app", "open_folder", "switch_to", "click", "type_text",
                               "press_keys", "scroll", "list_controls", "list_windows", "window", "open_file",
                               "list_folder", "find_file", "create_folder", "copy_file", "move_file", "rename_file"})),
    AgentSpec(name="browser", title="Browser", color="#4cc3ff",
              description="Opens sites and searches; works in Vyasa's own browser.",
              tools=frozenset({"open_url", "web_search", "browse", "read_page", "close_browser", "click",
                               "type_text", "press_keys", "scroll"})),
    AgentSpec(name="notes", title="Notes", color="#ffc857",
              description="Notes, to-dos, timers, memories and text files.",
              tools=frozenset({"add_note", "add_todo", "list_todos", "complete_todo", "set_timer",
                               "remember", "recall", "write_file"})),
    AgentSpec(name="research", title="Research", color="#c58cff",
              description="Reads the screen and pages and explains them. Read-only.",
              tools=frozenset({"read_screen", "explain_screen", "read_page", "recall", "list_windows"})),
    AgentSpec(name="system", title="System", color="#ff8a65",
              description="Volume, media, brightness, dark mode, Settings pages, time, system status, lock.",
              tools=frozenset({"set_volume", "change_volume", "mute", "media_key", "set_brightness",
                               "get_time", "system_status", "lock_pc", "list_tasks", "set_dark_mode", "open_settings"})),
]}

NEVER_DELEGATED = frozenset({"shutdown", "restart", "sleep_pc", "forget", "export_memory", "cancel_tasks",
                             "review_memories", "cancel_shutdown", "delete_file", "run_command", "end_app",
                             "set_wireless", "switch_voice", "list_voices"})

# Shared resources: steps holding the same lock run one at a time, whatever agent they belong to.
UI_TOOLS = frozenset({"open_app", "close_app", "open_folder", "switch_to",
                      "click", "type_text", "press_keys", "scroll", "list_controls", "lock_pc", "window", "open_file"})
BROWSER_TOOLS = frozenset({"browse", "read_page", "close_browser", "open_url", "web_search"})   # Vyasa's browser


def lock_for(tool: str, args: dict) -> str | None:
    """`ui` = the real mouse, keyboard and window focus; `browser` = Vyasa's one browser page."""
    if tool in BROWSER_TOOLS or (tool in UI_TOOLS and args.get("where") == "browser"):
        return "browser"
    if tool in UI_TOOLS:
        return "ui"
    return None


def agent_for(tool: str, args: dict, preferred: str | None = None) -> str | None:
    """Which agent runs this step. A preferred agent is kept only if the tool is on its list."""
    if tool in NEVER_DELEGATED:
        return None
    if preferred in AGENTS and tool in AGENTS[preferred].tools:
        return preferred
    if tool in {"click", "type_text", "press_keys", "scroll"}:
        return "browser" if args.get("where") == "browser" else "desktop"
    for a in AGENTS.values():
        if tool in a.tools:
            return a.name
    return None


def public() -> list[dict]:
    return [{"name": a.name, "title": a.title, "description": a.description, "color": a.color,
             "tools": sorted(a.tools)} for a in AGENTS.values()]
