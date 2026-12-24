# Phase 2 Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish Phase 2 so scenarios 2, 3, 6, 8, 9 and 11 pass on Windows: per-request undo, file-writing tools, PDF search, app control, background commands, Gemini web search, reminder toasts and speech, a complete kill switch, and the window's cards, activity log, permissions and tray menu.

**Architecture:** Everything still flows through `ToolExecutor.execute` and `PolicyEngine.evaluate`. New Windows behaviour sits behind the `Platform` interface (`core/jarvis/platform/`), with pure helpers that Linux CI can test. Protocol changes go into `server/events.py` and are regenerated into `app/src/lib/protocol.ts`.

**Tech Stack:** Python 3.12+ (FastAPI, Pydantic v2, sqlite3, google-genai 3.12, send2trash, psutil, new: pypdf), Tauri v2 + React + TypeScript + Zustand + Tailwind.

**Spec:** `docs/superpowers/specs/2026-12-24-phase2-completion-design.md` (rulings 1 to 16), on top of the original JARVIS spec sections 3, 5.1, 6.2, 6.4 to 6.7 and 14.

## Global Constraints

- Windows 10/11 first; OS-specific code only in `core/jarvis/platform/`; everything else runs on Linux CI.
- Every tool call goes through `ToolExecutor.execute`; the policy is code. Undo is not a model tool.
- Never hardcode secrets or model IDs; model IDs and prices live in config.
- Tests use `tmp_path` and FakeChatModel; never real folders, never the live Gemini API.
- Migrations are append-only (`PRAGMA user_version`); this plan adds migration 0003 only.
- New fixed replies exist in English, Tamil and Tanglish (`brain/replies.py`).
- ruff line length 110; mypy strict on `jarvis/safety` and `jarvis/tools`; a test for every module.
- No code in chat replies to the owner (office laptop). Commits end with the two attribution lines.
- Commands: `cd core && uv run pytest -q`, `uv run ruff check .`, `uv run mypy jarvis/safety jarvis/tools`,
  `uv run python scripts/gen_ts_types.py --check`; `cd app && npm run typecheck && npm run build`.

## Review Focus

1. Windows paths with spaces, "&", or Tamil letters passed to apps, rename and copy: always quoted, never through cmd.exe (Task 4 and Task 2 tests use such names).
2. Undo after the owner changed things by hand (file edited, folder no longer empty, name taken again): that step is refused, the others still run, and the refused one stays pending (Tasks 1 and 2).
3. Clock-time edge cases: 12 am, 12 pm, a time already past today, "tomorrow", and no am/pm (Task 7).
4. Stop while a card is open, while a command runs, while a reminder is being spoken, and "stop" typed when nothing runs (Task 8).
5. A free or missing Gemini key, or a reached budget, when the model asks for web search: a clear sentence, never a crash or a silent charge (Task 6).

---

### Task 1: Per-request undo

**Files:**
- Modify: `core/jarvis/storage/migrations.py` (append migration 0003)
- Modify: `core/jarvis/safety/policy.py`, `core/jarvis/audit/log.py`, `core/jarvis/audit/undo.py`, `core/jarvis/tools/executor.py`
- Modify: `core/jarvis/brain/quick.py`, `core/jarvis/brain/replies.py`, `core/jarvis/orchestrator/session.py`
- Test: `core/tests/unit/test_undo_requests.py` (new), `core/tests/unit/test_brain_quick.py`, `core/tests/unit/test_server.py`

**Interfaces:**
- Produces: migration 0003 adds `tool_calls.request_id TEXT` (+ index), `permissions.summary TEXT`, `brain_usage.searches INTEGER NOT NULL DEFAULT 0`; `user_version` becomes 3.
- Produces: `RequestContext.request_id: str` (default `uuid4().hex`).
- Produces: `AuditLog.begin(..., message_id=None, request_id: str | None = None) -> str`.
- Produces: `UndoJournal.latest_request_entries() -> list[dict]` (pending entries of the newest request that still has one, newest first; an entry with no request id is its own group) and `UndoJournal.entry_for_call(tool_call_id: str) -> dict | None`.
- Produces: `UndoReport(undone: list[str], failed: list[str])` with `nothing: bool`; `ToolExecutor.undo_request() -> UndoReport`; `ToolExecutor.undo_call(tool_call_id: str) -> UndoReport`. `undo_last()` stays as a thin wrapper (existing tests use it). Each undo step is audited as tool `undo:<tool>` and refused if an inverse path (keys from, to, path) now fails the path guard.
- Produces: quick intent `"undo"`; replies `undo_done`, `undo_partial`, `undo_nothing`.
- Produces: Session handles `ev.Undo` (tool_call_id set: that call; unset: the last request) and answers with a Notification titled "Undo". Refuses with code `busy` while a turn runs.

