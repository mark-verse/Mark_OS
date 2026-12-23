# PROGRESS

_Last updated: 2026-12-23 (Phase 1: the Gemini brain)._

## Decisions taken (spec section 13 defaults; tell me to change any)
1. Primary OS: **Windows** (per your instruction). The platform layer keeps macOS and Linux possible later.
2. Name and wake word: "Jarvis" / "hey jarvis". Pick an original name before publishing.
3. Voice stack: local faster-whisper + Piper (Phase 4).
4. Email and calendar: Google first (Phase 6).
5. Embeddings: local model (Phase 3).
6. **Budget: $1 a day and $10 a month** on a paid or credits key (the monthly cap matches a $10
   monthly credit such as Google AI Pro's). JARVIS warns at 80% and asks before going past 100%;
   a "no" holds until the day or month resets. A free key costs nothing, so JARVIS counts requests
   against Google's free daily limits instead. Change the caps in `config.toml` under `[budget]`.
7. **Languages: English, Tamil and Tanglish.** JARVIS detects the language of each message and
   answers in the same one. No Hindi or Hinglish.
8. UI: Tauri v2 + React + TypeScript + Vite + Tailwind + Zustand.
9. Allowed folders: Documents, Downloads, Desktop, plus `safety.projects_folder`, which you set.
10. Hotkeys: Alt+Space (command bar), Ctrl+Alt+Shift+X (kill switch). **Conflict note:** Alt+Space
    opens the Windows window menu and PowerToys Run; the app's registration takes priority if it
    succeeds. If PowerToys owns it, change `hotkeys.command_bar`.
11. **AI provider: Google Gemini** (your choice). It works with a free AI Studio key or a paid or
    credits key; you pick which in the key form. Model names and prices live in `config.toml`
    under `[models]`.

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
  CANCELLED then IDLE).
- Tauri app: connects to the core (reads `session.json` through a Rust command) and shows
  Connected / Disconnected with auto-reconnect. It has the API key form, a command bar (Esc
  sends cancel), a status orb, and chat bubbles. Global shortcuts are wired: Alt+Space shows
  or hides the window, and Ctrl+Alt+Shift+X is the kill switch.
- CI: GitHub Actions. Core runs on windows-latest and ubuntu-latest: ruff, mypy (strict on
  safety), pytest, and the TS-types drift check. The app type-checks on windows-latest.

### Phase 1: Brain + text chat ✅ (Gemini; code complete, tests green on Linux)
- **Quick commands, no AI** (`brain/quick.py`): the time, the date, battery / CPU / RAM / disk,
  opening a website, setting a reminder ("remind me in 10 minutes to call amma"), listing
  reminders, and help, in English, Tamil and Tanglish. They work without an API key, cost
  nothing, use no Gemini requests, and still go through the safety-gated executor.
