# PROGRESS

_Last updated: 2026-12-09, 7:29 PM IST (end of the first build session)._

## Decisions taken (spec section 13 defaults; tell me to change any)
1. Primary OS: **Windows** (per your instruction). The platform layer keeps macOS and Linux possible later.
2. Name and wake word: "Jarvis" / "hey jarvis". Pick an original name before publishing.
3. Voice stack: local faster-whisper + Piper (Phase 4).
4. Email and calendar: Google first (Phase 6).
5. Embeddings: local model (Phase 3).
6. **Monthly budget cap: NOT ANSWERED.** The placeholder is $2/day and $20/month in
   `config.example.toml`. Please give me your real caps.
7. Languages: English. Hindi or Hinglish is possible via `voice.language` (faster-whisper supports
   it). Please confirm whether you want it.
8. UI: Tauri v2 + React + TypeScript + Vite + Tailwind + Zustand.
9. Allowed folders: Documents, Downloads, Desktop, plus `safety.projects_folder`, which you set.
10. Hotkeys: Alt+Space (command bar), Ctrl+Alt+Shift+X (kill switch). **Conflict note:** Alt+Space
    opens the Windows window menu and PowerToys Run; the app's registration takes priority if it
    succeeds. If PowerToys owns it, change `hotkeys.command_bar`.

## Done
### Phase 0: Foundations ✅ (code complete, tests green on Linux)
- Monorepo: `core/` (Python), `app/` (Tauri v2 + React), `scripts/`, CI workflow.
- Core daemon: FastAPI `/health`, and a WebSocket `/ws` bound to 127.0.0.1 only, authenticated
  by a per-launch token. The token is the first message, never in the URL; a bad token closes
  the socket with 4401.
- Typed protocol: Pydantic discriminated unions for all spec 4.1 events plus the `auth`/`auth_ok`
  handshake. Generated `app/src/lib/protocol.ts`, with a CI `--check` for drift.
- Config: `config.toml` in `%LOCALAPPDATA%\Jarvis` via platformdirs, with `config.example.toml`.
  Loopback-only host validation.
- Secrets: keyring (Windows Credential Manager). The API key is saved via the `settings_update`
  event and never echoed back.
- Structured JSON logging (structlog) with secret redaction.
- SQLite: the full spec section 7 data model, with migrations tracked by `PRAGMA user_version`,
  plus an FTS5 memory index kept in sync by triggers.
- Orchestrator: the spec 5.2 state machine and a per-connection session (cancel goes to
  CANCELLED then IDLE). For now, `user_text` returns a placeholder reply until the brain exists.
- Tauri app: connects to the core (reads `session.json` through a Rust command) and shows
  Connected / Disconnected with auto-reconnect. It has the API key form, a command bar (Esc
  sends cancel), a status orb, and chat bubbles. Global shortcuts are wired: Alt+Space shows
  or hides the window, and Ctrl+Alt+Shift+X is the kill switch.
- CI: GitHub Actions. Core runs on windows-latest and ubuntu-latest: ruff, mypy (strict on
  safety), pytest, and the TS-types drift check. The app type-checks on windows-latest.

### Phase 2 (in progress): tools + safety gate
Done:
- **Safety core:** `safety/shell_policy.py` (Tier 3 denylist for cmd, PowerShell and POSIX:
  permanent deletion, formatting, elevation, disabling Defender, the firewall or updates,
  `curl|sh` and `iwr|iex`, encoded commands, credential stores, system dirs), `safety/path_guard.py`
  (realpath and symlinks, allowed roots only, UNC blocked, sensitive paths Tier 3),
  `safety/policy.py` (the gate: path checks on every path-like argument including lists and
  `cwd`, mass-email cap, untrusted-context flag, unnamed-destination exfiltration check, no
  "always allow" for email, delete or after untrusted content).
- **Tool registry** (`tools/registry.py`): Pydantic input models produce Messages API tool
  definitions; Tier 1 tools must declare an undo handler.
- **Safety-gated executor** (`tools/executor.py`): validate, gate, audit before, approval (60 s
  timeout counts as deny, edited args are re-validated and re-gated), run with timeout, audit
  after, undo journal. External output is wrapped in `<untrusted_data>` and sets the request's
  `untrusted_context` flag, so later risky calls show the provenance warning. `undo_last()` exists.
- **Audit log** (`audit/log.py`, before and after every call, args redacted) and **undo journal**
  (`audit/undo.py`).
- **Approval broker** (`orchestrator/approvals.py`): sends `approval_requested` cards with a
  spoken one-line readback and resolves them from `approval_response`. Cancel denies all pending
  approvals. Turns now run as asyncio tasks, so cancel and approvals arrive mid-turn.
