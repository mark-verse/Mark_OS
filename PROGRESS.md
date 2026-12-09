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

### Phase 2 (partial): safety core ✅
- `safety/shell_policy.py`: Tier 3 denylist covering cmd, PowerShell and POSIX: permanent
  deletion, formatting and partitioning, elevation, disabling Defender, the firewall or
  updates, `curl|sh` and `iwr|iex`, encoded commands, credential stores, and writes to system
  dirs. Read-only allowlist is Tier 0, your exact allowlist is Tier 0, everything else is Tier 2.
- `safety/path_guard.py`: realpath and symlink resolution, allowed roots only, traversal blocked,
  UNC and device paths blocked, sensitive paths Tier 3 even inside the roots.
- `safety/policy.py`: the gate. It has a mass-email cap (more than 10 recipients is Tier 3) and an
  untrusted-context flag. Data sent to a destination you didn't name needs confirmation, and
  "always allow" is never offered for email, delete, or after untrusted content.
- Red-team test suite: 104 tests pass (shell, path traversal, symlink escape, credential paths,
  mass email, prompt-injection exfiltration).

## Verification done in this session
- `uv run pytest -q`: 104 passed.
- `uv run ruff check .`: clean. `uv run mypy jarvis/safety` (strict): clean.
- `npx tsc --noEmit` on the app: clean.
- **Not done here:** compiling the Tauri (Rust) app or running it on Windows. The container is
  Linux, so the first `npm run tauri dev` on your machine is the real check.

## Next
1. **Phase 1: Brain + text chat.** Agent loop on the Messages API with streaming (verify against
   current docs first), model router (fast/default/deep from config), conversation storage, usage
   and cost tracking, budget guard (warn at 80%, block at 100%), cancel mid-stream.
2. **Phase 2 (rest).** Tool registry (Pydantic input models, then JSON schema), audit log
   (before and after every call), undo journal, approval flow with confirmation cards (60 s
   timeout counts as deny), the kill switch cancelling subprocesses. Tools: system, files
   (send2trash for delete), apps, shell (scrubbed env, timeout, truncation), web search/fetch,
   clipboard, reminders.
3. Phases 3 to 8 as in the spec: memory, voice, vision and browser, Google and MCP, proactive
   features and computer use, packaging.

## Known issues / notes
- The optional `voice` extra was removed from `pyproject.toml` for now. openwakeword pulls
  `tflite-runtime` on Linux, which has no wheels for Python 3.12+, and that breaks uv's universal
  lock. It comes back in Phase 4 with Windows-only markers or a separate lock.
- `requires-python` is `>=3.12,<3.14` to keep the lock resolvable.
- The tray icon and menu are not implemented yet (Phase 1/2 UI work). The app icons are simple
  generated placeholders.
- `user_text` replies are placeholders until Phase 1.
