# Vyasa

A voice-first AI agent that runs entirely on your Windows PC: no cloud and no API keys. Say **"Hey Vyasa"**, Vyasa understands, controls the PC and answers in a calm, consistent voice. A small island at the top of your screen shows what it's doing.

**Status: v0.15.1: "Hey Vyasa" wake word and Vyasa voice, urPal-style island** (see `docs/AUDIT.md`).

| Works now | Comes next |
|---|---|
| Voice loop: "Hey Vyasa" (once its model is trained), Ctrl+Space, end-of-speech detection, whisper.cpp, Piper | 1.0: tick docs/RELEASE.md on your PC |
| Voice features from jarvis (MIT): interrupt by saying "Hey Vyasa", stricter wake word while music plays, music turned down while it listens and talks, "One moment." when the model is slow, your own named Fish Audio voices you switch by name, wake-word meter | Train "Hey Vyasa" once (see below); push-to-talk until then |
| The island (`vyasa island`): an always-on-top bar in urPal's style with Home, live steps, approval cards, Old / New file previews, task history with Run again, Library and Autopilot | |
| Three-tier brain: instant rules → Qwen 0.5B router (schema-checked JSON) → Qwen 3B chat | Remote access (only after pairing, auth and encryption) |
| 58 tools: apps, windows, files and folders, allowlisted commands (git, python, pip, npm, pytest), Windows settings (dark mode, Wi-Fi, Bluetooth, Settings pages), web, volume, media, timers, notes, to-dos, tasks, screen reading, memory, clicking and typing in apps, its own browser | |
| Desktop app with 7 workspaces: Home, Swarm, Tasks, Memory, Vision, Safety, Settings | |
| Kali-style terminal screen with the animated hex hive, in your terminal (`--tui`) and in the app window (`/app`, drawn by Ghostty's terminal engine) | |
| Multi-step plans run by 5 agents (desktop, browser, notes, research, system), each step through the same safety gateway | |
| Live swarm view at /swarm: agents, steps and ghost cursors from real events | |
| Background tasks with cancel, retries and timeouts | |
| Memory in local SQLite with a review queue for sensitive facts | |
| Safety: risk tiers per action, approval tokens bound to the exact action, kill switch (Ctrl+Alt+V), redacted audit log | |
| Hardened: content security policy, request limits, rotating redacted logs; 404 tests | |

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
| "Hey Vyasa" (while Vyasa is talking) | Interrupts it and listens |
| "Switch to Sarah" / "Use Harry" / "What voices do you have?" | Changes to one of your voices by its name; remembered after a restart |
| "Write a packing list for Goa in Notepad" | Qwen writes it, saves it in Documents and opens it; changing an existing file shows Old / New first |
| "Stop" / "Never mind" | Cancels |

## Wake word and voice

Vyasa wakes on **"Hey Vyasa"** in every voice command: `vyasa`, `vyasa island`, `vyasa app` and `vyasa web`
(`vyasa text` is typing only). When it wakes it plays a short rising chime: that's your cue to speak. Music is
turned down first so you hear it, and the microphone ignores the chime itself. You can also say it all in one
breath ("Hey Vyasa, open Chrome") or pause after "Hey Vyasa" and then give the command.

It works straight away, with no training: until a trained model exists, Vyasa listens for short bursts of
speech and checks them with whisper (about half a second each on the CPU). Only bursts that *start* with
"Hey Vyasa" wake it, so talking about Vyasa mid-sentence doesn't. Set `voice.wake_sound` to `none` to turn the
chime off, or to a 16-bit `.wav` file of your own.

For a lighter check that is always on, even while music plays, train an openWakeWord model once:

1. Open openWakeWord's [Colab training notebook](https://colab.research.google.com/drive/1q1oe2zOyZp7UsB3jJiQ1IFn8z5YfjwEb?usp=sharing) (free, under an hour, no GPU of your own needed).
2. Enter `hey vyasa` as the wake word (if the sample voices say it oddly, try `hey vee yah sah`) and run it.
3. Download the `.onnx` file, rename it `hey_vyasa.onnx` and put it in the `models` folder.
4. Restart Vyasa. `python -m vyasa check` should now say the wake word model was found.

Ctrl+Space (push-to-talk) always works too. Try the wake word and hear the chime with:

```powershell
.\.venv\Scripts\python.exe -m vyasa wake-test        # or: vyasa wake-test
```

Without a trained model it prints what whisper heard each time and chimes when it wakes. With one, it shows a
score meter: say it a few times from where you sit and set `voice.wake_word.threshold` a little under your scores. While music or
a video plays the trigger is stricter (`threshold_while_media`, 0.7), and while Vyasa talks you interrupt it by
saying the wake word (`barge_in.mode: wake`, at 0.8, so its own voice on your speakers can't; this needs the
trained model). Use
`barge_in.mode: speech` with headphones if you'd rather interrupt with any word.

`voice.wake_word.model_path` can also name one of openWakeWord's pretrained models (for example `hey_mycroft`),
which downloads once and needs no training.

**How Vyasa hears you** (`voice.listening`, all local on the CPU; `vyasa setup-listening` downloads two small
models once, about 10 MB):

- **Silero VAD** tells speech from noise, so fans, typing and music don't hold the microphone open and your first
  word isn't missed.
- **Smart Turn v3** knows when you've finished: pause mid-sentence ("open VS Code and... my projects folder") and
  it keeps listening; finish and it answers right away, with no fixed wait.
- **Volume boost** raises a quiet or distant microphone before whisper hears it.
- **Name hints**: your voices, apps and folders are added to whisper's word list, so names come out right; add
  more in `extra_hints`.

If the models aren't there, Vyasa listens the old way (WebRTC VAD and a 0.7 s pause). `vyasa check` shows which
is in use.

**Voices:** Vyasa speaks with seven Fish Audio voices: Selene, Hannah, Adrian, Sarah, Ethan, Laura and Jordan
(the first one it uses). Say "switch to Selene", "change to Laura" or "use Ethan"; "what voices do you have?"
lists them. They're in `config/settings.yaml` under `voice.voices`, each a name and its Fish Audio
`reference_id` (the `<id>` in `fish.audio/m/<id>`); add, rename or remove voices there.

All of them use your one Fish Audio key, from the `FISH_API_KEY` environment variable (the name Fish Audio's own
SDKs use), set once in PowerShell (then open a new terminal):

```powershell
setx FISH_API_KEY "your-fish-audio-key"
```

A voice can use a different key with `api_key_env: SOME_VARIABLE`.
Keys are only read from environment variables, never from the settings file (an `api_key` there is ignored), and are
kept out of the logs and of the commands Vyasa runs. `vyasa check` lists each voice and whether its key is set.
These voices are online: what Vyasa says is sent to fish.audio. Shared settings (model, the free tier
`s2.1-pro-free` by default; latency; timeout) are under `voice.fish`.

Behind them is one local voice (Piper, `voice.tts.voice_path`, then the built-in Windows voice). It isn't one of
your voices and can't be picked: it only speaks when a voice's key is missing or Fish Audio can't be reached, so
Vyasa never goes silent.

## The island

```powershell
vyasa island            # or: python -m vyasa island      (add --text to type instead of talking)
```

A small black bar at the top of the screen, above every window. It shows Vyasa's state (idle glance, listening
with a live waveform, the step it's on with a timer, speaking, amber **Needs you**, red **Paused**). Click it to
open:

- **Home**: type or press the mic, suggestions, every step of the current request, and the approval card.
  File changes show **Old / New** before you press Apply (the old text is kept in `data/file-backups`);
  commands show exactly what runs and where. Saying "confirm" still works.
- **History**: every request, grouped by day, searchable, with **Run again** (`data/turns.jsonl`).
- **Library**: voice, wake word and live meter, hotkeys, kill switch, brain, memory, folders, vision.
- **Autopilot**: trust an app and Vyasa stops asking about routine confirmations there (Enter, and OK / Yes /
  Continue / Apply in its dialogs). Anything that sends, deletes, pays, installs or signs out, clicks found only
  by reading the screen, and every command, file change, setting and shutdown still ask every time.

The island is a pywebview window with one Python function exposed to it: `resize`, clamped, so it can fit itself.
Everything else goes through the same local API and safety gateway as the face. Rounded corners need WebView2
transparency; where that isn't available the window is drawn square.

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
ui/island/      the island (/island): urPal-style bar and panel, plain HTML/CSS/JS, no inline scripts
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
tests/          about 360 tests: security, tasks, vision (real OCR), memory, models, computer control (real browser), agents
docs/AUDIT.md   Phase 0 audit, plan, progress checklist, milestone results
```

## Tests and checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q          # about 360 tests
.\.venv\Scripts\python.exe -m vyasa bench        # Vyasa's own overhead vs budgets
powershell -ExecutionPolicy Bypass -File scripts\audit-deps.ps1   # known vulnerabilities in packages
```

## Safety and privacy

- The screen is captured only when you ask. Images stay in memory and are discarded; a red indicator shows every capture. Password managers and sign-in, payment, bank and private windows are refused. Text on screen is treated as untrusted and can never trigger an action.

- Vyasa never types into password, PIN, OTP or card fields, and refuses to control password managers and sign-in or bank windows. If the screen changes between your "confirm" and the click, it stops.

- Agents can only use their own tools and can never shut down, restart, sleep, forget or export memories. Every step of a plan goes through the same approvals as a direct command; plans written by the model need your yes first, and nothing read from the screen or a page can add a step.

- Tier 0 runs at once, tier 1 runs and tells you, tier 2 needs approval, tier 3 is refused.
- An approval is bound to the exact action and arguments, expires after 30 s and works once. Say "confirm" or press **Approve** on the face.
- **Ctrl+Alt+V**, or the button on the face or the island, blocks every action until you press it again.
- Autopilot only skips routine confirmations in apps you trusted; it can never skip destructive clicks, commands,
  file changes, settings or shutdown, and the kill switch beats it.
- Every tool call is logged in `data/audit.jsonl`, with secrets redacted.
- Memory lives only in `data/memory.db` on your PC. Passwords, keys and card numbers are never stored; health, money and identity facts wait for your approval. Deleting a memory removes it from the file too.
- Vyasa is local-only. Cloud models are off; if you ever enable them, each request needs your approval after a redacted preview.
- The API listens on 127.0.0.1 only and refuses other hosts. Other websites can't read the live feed or send commands. See `docs/AUDIT.md`.