- **Always-allow rules** (`safety/permissions.py`): "Always allow this exact action" is stored as
  tool + SHA-256 of the exact args in `permissions`. Matching calls skip the card. It is never used
  for email, delete, or after untrusted content (enforced by the gate's `allow_always_option`).
- **Confirmation card UI** (`app/src/components/ConfirmCard.tsx`): tool, exact args, reason,
  tier, untrusted warning, Approve / Deny / Always allow (only when offered).
- **Tools so far:** list_dir, read_file, file_info, search_files (name, date, content) at Tier 0;
  move and create_folder at Tier 1 (undoable); delete at Tier 2 (Recycle Bin via send2trash);
  run_command (scrubbed env, no stdin, timeout kills the process, truncated and redacted output;
  tier from the shell policy); get_datetime, system_info and list_running_apps at Tier 0; open_file and open_url
  at Tier 1 (opening .exe/.bat/.ps1/.lnk/.vbs and similar is raised to Tier 2; URLs must be http(s));
  read_clipboard (Tier 0, untrusted) and write_clipboard (Tier 1, undo restores the old text;
  Windows uses PowerShell with the text passed via stdin); create_reminder and cancel_reminder
  (Tier 1, undoable) and list_reminders (Tier 0), stored in SQLite; fetch_page (Tier 0: public
  http(s) only, localhost and private networks blocked even after redirects, 2 MB cap, HTML to text,
  output untrusted).

Still to do in Phase 2:
- App tools still missing: open_app (allowlisted app names, no shell), focus_window, close_app (Tier 2).
- web_search (use Claude's server-side web search tool if the docs confirm it). Reminder firing at the due time (scheduler, Windows toast
  notification, spoken reminder); storage and tools are done.
- A settings screen to review and revoke always-allow rules. Activity log UI with undo buttons. Edit button
  on the card. Tray menu and a global kill switch that also stops browser actions and TTS.
- Scenario tests for 2, 3, 6, 8, 9, 11 once the brain exists (Phase 1).

## Verification done in this session
- `uv run pytest -q`: 150 passed.
- `uv run ruff check .`: clean. `uv run mypy jarvis/safety jarvis/tools` (strict): clean.
- `npx tsc --noEmit` and `vite build` on the app: clean.
- CI now also runs `cargo check` for the Tauri shell on windows-latest (first real compile of the Rust side).
- **Not done here:** compiling the Tauri (Rust) app or running it on Windows. The container is
  Linux, so the first `npm run tauri dev` on your machine is the real check.

## Demo you can run on Windows (Phase 0)
1. In `core`, run `uv sync`, then `uv run jarvis-core`. Open http://127.0.0.1:8765/health in a
   browser; it shows status ok.
2. In `app`, run `npm install`, then `npm run tauri dev`. The window shows **Connected**.
3. Paste your Anthropic API key and press **Save key**. Windows Credential Manager now has a
   generic credential named `jarvis-assistant`.
4. Type anything in the command bar. You get a placeholder reply (the brain is Phase 1).
   Press Esc, or Ctrl+Alt+Shift+X anywhere, and the orb flashes "cancelled" and returns to idle.
5. Press Alt+Space to hide and show the window.
6. Stop the core and the app shows Disconnected. Start the core again and it reconnects on its own.

## Next
1. **Phase 1: Brain + text chat.** Agent loop on the Messages API with streaming (verify against
   current docs first), model router (fast/default/deep from config), conversation storage, usage
   and cost tracking, budget guard (warn at 80%, block at 100%), cancel mid-stream.
2. **Phase 2 (rest).** See "Still to do in Phase 2" above.
3. Phases 3 to 8 as in the spec: memory, voice, vision and browser, Google and MCP, proactive
   features and computer use, packaging.

## Known issues / notes
- The optional `voice` extra was removed from `pyproject.toml` for now. openwakeword pulls
  `tflite-runtime` on Linux, which has no wheels for Python 3.12+, and that breaks uv's universal
  lock. It comes back in Phase 4 with Windows-only markers or a separate lock.
- `requires-python` is `>=3.12,<3.14` to keep the lock resolvable.
- The tray icon and menu are not implemented yet (Phase 1/2 UI work). The app icons are simple
  generated placeholders.
- `user_text` replies are placeholders until Phase 1. The brain should call
  `ToolExecutor.execute` with `session.approvals.request` as the approver.
- The GitHub push was blocked at first (403) and works now that GitHub is connected.