- [ ] **Step 1: Write the failing tests**
  - `test_migration_0003_adds_request_and_summary_columns`: `PRAGMA table_info` shows the three columns; `user_version == 3`.
  - `test_undo_reverses_every_action_of_the_last_request`: request A (create_folder `Sorted`, move a.txt and b.txt into it), request B (move c.txt). First `undo_request()` undoes only c.txt; the second undoes A newest first: a.txt and b.txt back, `Sorted` removed; a third reports `nothing`.
  - `test_undo_continues_past_a_failed_step_and_keeps_it_pending`: recreate a.txt at its original place; `failed` has one line naming a.txt, b.txt is back, and the a.txt entry is still pending.
  - `test_undo_call_reverses_only_that_action`.
  - `test_undo_refuses_paths_now_outside_allowed_roots`: an executor built with a different allowed root refuses the entry.
  - `test_undo_is_audited`: a `tool_calls` row with tool `undo:move` and status ok.
  - Quick: `test_undo_phrases_match` over "undo", "undo that", "undo it", "reverse that", "take that back", "adha undo pannu", "undo pannu", "thirumba maathu", "செயல்தவிர்", "திரும்பப் பெறு"; `test_undo_quick_reply` (done, partial, nothing, in en and ta).
  - Server: `test_undo_event_reverses_the_last_request` (quick reminder, then the undo event cancels it; a Notification titled "Undo" arrives) and `test_undo_that_quick_command`.
- [ ] **Step 2: Run them and watch them fail**
  Run: `cd core && uv run pytest tests/unit/test_undo_requests.py tests/unit/test_brain_quick.py tests/unit/test_server.py -q`
  Expected: FAIL (missing columns, `undo_request`, the undo intent).
- [ ] **Step 3: Implement** the interfaces above. `undo_request` walks `latest_request_entries()`; each handler failure goes to `failed` and leaves the entry pending.
- [ ] **Step 4: Run the tests and the whole suite**
  Run: `cd core && uv run pytest -q`
  Expected: PASS.
- [ ] **Step 5: Commit** ("Undo per request: undo that reverses the whole last request")

### Task 2: File-writing tools with card previews

**Files:**
- Create: `core/jarvis/tools/files_write.py`
- Modify: `core/jarvis/tools/registry.py`, `core/jarvis/tools/executor.py`, `core/jarvis/orchestrator/approvals.py`, `core/jarvis/server/events.py`, `core/jarvis/tools/files_more.py`, `core/jarvis/tools/catalog.py`
- Generate: `app/src/lib/protocol.ts`
- Test: `core/tests/unit/test_files_write.py` (new), `core/tests/unit/test_approvals.py`, `core/tests/safety/test_path_guard_and_policy.py`

**Interfaces:**
- Consumes: Task 1's journal and `RequestContext.request_id`.
- Produces: `ToolSpec.preview: Callable[[Any], Awaitable[str | None]] | None`; `ApprovalRequest.preview: str | None = None` (computed by the executor before asking; a failing preview gives None); `ApprovalRequestedPayload.preview: str | None = None`.
- Produces tools: `create_file(path, content)` Tier 1, undo sends the file to the Recycle Bin if its sha256 is unchanged; `edit_file(path, find=None, replace=None, replace_all=False, content=None)` Tier 2, exactly one of find+replace or content, unified-diff preview, backup in `data_dir()/undo_backups`, undo restores when the sha256 still matches; `rename(path, new_name)` Tier 1 (bare name only, same folder, case-only renames allowed); `copy(source, destination)` Tier 1, folders too, undo sends the copy to the Recycle Bin. Text files up to 1 MB, UTF-8, no NUL bytes; CRLF files keep CRLF.
- Produces: `delete` gets a preview listing the files.

