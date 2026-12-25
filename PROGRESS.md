# PROGRESS

_Last updated: 2026-12-24 (Phase 2: tools and the safety gate)._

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

### Phase 2: Tools + safety gate ✅ (code complete, tests green on Linux)
Spec scenarios 2, 3, 6, 8, 9 and 11 pass end to end through the WebSocket server
(`core/tests/acceptance/test_phase2_scenarios.py`, with a scripted stand-in model and a fake
platform, so nothing real opens or speaks). The safety test suite passes 100%.

**The safety gate**
- `safety/shell_policy.py`: a Tier 3 denylist for cmd, PowerShell and POSIX (permanent deletion,
  formatting, elevation, disabling Defender, the firewall or updates, `curl|sh` and `iwr|iex`,
  encoded commands, credential stores, system folders). Then your exact allowlist, then the
  read-only allowlist; anything else asks.
- `safety/path_guard.py`: real paths (symlinks followed), allowed folders only, UNC and device paths
  blocked, credential folders Tier 3. An allowed folder itself can't be moved, renamed or deleted.
- `safety/policy.py`: one gate for every call. It checks every path-like argument, caps mass
  email, flags actions that follow untrusted content, blocks unnamed destinations after untrusted
  content, applies the free-key privacy rule, and never offers "always allow" for email, delete or
  after untrusted content.
- `tools/executor.py`: validate, gate, audit, ask, run with a timeout, audit again, record undo.
  Text from files, web pages and the clipboard reaches the AI wrapped in `<untrusted_data>`; the
  window shows the plain text.
- **Undo** (`audit/undo.py`, migration 0003): "undo that" (English, Tamil, Tanglish) reverses every
  action of the last request, newest first. Each tool card and activity entry can undo exactly its
  own action. Undo steps are audited and refused if their paths left the allowed folders.
- **Kill switch**: Ctrl+Alt+Shift+X, Esc in the bar, the Stop button, the tray's Stop item, or
  typing stop, cancel, never mind, niruthu or நிறுத்து. It answers an open card with No, stops
  the turn, silences speech, and kills a running command together with everything it started.
  Nothing runs after it. Approved background windows (dev servers) keep running.

**Tools** (Tier 0 runs, Tier 1 runs and can be undone, Tier 2 asks first)
- Files: list_dir, read_file (text, PDFs up to 50 pages, UTF-16), file_info and search_files (name,
  modified dates, text inside files and PDFs) at Tier 0. move, create_folder, create_file, rename
  and copy at Tier 1 (create and copy never overwrite). edit_file at Tier 2 with a coloured diff on
  the card (Windows line endings and byte-order marks kept, original backed up). delete at Tier 2,
  to the Recycle Bin only, with the files listed on the card.
- Apps: open_app (a catalog of common Windows apps plus exe paths you configure, started without
  cmd.exe), focus_window, close_app (asks, closes gently, never closes Windows or security
  software), open_file and open_url.
- run_command: scrubbed environment, no prompts, timeout, truncated and redacted output.
  `background=true` starts dev servers in their own PowerShell window and returns at once.
- web_search (paid key only) through Gemini's Google Search grounding, with sources. fetch_page:
  public http(s) only, private networks blocked even after redirects.
