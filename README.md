# Mark_OS: JARVIS

A voice-first AI layer for Windows. Windows still does the low-level work; Jarvis becomes the main
way you use the computer. You talk or type to it, and it manages files, runs commands, browses the
web, handles email and calendar, sees your screen when you ask, and remembers your preferences.
Safety is a core feature: risky actions need your approval, everything is logged, most actions can
be undone, and a kill switch stops everything.

> Status: **Phases 0 to 2 are complete**: foundations, the Gemini brain with text chat, and the
> tools with their safety gate (files, apps, commands, web search, reminders, undo, the activity
> log, the kill switch and the tray). See [PROGRESS.md](PROGRESS.md) for the phase-by-phase state
> and the steps to try it on Windows.

## Architecture

```
Desktop UI (Tauri v2 + React)  ──WebSocket on 127.0.0.1, per-launch token──▶  Core daemon (Python)
                                                                               ├── orchestrator (state machine)
                                                                               ├── safety (policy engine, shell policy, path guard)
                                                                               ├── storage (SQLite + FTS5, migrations)
                                                                               ├── brain (quick commands, Gemini agent loop, router, usage meter)
                                                                               ├── tools (files, apps, commands, web, reminders; gated executor, audit, undo)
                                                                               ├── scheduler (reminders: window, Windows notification, speech)
                                                                               ├── platform (Windows: apps, windows, notifications, speech)
                                                                               └── memory / voice / vision (later phases)
```

- The core runs independently of the UI; either can restart without breaking the other.
- The UI never calls tools or the Gemini API directly. Everything goes through the core.
- Secrets (the Gemini API key, OAuth tokens) live only in Windows Credential Manager.

## Requirements (Windows 10/11)

- Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/)
- Node.js 20+ (22 recommended)
- Rust (stable) and the Tauri v2 prerequisites: Microsoft C++ Build Tools and WebView2
  (preinstalled on Windows 11). See https://v2.tauri.app/start/prerequisites/

## Run it (development)

Open two PowerShell windows in the repository root.

1. Core daemon:

   ```powershell
   cd core
   uv sync
   uv run jarvis-core
   ```

   It listens on `127.0.0.1:8765` and writes `%LOCALAPPDATA%\Jarvis\session.json` (port and a
   per-launch token) for the UI. Check it with: `curl http://127.0.0.1:8765/health`

2. Desktop app:

   ```powershell
   cd app
   npm install
   npm run tauri dev
   ```

   The window shows **Connected**. Paste your Gemini API key, choose **Free** or **Paid or
   credits**, and click **Save**; the key goes to Windows Credential Manager (look under "Generic
   Credentials" for `jarvis-assistant`). You can change it later under **Settings**.

   JARVIS lives in the tray: closing the window keeps it running, and the tray menu has Show or
   hide, Stop everything, Settings and Quit.

Or run both at once: `powershell -ExecutionPolicy Bypass -File scripts\dev.ps1`

## The Gemini key: free or paid

Get a key at [aistudio.google.com](https://aistudio.google.com) with **Get API key**. Then tell
JARVIS which kind it is:

- **Free**: no cost, with daily request limits that reset at midnight Pacific time (1:30 PM in
  India). Google may use free-tier prompts to improve its products, so JARVIS asks before it sends
  file contents, clipboard text or command output to Gemini.
- **Paid or credits**: billing is on for the key's Google project (for example a monthly credit
  that comes with a Google AI Pro plan, if it applies to your account). JARVIS estimates the cost
  of each request and asks before going past the caps in `config.toml` (`[budget]`, $1 a day and
  $10 a month by default).

Quick commands (the time, the date, battery, opening a website, reminders) never use Gemini and
work with no key at all, in English, Tamil and Tanglish.

## Safety at a glance

- Every action goes through one safety gate in the core. Reading is allowed; changes that can be
  undone run and are logged; anything bigger shows a card and waits for your answer; permanent
  deletion, formatting, system folders, credential stores, elevation and payments are always blocked.
- JARVIS works only inside your allowed folders. Deleting means the Recycle Bin, never permanent.
- **Activity** lists every action, with Undo where possible. "Undo that" reverses the last request.
- Ctrl+Alt+Shift+X, the Stop button, the tray's Stop item or typing "stop" stops everything at once.

## Configuration

Copy `config.example.toml` to `%LOCALAPPDATA%\Jarvis\config.toml` and edit it. It holds only
non-secret settings: models, budget caps, allowed folders, commands that may run without a card
(`safety.allowlisted_commands`, exact text), reminder alerts, hotkeys and voice.

## Tests

```powershell
cd core
uv run pytest -q          # unit, safety red-team and scenario tests (temp directories only)
uv run pytest tests/acceptance -q   # just the spec's Phase 2 scenarios
uv run ruff check .
uv run mypy jarvis/safety jarvis/tools
```

The app: `cd app`, then `npm run typecheck`, `npm run build`, and `cargo check` in `app/src-tauri`.

Regenerate the TypeScript protocol types after changing `core/jarvis/server/events.py`:

```powershell
cd core
uv run python scripts/gen_ts_types.py
```

## Layout

```
core/      Python core daemon (FastAPI + WebSocket), tests
app/       Tauri v2 + React + TypeScript + Tailwind + Zustand desktop shell
scripts/   dev helpers
```