- [ ] **Step 1: Write the failing tests**: `test_create_file_and_undo_sends_it_to_the_recycle_bin`, `test_create_file_refuses_to_overwrite`, `test_undo_create_file_refuses_after_the_file_changed`, `test_edit_file_find_replace_and_undo_restores_the_original`, `test_edit_file_needs_a_unique_match`, `test_edit_file_rewrite_keeps_crlf`, `test_edit_file_refuses_binary_and_large_files`, `test_edit_file_card_shows_a_diff` (the captured ApprovalRequest.preview has "-old" and "+new" lines), `test_rename_and_undo` (a name with spaces and "&"), `test_rename_rejects_paths_in_new_name` (`..`, `a/b`, `a\\b`, empty), `test_copy_file_and_folder_and_undo`, `test_delete_card_lists_the_files`, `test_broker_sends_preview`, safety `test_file_writes_outside_allowed_roots_are_blocked`.
- [ ] **Step 2: Run them and watch them fail** (`uv run pytest tests/unit/test_files_write.py tests/unit/test_approvals.py tests/safety -q`; Expected: FAIL, module missing).
- [ ] **Step 3: Implement**, register in the catalog, regenerate protocol.ts (`uv run python scripts/gen_ts_types.py`).
- [ ] **Step 4: Run** `uv run pytest -q` and `uv run python scripts/gen_ts_types.py --check`. Expected: PASS.
- [ ] **Step 5: Commit** ("File tools: create, edit with a diff card, rename and copy, all undoable")

### Task 3: PDF text and date ranges in file search

**Files:**
- Modify: `core/pyproject.toml` (add `pypdf`), `core/jarvis/tools/files_more.py`
- Create: `core/jarvis/tools/textract.py`
- Test: `core/tests/unit/test_textract.py` (new), `core/tests/unit/test_tools_more.py`

**Interfaces:**
- Produces: `extract_text(path: Path, max_chars: int) -> str | None` (text files by suffix; PDFs via pypdf, first 50 pages, files up to 20 MB; None for anything unreadable, encrypted or broken).
- Produces: `SearchInput.modified_after: date | None`, `modified_before: date | None` (inclusive local days); read_file returns PDF text.

- [ ] **Step 1: Write the failing tests** (a helper writes a minimal valid PDF with a text stream): `test_extract_text_reads_a_pdf`, `test_extract_text_skips_a_broken_pdf`, `test_read_file_returns_pdf_text`, `test_search_finds_a_pdf_by_its_content`, `test_search_by_date_range` (mtimes set with os.utime).
- [ ] **Step 2: Run them and watch them fail** (Expected: FAIL, no textract module).
- [ ] **Step 3: Implement** (`uv add pypdf`).
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** ("Search inside PDFs and by date range")

### Task 4: App control (open_app, focus_window, close_app)

**Files:**
- Create: `core/jarvis/platform/windows_apps.py` (pure catalog and helpers)
- Modify: `core/jarvis/platform/base.py`, `core/jarvis/platform/windows.py`, `core/jarvis/tools/apps.py`, `core/jarvis/safety/policy.py`, `core/jarvis/config.py`, `core/jarvis/tools/catalog.py`
- Test: `core/tests/unit/test_windows_apps.py` (new), `core/tests/unit/test_apps.py`, `core/tests/safety/test_path_guard_and_policy.py`

**Interfaces:**
- Produces: `AppEntry(key, label, kind: Literal["exe", "vscode", "uri", "explorer"], target: str, image: str | None, title_hint: str | None)`; `resolve_app(name: str, extra: Mapping[str, str]) -> AppEntry | None`; `launch_spec(entry, path: Path | None, find_code: Callable[[], Path | None]) -> tuple[str, str]` (file and argument string for ShellExecute; arguments quoted; explorer with a file uses `/select,"..."`); `find_vscode(env: Mapping[str, str], exists: Callable[[Path], bool], which: Callable[[str], str | None]) -> Path | None`; `pick_window(windows: Sequence[tuple[int, str]], query: str, hint: str | None) -> tuple[int, str] | None`; `PROTECTED_IMAGES`.
- Produces: `Platform.open_app(name, path, extra) -> str`, `Platform.focus_window(query, extra) -> str`, `Platform.close_app(name, extra) -> str`; the generic platform raises NotImplementedError with a Windows-only sentence.
- Produces: `AppsConfig(extra: dict[str, str])` (absolute .exe paths only, validated) at `JarvisConfig.apps`.
- Produces tools: `open_app(app, path=None)` Tier 1, `focus_window(query)` Tier 1, `close_app(app)` Tier 2. Policy: open_app with an executable or script `path` is Tier 2.