- **Gemini adapter** (`brain/gemini.py`, the google-genai SDK; the only module that talks to
  Google): function calling with our own execution (automatic function calling off), thought
  signatures passed back unchanged, all results of one step sent together, tool schemas cleaned
  to what Gemini accepts, one retry on network errors and on a malformed function call, and every
  error turned into a plain reply (bad key, daily limit with the reset time, busy, no internet,
  blocked by Google's safety filter).
- **Agent loop** (`brain/agent.py`): every tool call goes through `ToolExecutor.execute` (policy,
  audit, approval card, undo). Limits per request: 20 tool calls and 300 seconds (config). Cancel
  keeps nothing from the cancelled turn. The last 6 turns are remembered. Your text and all tool
  output are masked for secrets before they reach Gemini. Replies come in your language.
- **Model router** (`brain/router.py`): Gemini 3.5 Flash Lite answers by default. "Think
  carefully" style requests go to Gemini Helium while its small free quota lasts. When a model's
  free daily quota runs out, JARVIS moves to Gemini 3.1 Flash Lite and tells you.
- **Privacy guard for free keys** (`safety/policy.py`, in code): Google may use free-tier prompts
  to improve its products, so with a free key JARVIS asks before it sends file contents,
  clipboard text or command output to Gemini. A paid or credits key sends them without the card,
  with storage turned off.
- **Usage and budget** (`brain/usage.py`): a free key counts requests per model against Google's
  free daily limits (they reset at midnight Pacific time, 1:30 PM in India). A paid key estimates
  the cost from token counts and the price table in config, then applies decision 6. A usage line
  under the status light shows the numbers, amber when you are close to a limit.
- **Reminder alerts** (`scheduler/reminders.py`): a due reminder pops up in every open JARVIS
  window. The core checks every 15 seconds and whenever a window connects; while no window is
  open, reminders wait.
- **Key settings**: the form takes your Gemini key and a Free / Paid-or-credits choice. The key
  goes to Windows Credential Manager; the choice is stored in the database.
- **Conversation storage**: every request and reply is saved (secrets masked) with the model,
  token counts and estimated cost.
- **Secret masking** also covers Google keys (`AIza...`) and written-out secrets such as
  `password=...` or `API_KEY: ...`.

### Phase 2 (in progress): tools + safety gate
Done:
- **Safety core:** `safety/shell_policy.py` (Tier 3 denylist for cmd, PowerShell and POSIX:
  permanent deletion, formatting, elevation, disabling Defender, the firewall or updates,
  `curl|sh` and `iwr|iex`, encoded commands, credential stores, system dirs), `safety/path_guard.py`
  (realpath and symlinks, allowed roots only, UNC blocked, sensitive paths Tier 3),
  `safety/policy.py` (the gate: path checks on every path-like argument including lists and
  `cwd`, mass-email cap, untrusted-context flag, unnamed-destination exfiltration check, no
  "always allow" for email, delete or after untrusted content, and the free-key privacy rule).
- **Tool registry** (`tools/registry.py`): Pydantic input models produce the tool definitions;
  Tier 1 tools must declare an undo handler. `tools/catalog.py` registers every tool in one place.
- **Safety-gated executor** (`tools/executor.py`): validate, gate, audit before, approval (60 s
  timeout counts as deny, edited args are re-validated and re-gated), run with timeout, audit
  after, undo journal. External output is wrapped in `<untrusted_data>` and sets the request's
  `untrusted_context` flag, so later risky calls show the provenance warning. `undo_last()` exists.
- **Audit log** (`audit/log.py`, before and after every call, args redacted) and **undo journal**
  (`audit/undo.py`).
- **Approval broker** (`orchestrator/approvals.py`): sends `approval_requested` cards with a
  spoken one-line readback and resolves them from `approval_response`. Cancel denies all pending
  approvals. Turns run as asyncio tasks, so cancel and approvals arrive mid-turn.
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
- web_search: check in Google's docs whether Gemini's built-in Google Search tool can run in the
  same request as our function tools; otherwise add a separate search step.
- Reminders: a Windows toast notification and a spoken reminder (the in-app alert is done).
- A settings screen to review and revoke always-allow rules. Activity log UI with undo buttons. Edit button
  on the card. Tray menu and a global kill switch that also stops browser actions and TTS.
- Scenario tests for 2, 3, 6, 8, 9, 11 now that the brain exists.

## Verification done in this session
- `uv run pytest -q`: 363 passed (no test calls the real Gemini API; a scripted stand-in model is used).
- `uv run ruff check .`: clean. `uv run mypy jarvis/safety jarvis/tools` (strict): clean; mypy is
  also clean on `jarvis/brain`, `jarvis/scheduler`, `jarvis/orchestrator` and `jarvis/server`.
- `gen_ts_types.py --check`: the protocol file is current. `npm run typecheck` and `npm run build`: clean.
- The screen was checked in a headless browser against a throwaway core (temporary folder, stand-in
  model): the key form, the Free / Paid choice, the usage line, a quick command and an AI reply.
- **Not done here:** a real Gemini request (there is no key in this container, and keys never go
  into chat), and compiling or running the Tauri app on Windows. Your first run is the real check.

## Try it on Windows (Phase 1)
1. Get a Gemini key: open aistudio.google.com, sign in, and choose **Get API key**. It is free.
2. In `core`, run `uv sync`, then `uv run jarvis-core`.
3. In `app`, run `npm install`, then `npm run tauri dev`. The window shows **Connected**.
4. Paste the key into the box, pick **Free** (or **Paid or credits** if billing or credits are on
   for that Google project), and press **Save**. The key goes to Windows Credential Manager.
5. Quick commands (no AI, free): "what time is it", "battery", "open youtube.com",
   "remind me in 2 minutes to drink water", "en reminders enna", "மணி என்ன".
6. AI requests: "what's in my Downloads folder?", "summarise notes.txt in Documents" (with a free
   key, a card asks before the file's text goes to Google), "think carefully about how to sort my
   Downloads folder".
7. The line under the status light shows free requests left today (or the spending on a paid key).
8. Esc, or Ctrl+Alt+Shift+X anywhere, cancels a request.

## Next
1. **Phase 2 (rest).** See "Still to do in Phase 2" above.
2. **Streaming replies** from Gemini (replies arrive whole for now).
3. Phases 3 to 8 as in the spec: memory, voice, vision and browser, Google and MCP, proactive
   features and computer use, packaging.

## Known issues / notes
- Not yet tested against the live Gemini API (no key in this container). The model names
  (`gemini-3.5-flash-lite`, `gemini-helium`, `gemini-3.1-flash-lite`), prices and free limits are
  in `config.toml` under `[models]`; if Google renames a model or changes a limit, change it there.
- Usage numbers are JARVIS's own count and estimate. Google's AI Studio usage page is the real record.
- Reminder alerts show inside the JARVIS window only for now (Windows toast and voice later).
- Saving a new key or key type starts Gemini's short-term conversation memory fresh.
- The optional `voice` extra was removed from `pyproject.toml` for now. openwakeword pulls
  `tflite-runtime` on Linux, which has no wheels for Python 3.12+, and that breaks uv's universal
  lock. It comes back in Phase 4 with Windows-only markers or a separate lock.
- `requires-python` is `>=3.12,<3.14` to keep the lock resolvable.
- The tray icon and menu are not implemented yet. The app icons are simple generated placeholders.