- Reminders: create, cancel and list. Quick commands understand clock times ("at 7 pm", "tomorrow
  at 9 am", "saayangaalam 7 manikku"). A due reminder shows in every open window, as a Windows
  notification, and is said aloud.
- Also get_datetime, system_info, list_running_apps, read_clipboard and write_clipboard, and
  update_plan, which shows a checklist in the window for tasks with three or more steps.

**The window and the tray**
- Confirmation cards: the plain question, why the safety policy asks, the AI's own note shown apart
  and labelled as its words, a diff or file-list preview, a countdown to auto-deny, and Approve,
  Edit (JSON, checked again by the core), Deny and Always allow (when offered).
- Each tool call gets a card with status, summary, details and Undo. Plans show as a checklist.
- Tabs: **Chat**, **Activity** (every action, filtered by tool, risk tier and date, with Undo) and
  **Settings** (the Gemini key, plus always-allow rules with Revoke).
- Tray menu: Show or hide, Stop everything, Settings, Quit. Closing the window keeps JARVIS in the
  tray; hovering the icon shows what it is doing.
- A keychain that can't be read (blocked by policy) now counts as "no key saved" instead of
  breaking sign-in.

## Verification done in this session
- `uv run pytest -q`: 593 passed, including the six scenario tests. No test calls the real Gemini API.
- `uv run ruff check .`: clean. mypy (strict) is clean on `jarvis/safety` and `jarvis/tools`, and
  also on `jarvis/brain`, `orchestrator`, `server`, `scheduler`, `voice` and `platform`.
- `gen_ts_types.py --check`: the protocol file is current. `npm run typecheck` and `npm run build`:
  clean. `cargo check` on the Tauri app: clean.
- The window was checked in a headless browser, against a scripted core and against the real core
  in a temporary folder: cards, edit and diff, tool cards, the plan checklist, the activity log with
  undo, and revoking a rule.
- **Not done here:** a real Gemini request (no key in this container), and building or running
  the app on Windows. The PowerShell scripts (notifications, speech, apps, windows) were only
  parse-checked with PowerShell 7 on Linux. Your first Windows run is the real check.

## Try it on Windows (Phase 2)
1. In `core`: `uv sync`, then `uv run jarvis-core`. In `app`: `npm install`, then `npm run tauri dev`.
2. If you haven't yet, save your Gemini key in **Settings** (Free, or Paid or credits).
3. Set `safety.projects_folder` in `config.toml` if you want a projects folder allowed.
4. Try, in order:
   - "Organize my Downloads folder by file type", then "undo that".
   - "Delete the .tmp files in my Projects folder" (a card lists the files; they go to the
     Recycle Bin only after you approve).
   - "Find the lease PDF I downloaded last month".
   - "Open VS Code with my project and start the dev server" (a card asks before `npm run dev`;
     add that exact command to `safety.allowlisted_commands` to skip the card).
   - "Remind me to call Mom at 7 pm" (or "in 2 minutes" to test it now: a Windows notification
     and a spoken reminder).
   - Start a long command, then type "stop" or press Ctrl+Alt+Shift+X.
5. Open **Activity** to see and undo actions, and **Settings** to review always-allow rules.
6. Right-click the tray icon for Show or hide, Stop everything, Settings and Quit. Closing the
   window keeps JARVIS in the tray.

## In progress
- **Phase 3: memory.** Plan drafted on 2026-12-25 in the 13:25 IST time box: docs/superpowers/plans/2026-12-25-phase3-memory.md (11 tasks, decisions and review focus). No Phase 3 code yet. Two points to confirm with the owner before building: Claude's memory tool does not apply (the brain is Gemini), and the local embedding model needs PyTorch (a large download), so vectors are planned as an optional extra after keyword search.

## Next
1. **Phase 3: memory**, as in the spec: build the plan above (profile, episodic and procedural memory, extraction, hybrid retrieval, Memory tab, document indexing, scenario 7, export and wipe).
2. **Streaming replies** from Gemini (replies arrive whole for now).
3. Phases 4 to 8 as in the spec: voice, vision and browser, Google and MCP, proactive features and
   computer use, packaging.

## Known issues / notes
- Not yet tested against the live Gemini API (no key in this container). The model names
  (`gemini-3.5-flash-lite`, `gemini-helium`, `gemini-3.1-flash-lite`), prices and free limits are
  in `config.toml` under `[models]`; if Google renames a model or changes a limit, change it there.
- Usage numbers are JARVIS's own count and estimate. Google's AI Studio usage page is the real record.
- Web search: Google asks apps that show grounded answers to also show its "Search Suggestions";
  JARVIS shows the answer and sources but not the suggestions yet.
- Windows notifications appear under the name "Windows PowerShell": they borrow PowerShell's app
  id so they work without installing JARVIS. Packaging (Phase 8) gives JARVIS its own.
- Spoken Tamil: JARVIS speaks with the classic Windows (SAPI) voices, and the Tamil voice that
  Windows Settings installs is usually not one of them. So a Tamil reminder is said as a short
  Tanglish line ("Ungalukku oru reminder irukku.") in an English voice, while the notification shows
  the full Tamil text. Proper Tamil speech comes with the voice phase (Phase 4).
- Reminder summaries from the reminder tools show times in UTC (quick-command replies use your
  local time).
- Tray: mute mic and pause assistant come with voice (Phase 4). The window gives no notice the
  first time it closes to the tray.
- Saving a new key or key type starts Gemini's short-term conversation memory fresh.
- The optional `voice` extra was removed from `pyproject.toml` for now. openwakeword pulls
  `tflite-runtime` on Linux, which has no wheels for Python 3.12+, and that breaks uv's universal
  lock. It comes back in Phase 4 with Windows-only markers or a separate lock.
- `requires-python` is `>=3.12,<3.14` to keep the lock resolvable.
- The app icons are simple generated placeholders.