- [ ] **Step 1: Write the failing tests**: name resolution ("VS Code", "vscode", "visual studio code", "code", "notepad", "file explorer", "settings"); unknown name gives None; extra entries must be absolute .exe paths; `launch_spec` quotes a path with spaces and "&"; explorer with a file uses /select; `find_vscode` finds the user install, the system install and the code.cmd neighbour; `pick_window` prefers an exact title, then a title hint, then a substring; protected images refused by close_app; `WindowsPlatform.open_app` calls os.startfile(file, "open", args) (monkeypatched with raising=False); `WindowsPlatform.close_app` runs taskkill with /IM and without /F (monkeypatched subprocess.run); the open_app tool on the generic platform returns an error sentence; safety: open_app with a .bat path asks (Tier 2).
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement**; focus_window uses ctypes (EnumWindows, IsWindowVisible, GetWindowTextW, IsIconic, ShowWindow, SetForegroundWindow) imported inside the method so Linux imports stay clean.
- [ ] **Step 4: Run** `uv run pytest -q` and mypy. Expected: PASS.
- [ ] **Step 5: Commit** ("Apps: open, focus and close apps by name on Windows")

### Task 5: Background commands

**Files:**
- Modify: `core/jarvis/tools/shell.py`, `core/jarvis/platform/base.py`, `core/jarvis/platform/windows.py`
- Test: `core/tests/unit/test_shell_tool.py` (new)

**Interfaces:**
- Produces: `RunCommandInput.background: bool = False`; `Platform.start_background(argv: list[str], cwd: str | None, env: dict[str, str]) -> int` (pid). Windows: `CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP` (literal constants), stdin DEVNULL. Generic: new session, output to DEVNULL.
- The summary says the process id and that it runs in its own window; the kill switch does not stop it (ruling 8).

- [ ] **Step 1: Write the failing tests**: `test_background_command_returns_at_once` (Linux: `sleep 5` returns in under 2 s with a live pid; the test kills it), `test_foreground_command_still_waits_and_reports_exit_code`, `test_windows_background_opens_a_new_console` (monkeypatched Popen sees the flags and the scrubbed env), `test_allowlisted_background_command_runs_without_a_card` (executor with an approver that fails the test if called).
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** ("run_command can start servers in their own window")

### Task 6: Web search with Google Search grounding

**Files:**
- Modify: `core/jarvis/brain/types.py`, `core/jarvis/brain/gemini.py`, `core/jarvis/brain/usage.py`, `core/jarvis/config.py`, `core/jarvis/brain/services.py`, `core/jarvis/tools/web.py`, `core/jarvis/tools/catalog.py`
- Create: `core/jarvis/brain/search.py`
- Test: `core/tests/unit/test_web_search.py` (new), `core/tests/unit/test_brain_gemini.py`, `core/tests/unit/test_brain_usage.py`

**Interfaces:**
- Produces: `SearchAnswer(text: str, sources: list[tuple[str, str]], queries: int, usage: Usage)`; `Searcher` protocol (`async search(*, model: str, query: str) -> SearchAnswer`, `async aclose()`); `make_gemini_searcher(key: str, timeout_s: float) -> Searcher` (one request with `types.Tool(google_search=types.GoogleSearch())` only; sources from `candidate.grounding_metadata.grounding_chunks[].web` title and uri; queries = max(1, len(web_search_queries)); SDK errors mapped like `complete`).
- Produces: `WebSearch(config, settings, meter, searcher_factory, get_key=secrets.get_secret)` with `async search(query: str) -> SearchAnswer`, raising `SearchUnavailable(message)` for no key, a free key (offers the browser) or a reached budget.
- Produces: `ModelsConfig.search_usd_per_query = 0.014`, `ModelsConfig.free_searches_per_month = 5000`; `UsageMeter.record(model, key_type, usage, searches: int = 0) -> float`; `UsageMeter.searches_this_month() -> int`.
- Produces tool: `web_search(query)` Tier 0, untrusted, registered only when a backend is given (`build_registry(config, conn, web_search=...)`).

