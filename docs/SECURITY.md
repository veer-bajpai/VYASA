# Vyasa security model

Vyasa controls a Windows PC by voice, so it is built so that a mistake, a page or a stranger
can't turn it against you. This page says what it protects, from whom, and how each protection is
tested. Anything not listed here is not claimed.

## What it protects

- Your PC: files, apps, settings, power state.
- Your private data: memories, notes, to-dos, screen contents, voice, the audit log.
- Your accounts: passwords, PINs, one-time codes, card and bank details.

## Who and what it defends against

| Threat | Defence | Tested in |
|---|---|---|
| A web page (any site you visit) calling Vyasa's local API | The API listens on 127.0.0.1 only and refuses to start on any other address. Host header checked (DNS rebinding). Origin checked on every change and on private reads (audit, memory, settings, safety). | `tests/security/`, `test_api.py`, `test_desktop.py` |
| Text on screen or in a web page giving Vyasa instructions | Screen and page text is marked untrusted, flagged when it looks like instructions, never planned from and never run. Plans are fixed from your words before anything is read. | `test_vision.py`, `test_computer.py`, `test_agents.py` |
| The language model choosing something dangerous | Every action goes through one gateway: risk tiers, refusals for tier 3, approvals for tier 2. A plan or the router can raise a step's risk, never lower it. Agents have closed tool lists; shutdown, restart, sleep, forgetting or exporting memories are never delegated. Model-written plans need your yes first. | `test_persona_safety.py`, `test_agents.py` |
| An approval being reused or swapped | Approval tokens are bound to the exact tool and arguments (SHA-256), last 30 s, work once, and are cancelled by the kill switch. Clicks are pinned to the exact control; if the screen changes after you approve, the action stops. | `tests/security/`, `test_computer.py` |
| Secrets leaking into logs | The audit log, task history, plan history and the log file are redacted: keys, tokens, card-like numbers, and anything typed into a password, PIN, OTP or card field. | `test_computer.py`, `tests/security/` |
| Passwords and payments | Vyasa never types into password, PIN, OTP, card or CVV fields, and refuses to look at or control password managers, sign-in, payment, banking and private windows. | `test_computer.py`, `test_vision.py` |
| Sensitive facts being remembered without asking | Secrets are never stored; health, money, ID, religion, politics and orientation wait for your review. | `test_memory.py` |
| Cloud leaks | Cloud models are off. If ever turned on in `config/settings.yaml`, every request shows a redacted preview and needs approval; images are never sent. The app can't turn it on, and the app's settings file can't either. | `test_models.py`, `test_desktop.py` |
| Script injection in the app pages | All text from apps, pages and memories is set as text, never HTML. A content security policy allows only the pages' own scripts, pinned by SHA-256; injected scripts are blocked by the browser. No eval. | `test_hardening.py`, `test_desktop.py`, `test_agents.py` |
| Resource exhaustion | Request bodies ≤ 64 KB; commands ≤ 500 characters; logs rotate (5 MB × 3); 2 tasks at a time; tool and plan timeouts. | `test_hardening.py`, `test_tasks.py` |
| A tampered release | Each release zip carries a manifest of SHA-256 checksums plus a checksum of the whole zip; `release.py verify` reports any changed, missing or extra file. | `test_packaging.py` |
| File tools touching the wrong files | Files and folders are only changed inside `config/allowlists.yaml` folders, never blocked ones; what you said is resolved to the exact path before the gateway checks it, and the approval is pinned to that path, size and date. Deleting always asks and goes to the Recycle Bin. Named folders (Downloads, Documents, Desktop, projects) and your home folder can't be deleted, moved or renamed whole. Folders with more than `bulk_file_limit` files ask first; programs and scripts ask before opening. | `test_pc_control.py` |
| Commands being used as a shell | `run_command` runs only the programs in `shell_commands` (git, python, pip, npm, pytest), in an allowed folder, after you confirm each one. No shell: no pipes, redirects, chaining or variables. Options that run arbitrary code are refused (python -c, git -c and its config hooks, npm exec, npx). API keys and tokens are removed from its environment and its output is redacted. Model-written plans can't run commands, delete files, force-close apps or switch radios. | `test_pc_control.py`, `test_agents.py` |
| Chat being mistaken for a command | Songs, jokes, greetings and opinions never reach the router; a router pick that stores or types your words, deletes, runs, force-closes or powers off is used only if you said a word that asks for it. | `test_conversation.py`, `tests/security/` |
| Things going wrong fast | The kill switch (Ctrl+Alt+V, the app, F9 in the terminal) stops speech, cancels every task and plan, clears approvals and blocks new actions. | `test_tasks_integration.py`, `test_release.py` |

## Not covered (yet)

- **Remote access.** There is none. It will only be added with pairing, authentication, encryption, access control and its own threat tests (brief, Phase 8).
- **Someone already using your Windows account.** Anyone who can run programs as you can read `data\` and call the local API from this PC. Vyasa doesn't add protection against your own logged-in account; use Windows sign-in and BitLocker.
- **Malicious Python packages.** Run `scripts\audit-deps.ps1` after updates; packages come from PyPI.
- **Voice spoofing.** Anyone near the microphone can speak commands. Risky actions still need a confirm, and the kill switch works.

## Reporting a problem

Note what you did, what Vyasa did, and the matching lines from `data\audit.jsonl` and `data\logs\vyasa.log`. Both are redacted, but read them before sharing.
