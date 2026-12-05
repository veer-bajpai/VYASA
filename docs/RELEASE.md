# Release checklist

Work through this on the Windows PC that will run Vyasa. Tick each line; a release ships only
when every line is ticked. Commands are PowerShell, run from the Vyasa folder.

## 1. Build and verify

- [ ] Version bumped in `vyasa/__init__.py` and `pyproject.toml`.
- [ ] `.\.venv\Scripts\python.exe scripts\release.py build` → `dist\vyasa-<version>.zip` and `.sha256`.
- [ ] `.\.venv\Scripts\python.exe scripts\release.py verify dist\vyasa-<version>.zip` prints `OK`.

## 2. Tests and checks

- [ ] `.\.venv\Scripts\python.exe -m pytest -q` passes, three runs in a row, nothing skipped except what the machine can't do.
- [ ] `.\.venv\Scripts\python.exe -m vyasa check` shows no `[!!]` lines (models, voice, audio, Windows packages).
- [ ] `.\.venv\Scripts\python.exe -m vyasa bench` exits 0 (every measure within budget).
- [ ] `powershell -ExecutionPolicy Bypass -File scripts\audit-deps.ps1` reports no known vulnerabilities.

## 3. On the real PC (things the test machine can't do)

- [ ] Voice: say "Hey Vyasa" (or Ctrl+Space), "what's the time": reply within about 2 s.
- [ ] `start.ps1 --desktop`: the window opens; all 7 workspaces load; closing it stops Vyasa.
- [ ] `start.ps1 --tui`: the hive animates; type "what's on my to-do list"; Ctrl+C quits.
- [ ] Notepad open: "list controls", then "click save" (tier 1, runs), then "click don't save" (asks first).
- [ ] "type test into the password box" on any sign-in page: refused.
- [ ] "read this to me" on a page with text: the red capture pill shows; the image isn't saved.
- [ ] Kill switch (Ctrl+Alt+V) during a timer and a plan: everything stops; press again to resume.
- [ ] `python -m vyasa latency` after ten voice turns: p50 ≤ 1.8 s.

## 4. Install and uninstall

- [ ] Fresh folder: `scripts\install-all.ps1` completes; `scripts\install-shortcut.ps1` adds Start-menu and desktop shortcuts with the hive icon.
- [ ] Both shortcuts start Vyasa.
- [ ] `scripts\uninstall.ps1` removes shortcuts, `.venv` and `tools`, and keeps `data\` and `models\`.

## 5. Ship

- [ ] `docs\AUDIT.md` has the milestone's results, with real numbers.
- [ ] README's status line and test count match.
- [ ] Share the zip together with its `.sha256` file.
