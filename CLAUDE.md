# CLAUDE.md: conventions for working on JARVIS (Mark_OS)

## Product constraints
- **Windows first.** The primary target is Windows 10/11. OS-specific code lives only in
  `core/jarvis/platform/` (`windows.py`, with `base.py` as the interface and generic fallback).
  Keep everything else OS-agnostic so it also runs and tests on Linux CI.
- The full spec is the user's original message (sections 0 to 17). Build one phase at a time, and
  keep `PROGRESS.md` current (done / in progress / next / known issues).
- Safety is non-negotiable: every tool call goes through `safety.policy.PolicyEngine.evaluate`
  before it executes. The policy is code, never prompt text.
- Never hardcode secrets or model IDs. Model IDs are in config (`[models]`). Secrets go through
  `jarvis.secrets` (keyring, i.e. Windows Credential Manager).
- Never run destructive tests against real folders. Tests use `tmp_path`, and `conftest.py` sets
  `JARVIS_HOME` to a temp dir and swaps in an in-memory keyring for every test. Tests that would
  touch the OS (open apps, notify, speak, start processes) monkeypatch `jarvis.platform._override`
  with a fake platform. The spec's scenarios live in `core/tests/acceptance/`.
- The AI provider is Google Gemini (the google-genai SDK). Verify Gemini API details (model IDs,
  function calling, thought signatures, limits, prices) against https://ai.google.dev/gemini-api/docs
  before you implement them. Don't rely on memory. Tests never call the live API: use
  `tests/fakes.py` (FakeChatModel).

## Commands
- Core: `cd core && uv sync && uv run jarvis-core` (serves 127.0.0.1:8765)
- Tests: `cd core && uv run pytest -q` (scenarios only: `uv run pytest tests/acceptance -q`)
- Lint and types: `uv run ruff check .` and `uv run mypy jarvis/safety jarvis/tools` (strict)
- TS protocol types: `uv run python scripts/gen_ts_types.py` (CI runs it with `--check`)
- App: `cd app && npm install && npm run tauri dev`, type-check with `npm run typecheck`; Rust:
  `cd app/src-tauri && cargo check`

## Architecture notes
- `jarvis/server/events.py` is the single source of truth for the WebSocket protocol:
  `{type, id, payload}` with Pydantic discriminated unions. `app/src/lib/protocol.ts` is generated.
- WebSocket auth: the first message must be `auth` with the per-launch token from
  `%LOCALAPPDATA%\Jarvis\session.json`; otherwise the socket closes with 4401. Tokens never go in URLs.
- `orchestrator/state.py` implements the spec 5.2 state machine. CANCELLED and ERROR are reachable
  from any state, and both return to IDLE.
- `orchestrator/session.py` routes client events per connection. A request goes to a quick
  command first (`brain/quick.py`, no AI), then to the Gemini agent once a key is saved. It also
  saves the key and key type, sends the usage line, and stores the conversation (secrets masked).
- `brain/`:
  - `types.py`: the provider-neutral `ChatModel` protocol, replies and errors.
  - `gemini.py`: the only module that imports google-genai. It maps every SDK error to a brain error.
  - `agent.py`: the loop. It runs tools only through `ToolExecutor.execute` and redacts everything
    it sends to the model. `router.py` picks the model; `usage.py` (UsageMeter) counts free
    requests, estimates paid cost and applies the budget.
  - `replies.py` holds every fixed reply in English, Tamil and Tanglish; add new ones in all three.
    `language.py` detects the language, `prompt.py` builds the system prompt, `schema.py` cleans
    tool schemas, `services.py` holds what every window shares.
- The `ai_sharing` rule: `RequestContext.ai_sharing` is the key type (`free` or `paid`; quick
  commands use `none`). With `free`, tools tagged `private_data` ask before their output can go to
  Google. This is enforced in `safety/policy.py`, never in prompt text.
- `scheduler/reminders.py`: due reminders become a notification in every open window.
- `safety/`:
  - `tiers.py`: RiskTier 0 to 3 and Decision (allow, ask, block).
  - `shell_policy.py`: Tier 3 denylist (cmd, PowerShell, POSIX) first, then the user's exact
    allowlist, then the read-only allowlist. Anything else is Tier 2. Chaining or redirection
    is never read-only.
  - `path_guard.py`: realpath (follows symlinks), must be inside the allowed roots. Sensitive
    credential paths are Tier 3, and UNC or device paths are blocked.
  - `policy.py`: combines the above, plus a mass-email cap, untrusted-context tracking, and
    exfiltration checks for destinations not named in the user's request.
  - `redact.py`: secret masking for logs and model input.
- `tools/registry.py` + `tools/executor.py`: every tool call goes through
  `ToolExecutor.execute(name, args, ctx)`. It validates, gates, audits, asks for approval if
  needed, runs with a timeout, and records undo. Never call a tool function directly from the brain.
  A result keeps a plain `summary` for the window; `ExecutionResult.as_tool_result_text()` is the
  only text the AI gets, and it wraps untrusted output (files, web, clipboard) in `<untrusted_data>`.
- Undo: `executor.undo_request()` ("undo that": the whole last request) and `undo_call(id)` (one
  action; tool cards and the activity log send its audit id). Tier 1 tools need an undo handler.
- `tools/plan.py`: `update_plan` becomes a `plan_updated` checklist in the window, never a tool card.
- `tools/shell.py`: `kill_tree` freezes a command, then kills it with everything it started (on
  cancel and timeout). `background=true` runs are detached and survive Stop.
- Kill switch: `brain/quick.is_stop_command` (stop words in all three languages) and
  `Session.cancel()`, which stops speech, denies open cards and stops the turn.
- `voice/speaker.py`: one line of speech at a time, stoppable at once (spoken reminders for now).
- `orchestrator/approvals.py`: ApprovalBroker is the executor's approver for a WebSocket
  session. Turns run as asyncio tasks (`Session._turn`), so `cancel` and `approval_response`
  are processed mid-turn.
- Window events beyond chat: `activity_query` / `activity_list` (the audit log, filtered),
  `permissions_query` / `permission_revoke` / `permissions_list` (always-allow rules), `undo_done`.
- `jarvis.secrets.get_secret` returns None (and logs) when the keychain can't be read; saving raises.
- The tray is in `app/src-tauri/src/main.rs` (`build_tray`, `set_tray_status`). Closing the window
  hides it; only the tray's Quit exits.
- `storage/migrations.py` holds an append-only list of migrations, tracked with
  `PRAGMA user_version`. Never edit a shipped migration.

## Style
- Python 3.12+, type hints everywhere, simple readable code, a test for every module.
- ruff line length is 110.
- Frontend: function components, Zustand store in `app/src/state`, Tailwind classes, dark HUD
  look with a cyan accent.