- [ ] **Step 1: Write the failing tests**: `test_web_search_with_a_paid_key_returns_text_and_sources`, `test_web_search_with_a_free_key_explains_and_offers_the_browser`, `test_web_search_without_a_key_explains`, `test_web_search_refused_when_the_budget_is_reached`, `test_search_cost_counts_after_the_free_allowance` (free allowance 1: the first search costs only tokens, the second adds 0.014), `test_gemini_searcher_parses_grounding_metadata` (fake client, like the existing FakeClient), `test_gemini_searcher_maps_errors`.
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q` and mypy. Expected: PASS.
- [ ] **Step 5: Commit** ("Web search through Gemini's Google Search grounding (paid keys)")

### Task 7: Reminders at clock times, Windows toasts and speech

**Files:**
- Modify: `core/jarvis/brain/quick.py`, `core/jarvis/platform/base.py`, `core/jarvis/platform/windows.py`, `core/jarvis/scheduler/reminders.py`, `core/jarvis/server/app.py`, `core/jarvis/config.py`, `core/jarvis/brain/services.py`
- Create: `core/jarvis/voice/speaker.py`
- Test: `core/tests/unit/test_brain_quick.py`, `core/tests/unit/test_reminder_scheduler.py`, `core/tests/unit/test_speaker.py` (new), `core/tests/unit/test_windows_alerts.py` (new)

**Interfaces:**
- Produces: `next_clock_time(now: datetime, hour: int, minute: int, meridiem: str | None, day: str | None) -> datetime | None` (12 am is 00:00, 12 pm is 12:00, no meridiem means the next time that hour comes round, a past time today rolls to tomorrow) and clock-time reminder patterns in English, Tanglish and Tamil.
- Produces: `Platform.show_notification(title: str, body: str) -> bool`; `Platform.speak(text: str, fallback: str) -> subprocess.Popen[bytes] | None` (Windows: PowerShell 5.1, data on stdin as JSON; a Tamil voice is used when installed, otherwise the fallback line).
- Produces: `Speaker(get_platform=get_platform)` with `say(text: str) -> None`, `stop() -> None`, `speaking: bool`; BrainServices gets `speaker`.
- Produces: `ReminderScheduler(conn, notify, *, alert: Callable[[str], Awaitable[bool]] | None = None, clock, interval_s)`; a reminder is fired when a window got it or the alert succeeded.
- Produces: `RemindersConfig(os_notification: bool = True, speak: bool = True)` at `JarvisConfig.reminders`.

- [ ] **Step 1: Write the failing tests**: phrases at a fixed now 15:00 IST: "remind me to call Mom at 7 pm" gives 19:00 today; at now 20:00 it gives 19:00 tomorrow; "at 7:30 am remind me to take tablets"; "remind me to pay rent tomorrow at 9 am"; "remind me to stretch at 7" gives 19:00; "at 12 am" gives 00:00; "remind me at 13 pm to x" does not match; Tanglish "saayangaalam 7 manikku Amma ku call pannanum nu remind pannu"; Tamil "மாலை 7 மணிக்கு அம்மாவை அழைக்க நினைவூட்டு". Scheduler: `test_reminder_fires_without_a_window_when_the_alert_works`, `test_reminder_stays_pending_when_nothing_delivered`. Windows alerts: the toast and speech scripts receive the text on stdin and never in argv (monkeypatched subprocess). Speaker: `test_stop_kills_the_speech_process`, `test_new_speech_replaces_the_old_one`.
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement**; server/app.py builds the alert from config (toast, then speech).
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** ("Reminders: clock times, Windows notifications and spoken alerts")

### Task 8: Kill switch everywhere

**Files:**
- Modify: `core/jarvis/orchestrator/session.py`, `core/jarvis/brain/quick.py`
- Test: `core/tests/unit/test_kill_switch.py` (new)

**Interfaces:**
- Consumes: Task 7's `Speaker` on BrainServices.
- Produces: `is_stop_command(text: str) -> bool` (stop, cancel, stop it, niruthu, nirutthu, stop pannu, நிறுத்து, நிறுத்துங்கள்); Session cancels when it arrives while a turn runs; when idle it replies that nothing is running (all three languages). `Session.cancel` also calls `speaker.stop()`.

- [ ] **Step 1: Write the failing tests**: `test_typing_stop_while_a_card_is_open_cancels`, `test_cancel_kills_the_running_command_and_skips_later_steps` (an allowlisted command writes its pid and sleeps; after cancel the pid is gone and the next scripted tool call never ran), `test_cancel_stops_speech`, `test_stop_when_idle_says_nothing_is_running`.
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** ("Kill switch: typed stop, speech stop, nothing runs after cancel")

### Task 9: Agent: the model's note on cards, audit ids, plan checklist

**Files:**
- Create: `core/jarvis/tools/plan.py`
- Modify: `core/jarvis/brain/agent.py`, `core/jarvis/brain/prompt.py`, `core/jarvis/orchestrator/approvals.py`, `core/jarvis/orchestrator/session.py`, `core/jarvis/server/events.py`, `core/jarvis/tools/catalog.py`
- Generate: `app/src/lib/protocol.ts`
- Test: `core/tests/unit/test_brain_agent.py`, `core/tests/unit/test_approvals.py`, `core/tests/unit/test_plan_tool.py` (new)

**Interfaces:**
- Produces: the agent passes the model's accompanying text (redacted, 300 chars) as `reason` to `execute`; `ApprovalRequestedPayload.reason` is always the policy reasons; new `ApprovalRequestedPayload.model_note: str | None`; the budget card has no model note.
- Produces: `ToolFinishedPayload.audit_id: str | None` (the executor's tool_call id, used by undo buttons).
- Produces: `update_plan(steps: list[{text, status}])` Tier 0 (max 20 steps); after it succeeds the agent sends `PlanUpdated(turn_id, steps)`. `Agent.run_turn(text, turn_id: str = "")`; Session passes the event id. The system prompt asks for update_plan on tasks with three or more steps.

- [ ] **Step 1: Write the failing tests**: `test_model_note_reaches_the_card`, `test_budget_card_has_no_model_note`, `test_tool_finished_carries_the_audit_id`, `test_update_plan_sends_plan_updated`, `test_update_plan_rejects_more_than_20_steps`, `test_prompt_mentions_update_plan`.
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement**; regenerate protocol.ts.
- [ ] **Step 4: Run** `uv run pytest -q` and the gen check. Expected: PASS.
- [ ] **Step 5: Commit** ("Cards show the AI's stated reason; plan checklist; audit ids for undo")

### Task 10: Window: confirmation card, tool cards, plan checklist

**Files:**
- Modify: `app/src/components/ConfirmCard.tsx`, `app/src/state/store.ts`, `app/src/App.tsx`
- Create: `app/src/components/ToolCard.tsx`, `app/src/components/PlanChecklist.tsx`, `app/src/lib/diff.ts`

**Interfaces:**
- Consumes: Task 2's `preview`, Task 9's `model_note`, `audit_id` and plan_updated.
- Produces: ConfirmCard shows policy reasons, the AI's note labelled as its own words, the preview (diff lines coloured by `classifyDiffLine(line): "add" | "remove" | "context" | "header"`) or the arguments, and Approve / Edit / Deny / Always allow; Edit opens a JSON editor and sends `choice: "edit"` with `edited_args` (invalid JSON shows an error and sends nothing). Tool cards per turn (status, summary, collapsible arguments, Undo when undoable, sending `undo` with the audit id). The plan checklist renders plan_updated steps.

- [ ] **Step 1: Implement the components and store changes.**
- [ ] **Step 2: Verify** `cd app && npm run typecheck && npm run build`. Expected: both succeed.
- [ ] **Step 3: Commit** ("Window: edit and diff on cards, tool activity cards, plan checklist")

### Task 11: Activity log and always-allow review

**Files:**
- Modify: `core/jarvis/server/events.py`, `core/jarvis/audit/log.py`, `core/jarvis/safety/permissions.py`, `core/jarvis/tools/executor.py`, `core/jarvis/orchestrator/session.py`
- Generate: `app/src/lib/protocol.ts`
- Create: `app/src/components/ActivityLog.tsx`, `app/src/components/SettingsPanel.tsx`
- Modify: `app/src/state/store.ts`, `app/src/App.tsx`
- Test: `core/tests/unit/test_activity.py` (new), `core/tests/safety/test_permissions.py`, `core/tests/unit/test_server.py`

**Interfaces:**
- Produces client events: `activity_query {tool?, tier?, since?, limit=100}`, `permissions_query {}`, `permission_revoke {rule_id}`; server events: `activity_list {entries: [ActivityEntry]}`, `permissions_list {rules: [PermissionRule]}`, `undo_done {undone, failed, message}`.
- Produces: `ActivityEntry(id, tool, args, risk_tier, decision, status, summary, started_at, undoable)`; `AuditLog.query(tool, tier, since, limit) -> list[dict]` with `undoable` from pending journal entries; `PermissionStore.allow(tool, args)` stores a redacted one-line summary; `PermissionStore.rules() -> list[dict]`; `PermissionStore.revoke(rule_id) -> bool`.
- Window: tabs Chat / Activity / Settings; Activity filters by tool, tier and date (today, 7 days, 30 days, all) with Undo buttons; Settings lists always-allow rules with Revoke.

- [ ] **Step 1: Write the failing tests**: `test_query_filters_by_tool_tier_and_date`, `test_query_marks_undoable_entries`, `test_rules_show_a_summary_and_revoke_removes_one`, server `test_activity_query_round_trip`, `test_permission_revoke_round_trip`, `test_undo_event_sends_undo_done`.
- [ ] **Step 2: Run them and watch them fail.**
- [ ] **Step 3: Implement core, regenerate protocol.ts, then the window tabs.**
- [ ] **Step 4: Run** `cd core && uv run pytest -q`, the gen check, and `cd app && npm run typecheck && npm run build`. Expected: PASS.
- [ ] **Step 5: Commit** ("Activity log with filters and undo; review and revoke always-allow rules")

### Task 12: Tray menu

**Files:**
- Modify: `app/src-tauri/Cargo.toml` (tauri feature `tray-icon`), `app/src-tauri/src/main.rs`, `app/src/App.tsx`

**Interfaces:**
- Produces: a tray icon with Show or hide JARVIS, Stop (emits `kill-switch`), Settings (shows the window and emits `open-settings`), Quit. Left click toggles the window. App.tsx listens for `open-settings` and switches to the Settings tab.

- [ ] **Step 1: Implement** (verify the Tauri v2 tray API in its docs first).
- [ ] **Step 2: Verify** `cd app/src-tauri && cargo check` and `cd app && npm run typecheck && npm run build`. Expected: all succeed.
- [ ] **Step 3: Commit** ("Tray menu: show, stop, settings, quit")

### Task 13: Scenario acceptance tests and docs

**Files:**
- Create: `core/tests/acceptance/__init__.py`, `core/tests/acceptance/test_phase2_scenarios.py`
- Modify: `PROGRESS.md`, `README.md`, `CLAUDE.md`

**Interfaces:**
- Consumes: everything above, through the WebSocket server with FakeChatModel scripts and a fake platform.

- [ ] **Step 1: Write the scenario tests**: `test_scenario_2_organize_downloads_then_undo_that`, `test_scenario_3_delete_tmp_files_after_approval` (send2trash monkeypatched, card preview lists the files), `test_scenario_6_find_the_lease_pdf_and_open_it`, `test_scenario_8_open_vs_code_and_start_the_dev_server` (allowlisted: no card; not allowlisted: card), `test_scenario_9_reminder_at_7_pm_notifies_and_speaks` (fake clock and platform), `test_scenario_11_stop_mid_task`.
- [ ] **Step 2: Run them**; any failure is a bug in the task that owns it: fix with a failing test first.
- [ ] **Step 3: Update the docs** (Phase 2 done, try-it-on-Windows steps, known issues, CLAUDE.md notes for new modules).
- [ ] **Step 4: Run every check**: pytest, ruff, mypy (safety, tools, and brain orchestrator server scheduler voice platform), gen check, npm typecheck and build, cargo check.
- [ ] **Step 5: Commit and push** ("Phase 2 scenarios pass; docs")
