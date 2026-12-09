# Mark_OS: JARVIS

A voice-first AI layer for Windows. Windows still does the low-level work; Jarvis becomes the main
way you use the computer. You talk or type to it, and it manages files, runs commands, browses the
web, handles email and calendar, sees your screen when you ask, and remembers your preferences.
Safety is a core feature: risky actions need your approval, everything is logged, most actions can
be undone, and a kill switch stops everything.

> Status: **Phase 0 (foundations) is complete, and so is the Phase 2 safety core.** See
> [PROGRESS.md](PROGRESS.md) for the phase-by-phase state.

## Architecture

```
Desktop UI (Tauri v2 + React)  ──WebSocket on 127.0.0.1, per-launch token──▶  Core daemon (Python)
                                                                               ├── orchestrator (state machine)
                                                                               ├── safety (policy engine, shell policy, path guard)
                                                                               ├── storage (SQLite + FTS5, migrations)
                                                                               └── brain / tools / memory / voice / vision (later phases)
```

- The core runs independently of the UI; either can restart without breaking the other.
- The UI never calls tools or the Claude API directly. Everything goes through the core.
- Secrets (the Anthropic API key, OAuth tokens) live only in Windows Credential Manager.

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

   The window shows **Connected**. Paste your Anthropic API key and click **Save key**; it goes
   to Windows Credential Manager (look under "Generic Credentials" for `jarvis-assistant`).

Or run both at once: `powershell -ExecutionPolicy Bypass -File scripts\dev.ps1`

## Configuration

Copy `config.example.toml` to `%LOCALAPPDATA%\Jarvis\config.toml` and edit it. It holds only
non-secret settings: models, budget caps, allowed folders, hotkeys and voice.

## Tests

```powershell
cd core
uv run pytest -q          # unit and safety red-team tests (temp directories only)
uv run ruff check .
uv run mypy jarvis/safety
```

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
