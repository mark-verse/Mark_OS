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
  `JARVIS_HOME` to a temp dir and swaps in an in-memory keyring for every test.
- Verify Anthropic API details (model IDs, tool use, streaming, caching, computer use) against
  https://platform.claude.com/llms.txt before you implement them. Don't rely on memory.

## Commands
- Core: `cd core && uv sync && uv run jarvis-core` (serves 127.0.0.1:8765)
- Tests: `cd core && uv run pytest -q`
- Lint and types: `uv run ruff check .` and `uv run mypy jarvis/safety jarvis/tools` (strict)
- TS protocol types: `uv run python scripts/gen_ts_types.py` (CI runs it with `--check`)
- App: `cd app && npm install && npm run tauri dev`, type-check with `npm run typecheck`

## Architecture notes
- `jarvis/server/events.py` is the single source of truth for the WebSocket protocol:
  `{type, id, payload}` with Pydantic discriminated unions. `app/src/lib/protocol.ts` is generated.
- WebSocket auth: the first message must be `auth` with the per-launch token from
  `%LOCALAPPDATA%\Jarvis\session.json`; otherwise the socket closes with 4401. Tokens never go in URLs.
- `orchestrator/state.py` implements the spec 5.2 state machine. CANCELLED and ERROR are reachable
  from any state, and both return to IDLE.
- `orchestrator/session.py` routes client events per connection. Phase 1 plugs the brain into
  `_handle_user_text`.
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
- `orchestrator/approvals.py`: ApprovalBroker is the executor's approver for a WebSocket
  session. Turns run as asyncio tasks (`Session._turn`), so `cancel` and `approval_response`
  are processed mid-turn.
- `storage/migrations.py` holds an append-only list of migrations, tracked with
  `PRAGMA user_version`. Never edit a shipped migration.

## Style
- Python 3.12+, type hints everywhere, simple readable code, a test for every module.
- ruff line length is 110.
- Frontend: function components, Zustand store in `app/src/state`, Tailwind classes, dark HUD
  look with a cyan accent.
