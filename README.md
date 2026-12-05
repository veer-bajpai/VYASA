# Vyasa

A voice-first AI agent that runs entirely on your Windows PC: no cloud and no API keys. You speak, Vyasa understands, controls the PC and answers in a calm, consistent voice. A green hex hive face shows what it's doing.

**Status: v0.14.0 release candidate, all 8 milestones of the build plan** (see `docs/AUDIT.md`).

| Works now | Comes next |
|---|---|
| Voice loop: wake word or Ctrl+Space, end-of-speech detection, whisper.cpp, Piper, barge-in | 1.0: tick docs/RELEASE.md on your PC |
| Three-tier brain: instant rules → Qwen 0.5B router (schema-checked JSON) → Qwen 3B chat | Remote access (only after pairing, auth and encryption) |
| 55 tools: apps, windows, files and folders, allowlisted commands (git, python, pip, npm, pytest), Windows settings (dark mode, Wi-Fi, Bluetooth, Settings pages), web, volume, media, timers, notes, to-dos, tasks, screen reading, memory, clicking and typing in apps, its own browser | |
| Desktop app with 7 workspaces: Home, Swarm, Tasks, Memory, Vision, Safety, Settings | |
| Kali-style terminal screen with the animated hex hive, in your terminal (`--tui`) and in the app window (`/app`, drawn by Ghostty's terminal engine) | |
| Multi-step plans run by 5 agents (desktop, browser, notes, research, system), each step through the same safety gateway | |
| Live swarm view at /swarm: agents, steps and ghost cursors from real events | |
| Background tasks with cancel, retries and timeouts | |
| Memory in local SQLite with a review queue for sensitive facts | |
| Safety: risk tiers per action, approval tokens bound to the exact action, kill switch (Ctrl+Alt+V), redacted audit log | |
| Hardened: content security policy, request limits, rotating redacted logs; 282 tests | |

## Quick start (Windows, PowerShell)

**Install everything** (Python 3.11, packages, Piper voice, whisper, both Qwen models, llama.cpp and llama-swap if missing, their config, then a check):

```powershell
cd "C:\Users\<you>\Github projects\vyasa"
powershell -ExecutionPolicy Bypass -File scripts\install-all.ps1
```

**Start Vyasa** (also starts llama-swap if it isn't running):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1          # voice + face
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --text   # typing only
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --desktop          # the desktop app window
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 --tui              # the animated face in this terminal
powershell -ExecutionPolicy Bypass -File scripts\install-shortcut.ps1          # Start-menu and desktop shortcuts
powershell -ExecutionPolicy Bypass -File scripts\install-command.ps1           # then just type: vyasa  (vyasa help)
powershell -ExecutionPolicy Bypass -File scripts\uninstall.ps1                 # remove (keeps your data)
```

Press **Ctrl+Space** and speak. The face opens at http://127.0.0.1:8765. If llama.cpp or llama-swap aren't on your PATH, the installer downloads them into `tools/`. Without the models, every rule-based command still works; only free-form chat and unusual phrasings need the models.

## Things to say

| Say | Does |
|---|---|
| "Open VS Code" / "Chrome kholo" | Opens apps (aliases in `config/aliases.yaml`, plus a Start-menu search) |
| "Open my downloads folder" / "Open youtube.com" | Opens folders and websites |
| "Search for Python asyncio tutorial" | Runs a web search |
| "Volume to 30" / "Louder" / "Mute" / "Next song" / "Brightness 60" | Changes sound, media and the screen |
| "What's the time?" / "How's my RAM?" | Reads the time and system status |
| "Set a timer for 25 minutes for tea" | Starts a timer with a live countdown on the face; Vyasa tells you when it's done |
| "What are you working on?" / "Cancel the timer" | Lists or cancels timers and background tasks |
| "Take a note: call the bank" / "Add milk to my to-do list" / "What's on my to-do list?" | Notes and to-dos, saved in `data/` |
| "Lock the PC" / "Shut down in 10 minutes" / "Cancel the shutdown" | Shutdown asks you to confirm first |
| "Why is the sky blue?" | Answers through the 3B model, two sentences at most |
| "Read this to me" / "Read the whole screen" | Reads the active window (or screen); full text and boxes appear in the Vision panel |
| "What's this error?" / "Summarise this page" / "What's on my screen?" | Reads the screen, then Qwen explains it |
| "What's open?" | Lists open apps (no capture) |
| "Remember that I prefer dark mode" / "What do you know about me?" | Saves and recalls facts; sensitive ones wait for your review |
| "Remember: when I say good morning, read my to-do list" | Teaches a routine; then just say "good morning" |
| "Forget that I like chai" / "Review my memories" / "Export my memories" | Deletes (after confirming), reviews, exports |
| "Click save" / "Press the Delete button" | Clicks a named control in the active app (risky ones like Delete, Send or OK ask first) |
| "Type hello into the search box" / "Press ctrl+s" / "Scroll down" | Types (and reads it back), presses shortcuts, scrolls |
| "Switch to Chrome" / "List controls" | Brings a window forward; lists what Vyasa can click |
| "Browse to github.com" / "Click sign in on the page" / "Read the web page" | Uses Vyasa's own browser, separate from yours |
| "Open notepad, then type hello, then press ctrl+s" | A multi-step plan; steps after "and also" run alongside the previous one. Watch it at http://127.0.0.1:8765/swarm |
| "Agent: put call mom on my list and read me the list" | Qwen plans the steps; Vyasa reads the plan back and runs it only after your yes |
| "Stop" / "Never mind" | Cancels |

## Wake word

Until you train "Hey Vyasa", use **Ctrl+Space**. To train it, use the openWakeWord training notebook on Google Colab (it builds a model from synthetic voices; about an hour), save the result as `models/hey_vyasa.onnx` and restart. To try the wake word flow before that, point `voice.wake_word.model_path` at the path of one of openWakeWord's bundled pretrained models.

## Measured so far

These numbers are from a loopback test (Piper speaks a command, whisper.cpp hears it, the rules act), run on a cloud test machine, not your PC:

- whisper.cpp `base.en` on a 2–3 s command: **~0.5 s** after shrinking the audio context (it was ~1.7 s with the default 30 s padding)
- Full simulated voice turn, end of speech → first audio, rule-based command: **~0.9 s**
- 7 of 7 test phrases transcribed close enough for the rules; tricky words ("asyncio") need the `initial_prompt` vocabulary

Run `python -m vyasa latency` after real use to get your own p50/p95. The target is p50 ≤ 1.8 s.

## Layout

```text
vyasa/
├─ core/        event bus, states, orchestrator, typed models, task manager, latency log
├─ voice/       mic + VAD + barge-in, wake word, whisper.cpp STT, Piper TTS, text mode
├─ brain/       rules (tier 1), llama.cpp client, router (tier 2), chat stream (tier 3)
├─ persona/     persona.yaml (traits, banned phrases, few-shots) + response filter
├─ safety/      risk tiers, allowlists, confirm words, audit log, kill switch
├─ tools/       system, apps/web, productivity (registry with schemas and tiers)
├─ computer/   UI Automation, Playwright browser, per-action risk and pinning
├─ agents/     agent registry, planner, runner (plans through the same gateway)
└─ api/         FastAPI: face page, /ws events, /command, /kill, /audit
ui/term/        the app window (/app): Ghostty's terminal engine showing the Kali screen, 7 tabs
ui/vendor/      ghostty-web 0.4.0 (MIT, Coder; Ghostty's libghostty-vt as WebAssembly), JetBrains Mono (OFL), and the
                Horizon eDEX-UI theme (MIT, Gabriel Saillard) with its Gugi (OFL) and Roboto Light (Apache 2.0) fonts
ui/desktop/     the earlier app (/classic): 7 workspaces
vyasa/tui/      the terminal face (python -m vyasa tui)
assets/         icon
docs/SECURITY.md, docs/RELEASE.md   threat model, release checklist
ui/design-reference/  approved designs for the workspaces
ui/shared/      hive renderer
ui/swarm/       live swarm view (/swarm)
ui/face/        hex hive face (Canvas 2D; becomes the Tauri + Three.js window in Phase 3)
ui/prototype/   swarm-mode prototype for Phase 9
config/         settings, app aliases, allowlists, llama-swap example
tests/          282 tests: security, tasks, vision (real OCR), memory, models, computer control (real browser), agents
docs/AUDIT.md   Phase 0 audit, plan, progress checklist, milestone results
```

## Tests and checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q          # 282 tests
.\.venv\Scripts\python.exe -m vyasa bench        # Vyasa's own overhead vs budgets
powershell -ExecutionPolicy Bypass -File scripts\audit-deps.ps1   # known vulnerabilities in packages
```

## Safety and privacy

- The screen is captured only when you ask. Images stay in memory and are discarded; a red indicator shows every capture. Password managers and sign-in, payment, bank and private windows are refused. Text on screen is treated as untrusted and can never trigger an action.

- Vyasa never types into password, PIN, OTP or card fields, and refuses to control password managers and sign-in or bank windows. If the screen changes between your "confirm" and the click, it stops.

- Agents can only use their own tools and can never shut down, restart, sleep, forget or export memories. Every step of a plan goes through the same approvals as a direct command; plans written by the model need your yes first, and nothing read from the screen or a page can add a step.

- Tier 0 runs at once, tier 1 runs and tells you, tier 2 needs approval, tier 3 is refused.
- An approval is bound to the exact action and arguments, expires after 30 s and works once. Say "confirm" or press **Approve** on the face.
- **Ctrl+Alt+V**, or the button on the face, blocks every action until you press it again.
- Every tool call is logged in `data/audit.jsonl`, with secrets redacted.
- Memory lives only in `data/memory.db` on your PC. Passwords, keys and card numbers are never stored; health, money and identity facts wait for your approval. Deleting a memory removes it from the file too.
- Vyasa is local-only. Cloud models are off; if you ever enable them, each request needs your approval after a redacted preview.
- The API listens on 127.0.0.1 only and refuses other hosts. Other websites can't read the live feed or send commands. See `docs/AUDIT.md`.
