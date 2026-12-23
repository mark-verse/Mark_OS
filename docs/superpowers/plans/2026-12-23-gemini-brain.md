# Gemini Brain Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. In this session the plan runs natively (superpowers:executing-plans): no subagents unless the owner asks.

**Goal:** Give JARVIS a Gemini-powered brain that chats in English, Tamil and Tanglish, uses the existing safety-gated tools, and works with a free or a paid Gemini key.

**Architecture:** A provider-neutral `jarvis/brain` package (types, Gemini adapter, router, usage meter, quick commands, agent loop) plugged into the per-connection `Session`. Every tool call still goes through `ToolExecutor.execute`; a new privacy rule in `PolicyEngine` asks before private data reaches Google's free tier. Usage is stored in SQLite (migration 2).

**Tech Stack:** Python 3.12, google-genai 3.12 (`client.aio.models.generate_content`), Pydantic v2, SQLite, FastAPI WebSocket, zoneinfo + tzdata, React/Zustand UI.

**Spec:** `docs/superpowers/specs/2026-12-23-gemini-brain-design.md`

## Global Constraints

- Python `>=3.12,<3.14`; ruff line length 110; `uv run mypy jarvis/safety jarvis/tools` stays strict-clean.
- New dependencies: `google-genai>=3.12,<4` and `tzdata>=2024.1` (core dependencies); remove the `brain = ["anthropic>=0.40"]` extra.
- Model IDs, thinking levels, prices and free limits live only in `config.py` defaults and `config.example.toml`. The API key lives only in the keychain under `secrets.GEMINI_API_KEY = "gemini_api_key"`.
- Every tool call goes through `ToolExecutor.execute`. Policy stays code in `jarvis/safety/policy.py`.
- OS-specific code only in `jarvis/platform/`.
- Tests are offline (no Google calls), use `tmp_path`, and rely on `conftest.py`'s temp `JARVIS_HOME` and in-memory keyring.
- User-facing replies come from `jarvis/brain/replies.py` in three languages: `en`, `ta` (Tamil script), `tanglish`.
- Commits end with the two trailer lines from the session instructions; no model identifiers in code or commits.

## Review Focus

1. The model answers with no text and no tool calls: the user gets a helpful line, never an empty bubble. Test: Task 9 `test_empty_model_reply_gets_fallback_text`.
2. The model calls an unknown tool or sends wrong arguments: the error goes back to the model and the turn continues. Test: Task 9 `test_unknown_tool_and_bad_args_go_back_to_model`.
3. A pasted key has spaces or a newline, or is empty: it is stored stripped, and an empty key is refused with a clear error. Tests: Task 11 `test_settings_update_saves_key_and_type`, `test_empty_key_is_refused`.
4. The user types a secret (an API key): it is masked before it reaches Google. Test: Task 9 `test_user_secret_is_redacted_before_model`.
5. Cancel while waiting for Google: the turn stops, nothing half-finished enters the history, and the next request works. Test: Task 9 `test_cancel_mid_request_commits_nothing`.

---

### Task 1: Storage for usage and app settings

**Files:**
- Modify: `core/jarvis/storage/migrations.py` (append migration 2; never edit migration 1)
- Create: `core/jarvis/storage/settings.py`
- Test: `core/tests/unit/test_settings_store.py`; update any test asserting schema version 1 to `len(MIGRATIONS)`

**Interfaces:**
- Produces: tables `brain_usage(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day_pt TEXT, day_local TEXT, month_local TEXT, model TEXT, key_type TEXT, tokens_in INTEGER, tokens_cached INTEGER, tokens_out INTEGER, cost_usd REAL)` with indexes on `(model, day_pt)` and `(month_local)`, and `app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)`.
- Produces: `KeyType = Literal["free", "paid"]`; `class AppSettings(conn)` with `get(key: str, default: str | None = None) -> str | None`, `set(key: str, value: str) -> None`, `key_type() -> KeyType`, `set_key_type(value: str) -> None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_migration_2_creates_tables():
    conn = open_database(":memory:")
    assert schema_version(conn) == 2
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"brain_usage", "app_settings"} <= names

def test_settings_roundtrip():
    s = AppSettings(open_database(":memory:"))
    assert s.get("missing", "x") == "x"
    s.set("a", "1"); s.set("a", "2")
    assert s.get("a") == "2"

def test_key_type_defaults_to_free_and_persists():
    conn = open_database(":memory:")
    assert AppSettings(conn).key_type() == "free"
    AppSettings(conn).set_key_type("paid")
    assert AppSettings(conn).key_type() == "paid"

def test_set_key_type_rejects_unknown():
    with pytest.raises(ValueError):
        AppSettings(open_database(":memory:")).set_key_type("gold")

def test_corrupt_key_type_reads_as_free():
    conn = open_database(":memory:")
    AppSettings(conn).set("key_type", "weird")
    assert AppSettings(conn).key_type() == "free"
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_settings_store.py -q`
Expected: FAIL (ImportError for `jarvis.storage.settings`).

- [ ] **Step 3: Implement migration 2 and `AppSettings` in the files above**

`set` uses `INSERT ... ON CONFLICT(key) DO UPDATE` and commits.

- [ ] **Step 4: Run the whole suite**

Run: `cd core && uv run pytest -q`
Expected: all pass (fix any schema-version assertion to `len(MIGRATIONS)`).

- [ ] **Step 5: Commit** (`Storage: usage table and app settings (migration 2)`)

---

### Task 2: Brain configuration

**Files:**
- Modify: `core/jarvis/config.py`, `config.example.toml` (repo root)
- Test: `core/tests/unit/test_config_brain.py`

**Interfaces:**
- Produces in `config.py`: `ThinkingLevel = Literal["minimal", "low", "medium", "high", "xhigh"]`; `ModelPrice(input: float, output: float, cached: float = 0.0)` (USD per 1M tokens); `FreeLimit(rpm: int, rpd: int)`; `ModelsConfig(fast, default, deep: str, fallbacks: list[str], fast_thinking, default_thinking, deep_thinking: ThinkingLevel, prices: dict[str, ModelPrice], free_limits: dict[str, FreeLimit])`; `BrainConfig(provider: Literal["gemini"], quick_commands: bool, history_turns: int, max_output_tokens: int, request_timeout_s: float)`; `JarvisConfig.brain`.
- Defaults (verbatim from the spec): fast and default `gemini-3.5-flash-lite`, deep `gemini-helium`, fallbacks `["gemini-3.1-flash-lite"]`; thinking `minimal` / `low` / `medium`; prices `gemini-3.5-flash-lite` 0.30/2.50/0.03, `gemini-3.1-flash-lite` 0.25/1.50/0.025, `gemini-helium` 1.50/7.50/0.075; free limits 3.5 Flash-Lite rpm 10 rpd 500, 3.1 Flash-Lite rpm 10 rpd 500, Helium rpm 5 rpd 20; brain: quick commands on, history 6 (0 to 50), max output 8192 (256 to 65536), timeout 60 s; budget daily 1.0, monthly 10.0, warn 0.8.
- `prices` and `free_limits` merge user entries over the defaults (a `mode="before"` validator), so a TOML file that adds one model keeps the others.

- [ ] **Step 1: Write the failing tests**

```python
def test_brain_defaults():
    c = JarvisConfig()
    assert (c.models.default, c.models.deep) == ("gemini-3.5-flash-lite", "gemini-helium")
    assert c.models.fallbacks == ["gemini-3.1-flash-lite"]
    assert (c.models.default_thinking, c.models.deep_thinking) == ("low", "medium")
    assert (c.budget.daily_usd, c.budget.monthly_usd) == (1.0, 10.0)
    assert (c.brain.history_turns, c.brain.max_output_tokens) == (6, 8192)
    assert c.models.prices["gemini-helium"].output == 7.50
    assert c.models.free_limits["gemini-helium"].rpd == 20
    assert c.models.free_limits["gemini-3.5-flash-lite"].rpd == 500

def test_toml_override_merges_prices(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[models.prices."my-model"]\ninput = 1.0\noutput = 2.0\n', encoding="utf-8")
    prices = load_config(p).models.prices
    assert "my-model" in prices and "gemini-helium" in prices

def test_invalid_thinking_level_rejected():
    with pytest.raises(ValidationError):
        ModelsConfig(deep_thinking="huge")

def test_example_config_matches_defaults():
    example = load_config(Path(__file__).resolve().parents[3] / "config.example.toml")
    assert example.models.default == JarvisConfig().models.default
    assert example.models.prices == JarvisConfig().models.prices
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_config_brain.py -q`
Expected: FAIL (old Claude defaults, missing `brain`).

- [ ] **Step 3: Implement the config models and rewrite `[models]`, add `[models.prices.*]`, `[models.free_limits.*]`, `[brain]` and the new `[budget]` values in `config.example.toml`, with short comments (free tier counts, reset at midnight Pacific = 1:30 PM IST)**

- [ ] **Step 4: Run the whole suite**

Run: `cd core && uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** (`Config: Gemini models, prices, free limits and brain settings`)

---

### Task 3: Privacy rule in the policy engine

**Files:**
- Modify: `core/jarvis/safety/policy.py`, `core/jarvis/tools/registry.py`, `core/jarvis/tools/files_more.py` (read_file), `core/jarvis/tools/clipboard.py` (read_clipboard), `core/jarvis/tools/shell.py` (run_command)
- Modify: existing tests that run read_file, read_clipboard or read-only run_command through the policy or executor expecting no card: pass `RequestContext(..., ai_sharing="none")`
- Test: `core/tests/safety/test_privacy_rule.py`

**Interfaces:**
- Produces in `policy.py`: `AiSharing = Literal["free", "paid", "none"]`; `PRIVATE_DATA_KINDS = frozenset({"file_content", "clipboard", "command_output", "email", "screen"})`; `ToolMeta(name, risk_tier, reversible=False, private_data: str | None = None)`; `RequestContext(..., ai_sharing: AiSharing = "free")`.
- Produces in `registry.py`: `ToolSpec(..., private_data: str | None = None)` (last field), passed into `meta`; `ToolRegistry.register` raises `ValueError` for a `private_data` value outside `PRIVATE_DATA_KINDS`.
- Rule (applies only while tier < FORBIDDEN): `screen` with `ai_sharing != "none"` raises the tier to CONSEQUENTIAL with reason "shares your screen with the AI"; any other private kind with `ai_sharing == "free"` raises it to CONSEQUENTIAL with reason "sends this {kind with _ as space} to Google's free Gemini tier, where people may review it". `allow_always_option` follows the existing rule.

- [ ] **Step 1: Write the failing tests**

```python
READ = ToolMeta("read_file", RiskTier.READ_ONLY, private_data="file_content")
SCREEN = ToolMeta("take_screenshot", RiskTier.READ_ONLY, private_data="screen")

def test_free_key_asks_before_file_content_goes_to_ai(engine, allowed_file):
    gate = engine.evaluate(READ, {"path": str(allowed_file)}, RequestContext(ai_sharing="free"))
    assert gate.decision is Decision.ASK and gate.tier is RiskTier.CONSEQUENTIAL
    assert any("free Gemini tier" in r for r in gate.reasons) and gate.allow_always_option

@pytest.mark.parametrize("mode", ["paid", "none"])
def test_no_card_for_paid_or_local(engine, allowed_file, mode):
    assert engine.evaluate(READ, {"path": str(allowed_file)},
                           RequestContext(ai_sharing=mode)).decision is Decision.ALLOW

@pytest.mark.parametrize(("mode", "expected"), [("free", Decision.ASK), ("paid", Decision.ASK),
                                                ("none", Decision.ALLOW)])
def test_screen_asks_whenever_ai_sees_it(engine, mode, expected):
    assert engine.evaluate(SCREEN, {}, RequestContext(ai_sharing=mode)).decision is expected

def test_privacy_never_lowers_a_block(engine):
    gate = engine.evaluate(READ, {"path": str(Path.home() / ".ssh" / "id_rsa")}, RequestContext())
    assert gate.decision is Decision.BLOCK

def test_default_context_is_free():
    assert RequestContext().ai_sharing == "free"

def test_tools_are_tagged(tmp_path):
    reg = ToolRegistry()
    register_more_file_tools(reg); register_clipboard_tools(reg); register_shell_tool(reg)
    register_file_tools(reg)
    assert reg.get("read_file").meta.private_data == "file_content"
    assert reg.get("read_clipboard").meta.private_data == "clipboard"
    assert reg.get("run_command").meta.private_data == "command_output"
    assert reg.get("list_dir").meta.private_data is None

def test_register_rejects_unknown_private_kind():
    with pytest.raises(ValueError):
        ToolRegistry().register(ToolSpec("x", "d", NoInput, fake_func, RiskTier.READ_ONLY,
                                         private_data="dna"))
```

(`engine` and `allowed_file` fixtures: a `PolicyEngine(PathGuard([tmp_path]))` and a file inside `tmp_path`, following `tests/safety/test_path_guard_and_policy.py`.)

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/safety/test_privacy_rule.py -q`
Expected: FAIL (`ai_sharing` / `private_data` unknown).

- [ ] **Step 3: Implement the fields, the rule and the three tags**

- [ ] **Step 4: Run the whole suite and fix tests that now see a privacy card by giving them `ai_sharing="none"`**

Run: `cd core && uv run pytest -q && uv run mypy jarvis/safety jarvis/tools`
Expected: all pass; mypy clean.

- [ ] **Step 5: Commit** (`Safety: ask before private data goes to the free Gemini tier`)

---

### Task 4: Brain basics: types, language, replies, prompt

**Files:**
- Create: `core/jarvis/brain/types.py`, `core/jarvis/brain/language.py`, `core/jarvis/brain/replies.py`, `core/jarvis/brain/prompt.py`
- Test: `core/tests/unit/test_brain_basics.py`

**Interfaces:**
- `types.py`: frozen dataclasses `ToolCall(id: str, name: str, args: dict[str, Any])`, `Usage(input_tokens: int = 0, cached_tokens: int = 0, output_tokens: int = 0)` with `__add__`, `ModelReply(text: str, tool_calls: list[ToolCall], usage: Usage, message: Any, finish_reason: str)`, `ToolResultItem(call: ToolCall, output: str, is_error: bool = False)`; `LOCAL_ID_PREFIX = "local-"` (ids we generate when the provider gives none); exceptions `BrainError`, `AuthError`, `TransientError`, `BlockedError`, `ModelError`, `RateLimitedError(message: str, retry_after_s: float | None = None, daily: bool = False)`; `class ChatModel(Protocol)` with `async complete(*, model: str, system: str, history: list[Any], tools: list[dict[str, Any]], thinking: str | None, max_output_tokens: int) -> ModelReply`, `user_message(text: str) -> Any`, `assistant_message(text: str) -> Any`, `tool_results_message(results: list[ToolResultItem]) -> Any`, `async aclose() -> None`.
- `language.py`: `Lang = Literal["en", "ta", "tanglish"]`; `detect_language(text: str) -> Lang` (any character U+0B80 to U+0BFF means `ta`; otherwise any whole-word Tamil marker such as enna, sollu, pannu, pannunga, irukku, inniki, ippo, nimisham, nimishathula, evlo, eppadi, seri, illa, venum, vendam, mudiyum, nu, ku, la, da means `tanglish`; else `en`).
- `replies.py`: `REPLY_KEYS: tuple[str, ...]`; `reply(key: str, lang: Lang, **values: object) -> str`; `format_time(dt: datetime) -> str` ("1:25 PM"); `format_date(dt: datetime, lang: Lang) -> str` (Tamil weekday and month names for `ta`). Keys: `no_key, bad_key, daily_limit(reset), rate_busy, budget_declined, unreachable, blocked, model_error, too_many_steps, timeout, empty, time(time), date(date), system(battery, cpu, ram, disk), open_url(url), reminders_none, reminders_list(items), reminder_set(time, text), help, tool_failed(detail)`.
- `prompt.py`: `build_system_prompt(assistant_name: str) -> str` (no clock inside, so it is byte-identical between requests); `stamp_user_text(text: str, now: datetime) -> str` returning `"[Local time: {Weekday} {DD} {Month} {YYYY}, {hh:mm AM/PM}, UTC{+hh:mm}]\n{text}"`.

- [ ] **Step 1: Write the failing tests**

```python
IST = ZoneInfo("Asia/Kolkata")

@pytest.mark.parametrize(("text", "lang"), [
    ("What time is it?", "en"), ("time enna?", "tanglish"), ("மணி என்ன?", "ta"),
    ("open https://example.com பாரு", "ta"), ("10 nimishathula remind pannu", "tanglish"),
    ("Please send the report", "en"), ("", "en")])
def test_detect_language(text, lang):
    assert detect_language(text) == lang

SAMPLE = {"reset": "1:30 PM", "time": "1:25 PM", "date": "x", "battery": 80, "cpu": 10, "ram": 40,
          "disk": 120.5, "url": "https://youtube.com", "items": "a", "text": "call amma", "detail": "d"}

@pytest.mark.parametrize("lang", ["en", "ta", "tanglish"])
def test_every_reply_exists_in_every_language(lang):
    for key in REPLY_KEYS:
        out = reply(key, lang, **SAMPLE)
        assert out.strip() and "{" not in out

def test_dates_and_times():
    dt = datetime(2026, 12, 23, 13, 25, tzinfo=IST)
    assert format_time(dt) == "1:25 PM"
    assert "புதன்" in format_date(dt, "ta") and "டிசம்பர்" in format_date(dt, "ta")
    assert "Wednesday" in format_date(dt, "en") and "December" in format_date(dt, "en")

def test_system_prompt_is_stable_and_has_the_rules():
    p = build_system_prompt("Jarvis")
    assert p == build_system_prompt("Jarvis")
    for needle in ("Jarvis", "Tanglish", "Tamil", "untrusted_data", "Windows"):
        assert needle in p

def test_stamp_user_text():
    dt = datetime(2026, 12, 23, 13, 25, tzinfo=IST)
    assert stamp_user_text("hi", dt) == "[Local time: Wednesday 23 December 2026, 01:25 PM, UTC+05:30]\nhi"
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_basics.py -q`
Expected: FAIL (modules missing).

- [ ] **Step 3: Implement the four modules**

Prompt rules from spec 7.7. Reply copy: short, friendly; Tamil in Tamil script; Tanglish in Latin letters; keep URLs, times and file names unchanged. `no_key` says the AI part needs a Gemini key in settings and that quick commands (time, date, battery, reminders, open a website) work without one.

- [ ] **Step 4: Run the tests**

Run: `cd core && uv run pytest tests/unit/test_brain_basics.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** (`Brain: shared types, language detection, three-language replies, prompt`)

---

### Task 5: Usage meter

**Files:**
- Create: `core/jarvis/brain/usage.py`
- Test: `core/tests/unit/test_brain_usage.py`

**Interfaces:**
- Consumes: `AppSettings`, `KeyType` (Task 1); `JarvisConfig`, `ModelPrice` (Task 2); `Usage` (Task 4).
- Produces: `PACIFIC = ZoneInfo("America/Los_Angeles")`; `Period = Literal["day", "month"]`; `estimate_cost(usage: Usage, price: ModelPrice) -> float` = uncached input × input + cached × cached + output × output, all per 1M; `BudgetStatus(level: Literal["ok", "warn", "over"], period: Period | None, spent_usd: float, cap_usd: float)`; `UsageSummary(key_type, text: str, warn: bool, requests_today: int, request_limit: int | None, today_usd, month_usd, daily_cap_usd, monthly_cap_usd)`.
- Produces: `UsageMeter(conn, config, settings, *, clock: Callable[[], datetime] = utc_now, local_tz: tzinfo | None = None)` with `price_for(model) -> ModelPrice` (unknown model: the configured price with the highest output price, plus a log warning), `record(model, key_type, usage) -> float`, `requests_today(model) -> int` (Pacific day), `remaining_today(model) -> int | None`, `is_exhausted(model) -> bool`, `mark_exhausted(model) -> None` (until the next Pacific day, in memory), `seconds_until_slot(model) -> float`, `next_reset() -> datetime` (next Pacific midnight, in local time), `spend_today() -> float`, `spend_month() -> float` (local calendar), `budget_status() -> BudgetStatus`, `periods_over() -> list[Period]` (every period over its cap and not approved, month first), `approve_overage(period) -> None` and `overage_approved(period) -> bool` (stored in `app_settings` as `overage_ok_day` = local date, `overage_ok_month` = local `YYYY-MM`), `should_warn(period) -> bool` (True once per period, in memory), `summary(key_type, model) -> UsageSummary`.
- Budget rule: per period, `over` when spent >= cap and not approved for that period; `warn` when spent >= warn_ratio × cap and not over; month is checked before day; an approved period counts as ok.
- Summary text: free `"Gemini free: {remaining} of {rpd} requests left today, resets {time}"` (warn when remaining <= 10% of rpd); paid `"This month: ${month:.2f} of ${cap:.2f} (estimated). Today: ${today:.2f} of ${daily:.2f}."` (warn when budget level is not ok).

- [ ] **Step 1: Write the failing tests** (a `meter(clock)` fixture: in-memory DB, default config, `local_tz=IST`, a mutable clock)

```python
def test_estimate_cost():
    assert estimate_cost(Usage(1_000_000, 200_000, 100_000), ModelPrice(input=0.30, output=2.50, cached=0.03)) \
        == pytest.approx(0.496)

def test_daily_count_follows_pacific_midnight(meter, clock):
    clock.set("2026-12-23T07:59:00+00:00"); meter.record(FL, "free", Usage(10, 0, 5))
    assert meter.requests_today(FL) == 1
    clock.set("2026-12-23T08:01:00+00:00"); meter.record(FL, "free", Usage(10, 0, 5))
    assert meter.requests_today(FL) == 1

def test_next_reset_in_local_time(meter, clock):
    clock.set("2026-12-23T05:00:00+00:00")
    assert meter.next_reset() == datetime(2026, 12, 23, 13, 30, tzinfo=IST)

def test_daily_limit_exhausts(meter):
    for _ in range(20): meter.record(HE, "free", Usage(1, 0, 1))
    assert meter.is_exhausted(HE) and meter.remaining_today(HE) == 0

def test_mark_exhausted_lasts_until_next_pacific_day(meter, clock):
    clock.set("2026-12-23T07:00:00+00:00"); meter.mark_exhausted(FL)
    assert meter.is_exhausted(FL)
    clock.set("2026-12-23T08:30:00+00:00")
    assert not meter.is_exhausted(FL)

def test_model_without_free_limit(meter):
    assert meter.remaining_today("mystery") is None and not meter.is_exhausted("mystery")
    assert meter.price_for("mystery") == JarvisConfig().models.prices["gemini-helium"]

def test_per_minute_slot(meter, clock):
    for s in range(5):
        clock.set(f"2026-12-23T05:00:0{s}+00:00"); meter.record(HE, "free", Usage(1, 0, 1))
    clock.set("2026-12-23T05:00:10+00:00")
    assert meter.seconds_until_slot(HE) == pytest.approx(50.0)
    clock.set("2026-12-23T05:01:01+00:00")
    assert meter.seconds_until_slot(HE) == 0.0

def test_budget_warn_over_and_approval(meter):
    meter.record(HE, "paid", Usage(0, 0, 113_334))            # about $0.85 of the $1.00 daily cap
    st = meter.budget_status()
    assert (st.level, st.period) == ("warn", "day") and st.spent_usd == pytest.approx(0.85, abs=0.01)
    meter.record(HE, "paid", Usage(0, 0, 30_000))
    assert meter.budget_status().level == "over" and meter.periods_over() == ["day"]
    meter.approve_overage("day")
    assert meter.budget_status().level == "ok" and meter.periods_over() == []

def test_big_spend_is_over_for_month_and_day(meter):
    meter.record(HE, "paid", Usage(0, 0, 1_500_000))          # $11.25
    assert meter.periods_over() == ["month", "day"]

def test_month_approval_does_not_carry_over(meter, clock):
    clock.set("2026-12-31T10:00:00+00:00"); meter.approve_overage("month")
    assert meter.overage_approved("month")
    clock.set("2027-01-01T10:00:00+00:00")
    assert not meter.overage_approved("month")

def test_warn_once_per_period(meter, clock):
    assert meter.should_warn("day") and not meter.should_warn("day")
    clock.set("2026-12-25T10:00:00+00:00")
    assert meter.should_warn("day")

def test_summaries(meter):
    assert "of 500" in meter.summary("free", FL).text and "resets" in meter.summary("free", FL).text
    assert "of $10.00" in meter.summary("paid", FL).text
```

(`FL = "gemini-3.5-flash-lite"`, `HE = "gemini-helium"`.)

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_usage.py -q`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `usage.py`** (rows store `ts` as UTC ISO, plus precomputed `day_pt`, `day_local`, `month_local`; per-minute window compares `ts` strings)

- [ ] **Step 4: Run the tests**

Run: `cd core && uv run pytest tests/unit/test_brain_usage.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** (`Brain: usage meter for free limits and paid spend`)

---

### Task 6: Model router

**Files:**
- Create: `core/jarvis/brain/router.py`
- Test: `core/tests/unit/test_brain_router.py`

**Interfaces:**
- Consumes: `ModelsConfig` (Task 2), `UsageMeter` (Task 5), `KeyType` (Task 1).
- Produces: `Tier = Literal["fast", "default", "deep"]`; `Route(model: str, tier: Tier, thinking: str, notice: str | None = None)`; `DEEP_MIN_REMAINING = 3`; `wants_deep(text: str) -> bool` (lowercase substring match on: think carefully, think hard, think deeply, step by step, in detail, deep think, nalla yosi, yosichu, detail ah, vilakkama, நன்றாக யோசி, யோசித்து, விரிவாக, படிப்படியாக); `choose_route(text: str, models: ModelsConfig, meter: UsageMeter, key_type: KeyType) -> Route | None`.
- Rules: deep when `wants_deep`; on a free key, deep drops to default (notice names Helium and says today's free requests are used up) when `remaining_today(deep)` is below `DEEP_MIN_REMAINING` or the model is exhausted; default walks `[models.default, *models.fallbacks]` and takes the first that is not exhausted (notice when it is a fallback); `None` when nothing is left. Paid keys ignore free limits. Thinking comes from the tier's config field.

- [ ] **Step 1: Write the failing tests**

```python
def test_simple_request_uses_default(meter):
    assert choose_route("what's on my desktop", CFG.models, meter, "free") == \
        Route("gemini-3.5-flash-lite", "default", "low", None)

@pytest.mark.parametrize("text", ["think carefully about my folder plan", "nalla yosichu sollu",
                                  "விரிவாக சொல்"])
def test_deep_words_pick_helium(meter, text):
    route = choose_route(text, CFG.models, meter, "free")
    assert (route.model, route.thinking) == ("gemini-helium", "medium")

def test_deep_falls_back_when_free_quota_low(meter):
    for _ in range(18): meter.record("gemini-helium", "free", Usage(1, 0, 1))
    route = choose_route("think carefully", CFG.models, meter, "free")
    assert route.model == "gemini-3.5-flash-lite" and "Helium" in (route.notice or "")

def test_paid_key_ignores_free_limits(meter):
    for _ in range(20): meter.record("gemini-helium", "paid", Usage(1, 0, 1))
    assert choose_route("think carefully", CFG.models, meter, "paid").model == "gemini-helium"

def test_default_exhausted_uses_fallback(meter):
    meter.mark_exhausted("gemini-3.5-flash-lite")
    route = choose_route("hi", CFG.models, meter, "free")
    assert route.model == "gemini-3.1-flash-lite" and route.notice

def test_everything_exhausted_returns_none(meter):
    meter.mark_exhausted("gemini-3.5-flash-lite"); meter.mark_exhausted("gemini-3.1-flash-lite")
    assert choose_route("hi", CFG.models, meter, "free") is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_router.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement `router.py`**

- [ ] **Step 4: Run the tests**

Run: `cd core && uv run pytest tests/unit/test_brain_router.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** (`Brain: model router with deep mode and free-tier fallbacks`)

---

### Task 7: Gemini adapter, schema cleaning, dependency, key name, redaction

**Files:**
- Modify: `core/pyproject.toml` (add `google-genai>=3.12,<4`, `tzdata>=2024.1`; drop the `brain` extra), `core/uv.lock`
- Modify: `core/jarvis/secrets.py` (add `GEMINI_API_KEY = "gemini_api_key"`; the Anthropic name goes in Task 11), `core/jarvis/safety/redact.py` (pattern `AIza[0-9A-Za-z_\-]{35}`)
- Create: `core/jarvis/brain/schema.py`, `core/jarvis/brain/gemini.py`
- Test: `core/tests/unit/test_brain_schema.py`, `core/tests/unit/test_brain_gemini.py`, a redaction case in the existing redaction test file

**Interfaces:**
- `schema.py`: `ALLOWED_KEYS = {"type", "description", "properties", "required", "enum", "items", "format", "minimum", "maximum", "minItems", "maxItems", "minLength", "maxLength", "pattern"}`; `clean_schema(schema: dict[str, Any]) -> dict[str, Any]`: inline `$ref` from `$defs`, collapse `anyOf` of one type plus `null` to that type (keeping the description), turn `const` into a one-item `enum`, drop `title`, `default` and every key outside `ALLOWED_KEYS`, keep `format` only for date-time, date and time, and keep `required` limited to properties that exist.
- `gemini.py`: `GeminiChatModel(api_key: str, *, store: bool | None, timeout_s: float = 60.0, client: Any = None, retry_delay_s: float = 1.5)` implementing `ChatModel`; `make_gemini_model(api_key: str, key_type: KeyType, timeout_s: float) -> GeminiChatModel` (`store=False` for paid, `None` for free, meaning the field is not sent); `function_declarations(tools: list[dict[str, Any]]) -> list[types.FunctionDeclaration]` (`parameters_json_schema=None` when a tool has no properties); `parse_response(response: types.GenerateContentResponse) -> ModelReply`; `map_error(exc: BaseException) -> BrainError`.
- Request config: `system_instruction`, `tools=[types.Tool(function_declarations=...)]`, `automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)`, `max_output_tokens`, `thinking_config=types.ThinkingConfig(thinking_level=...)`, `store`. Client: `genai.Client(api_key=..., http_options=types.HttpOptions(timeout=ms, retry_options=types.HttpRetryOptions(attempts=1)))`.
- Parsing: text joins non-thought text parts; each `function_call` part becomes a `ToolCall` (id `local-{i}` when missing, args `{}` when `None`); `message` is `candidates[0].content` unchanged; usage = prompt, cached, candidates + thoughts tokens; finish reason `tool_calls`, `stop`, `max_tokens` or `malformed_function_call`; no candidates, or a SAFETY / PROHIBITED_CONTENT / BLOCKLIST / SPII / RECITATION finish with no parts, raises `BlockedError` (no candidates and no block reason raises `ModelError`).
- Results: `types.Content(role="tool", parts=[Part.from_function_response(name, response={"output": ...} or {"error": ...}, id=call id or None for local ids)])`.
- Errors: `APIError` 401/403, or 400 whose message mentions an API key, map to `AuthError`; 429 maps to `RateLimitedError` with `retry_after_s` from a `google.rpc.RetryInfo` `retryDelay` like `"37s"` and `daily=True` when any QuotaFailure `quotaId` contains `PerDay`; 5xx, `TimeoutError`, `ConnectionError`, and httpx/httpcore/httpx2 transport errors map to `TransientError`; anything else maps to `ModelError`.
- Retries inside `complete`: one retry after `retry_delay_s` on `TransientError`, one retry on `malformed_function_call`. A 429 is raised straight to the caller.

- [ ] **Step 1: Add the dependencies and lock**

Run: `cd core && uv add "google-genai>=3.12,<4" "tzdata>=2024.1" && uv lock && uv run python -c "import google.genai, tzdata; from zoneinfo import ZoneInfo; ZoneInfo('America/Los_Angeles')"`
Expected: exits 0. Remove the `brain` extra from `[project.optional-dependencies]` and run `uv lock` again.

- [ ] **Step 2: Write the failing tests**

```python
# test_brain_schema.py
class Inner(BaseModel):
    x: int = Field(ge=0, le=9)
class Sample(BaseModel):
    path: str = Field(description="Where")
    cwd: str | None = Field(default=None, description="Folder")
    mode: Literal["a", "b"] = "a"
    one: Literal["x"] = "x"
    inner: Inner
    where: Path

def schema_nodes(node):  # yields every schema node, skipping the name->schema maps under "properties"
    yield node
    for child in node.get("properties", {}).values():
        yield from schema_nodes(child)
    if isinstance(node.get("items"), dict):
        yield from schema_nodes(node["items"])

def test_clean_schema():
    s = clean_schema(Sample.model_json_schema())
    assert s["properties"]["cwd"] == {"type": "string", "description": "Folder"}
    assert "cwd" not in s.get("required", [])
    assert s["properties"]["mode"]["enum"] == ["a", "b"]
    assert s["properties"]["one"]["enum"] == ["x"]
    assert s["properties"]["inner"]["properties"]["x"] == {"type": "integer", "minimum": 0, "maximum": 9}
    assert "format" not in s["properties"]["where"]
    assert all(set(node) <= ALLOWED_KEYS for node in schema_nodes(s))
    assert "$ref" not in json.dumps(s) and "title" not in json.dumps(s)

def test_every_registered_tool_cleans_to_the_safe_subset(tmp_path):
    reg = full_registry(tmp_path)   # register every tool module, reminders on an in-memory DB
    for definition in reg.definitions():
        cleaned = clean_schema(definition["input_schema"])
        for node in schema_nodes(cleaned):
            assert set(node) <= ALLOWED_KEYS, (definition["name"], set(node) - ALLOWED_KEYS)
```

```python
# test_brain_gemini.py
def resp(parts, finish="STOP", usage=(100, 20, 10, 5)):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=usage[0], cached_content_token_count=usage[1],
            candidates_token_count=usage[2], thoughts_token_count=usage[3]))

def test_parse_text_reply():
    r = parse_response(resp([types.Part(text="Hello")]))
    assert (r.text, r.tool_calls, r.usage, r.finish_reason) == ("Hello", [], Usage(100, 20, 15), "stop")

def test_parse_function_calls_keeps_signature():
    r = parse_response(resp([
        types.Part(function_call=types.FunctionCall(id="c1", name="list_dir", args={"path": "x"}),
                   thought_signature=b"sig"),
        types.Part(function_call=types.FunctionCall(name="get_datetime", args=None))]))
    assert r.tool_calls == [ToolCall("c1", "list_dir", {"path": "x"}), ToolCall("local-1", "get_datetime", {})]
    assert r.message.parts[0].thought_signature == b"sig" and r.finish_reason == "tool_calls"

def test_thoughts_are_not_reply_text():
    assert parse_response(resp([types.Part(text="hmm", thought=True), types.Part(text="Answer")])).text == "Answer"

def test_safety_block_and_empty_candidates():
    with pytest.raises(BlockedError):
        parse_response(types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="SAFETY")]))
    with pytest.raises(ModelError):
        parse_response(types.GenerateContentResponse(candidates=[]))

def test_tool_results_message():
    m = GeminiChatModel("k", store=None, client=object())
    c = m.tool_results_message([ToolResultItem(ToolCall("c1", "list_dir", {}), "[ok] 3 files"),
                                ToolResultItem(ToolCall("local-1", "x", {}), "[error] boom", True)])
    assert c.role == "tool"
    assert (c.parts[0].function_response.response, c.parts[0].function_response.id) == ({"output": "[ok] 3 files"}, "c1")
    assert (c.parts[1].function_response.response, c.parts[1].function_response.id) == ({"error": "[error] boom"}, None)

PER_DAY = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}]}}

@pytest.mark.parametrize(("exc", "kind"), [
    (errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                        "status": "INVALID_ARGUMENT"}}), AuthError),
    (errors.ClientError(403, {"error": {"code": 403, "message": "denied", "status": "PERMISSION_DENIED"}}), AuthError),
    (errors.ServerError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}}), TransientError),
    (TimeoutError(), TransientError),
    (errors.ClientError(400, {"error": {"code": 400, "message": "bad schema", "status": "INVALID_ARGUMENT"}}), ModelError)])
def test_map_error(exc, kind):
    assert isinstance(map_error(exc), kind)

def test_map_429_reads_retry_and_daily():
    err = map_error(errors.ClientError(429, PER_DAY))
    assert isinstance(err, RateLimitedError) and err.daily and err.retry_after_s == 37.0

async def test_complete_sends_config_and_store_flag():
    client = FakeClient([resp([types.Part(text="ok")])])
    m = GeminiChatModel("k", store=False, client=client)
    await m.complete(model="m", system="S", history=[m.user_message("hi")],
                     tools=[{"name": "list_dir", "description": "d", "input_schema": {"type": "object",
                             "properties": {"path": {"type": "string"}}, "required": ["path"]}}],
                     thinking="low", max_output_tokens=100)
    cfg = client.calls[0]["config"]
    assert cfg.system_instruction == "S" and cfg.automatic_function_calling.disable is True
    assert cfg.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert cfg.max_output_tokens == 100 and cfg.store is False

async def test_complete_retries_transient_and_malformed_once():
    client = FakeClient([errors.ServerError(503, {"error": {"code": 503, "message": "x", "status": "UNAVAILABLE"}}),
                         resp([], finish="MALFORMED_FUNCTION_CALL"), resp([types.Part(text="ok")])])
    m = GeminiChatModel("k", store=None, client=client, retry_delay_s=0)
    assert (await m.complete(model="m", system="S", history=[], tools=[], thinking=None,
                             max_output_tokens=10)).text == "ok"
    assert len(client.calls) == 3

def test_make_gemini_model_store_flag():
    assert make_gemini_model("k", "paid", 60)._store is False
    assert make_gemini_model("k", "free", 60)._store is None
```

(`FakeClient` exposes `aio.models.generate_content(model, contents, config)`, records each call's kwargs in `calls`, and returns or raises the scripted items in order.)

Redaction: `assert "AIza" not in redact_text("key AIzaSyA1234567890abcdefghijklmnopqrstuv end")`.

- [ ] **Step 3: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_schema.py tests/unit/test_brain_gemini.py -q`
Expected: FAIL (modules missing).

- [ ] **Step 4: Implement `schema.py`, `gemini.py`, the secret name and the redaction pattern**

- [ ] **Step 5: Run the whole suite and lint**

Run: `cd core && uv run pytest -q && uv run ruff check .`
Expected: all pass, ruff clean.

- [ ] **Step 6: Commit** (`Brain: Gemini adapter with manual function calling, schema cleaning, store=false on paid keys`)

---

### Task 8: Tool catalog and quick commands

**Files:**
- Create: `core/jarvis/tools/catalog.py`, `core/jarvis/brain/quick.py`
- Test: `core/tests/unit/test_brain_quick.py`

**Interfaces:**
- Consumes: `ToolExecutor`, `RequestContext` (existing), `Lang`/`detect_language`, `reply`, `format_time`, `format_date` (Task 4).
- Produces: `build_registry(config: JarvisConfig, conn: sqlite3.Connection) -> ToolRegistry` (every existing `register_*` function; shell uses `config.safety.shell_timeout_s` and `shell_output_limit`); `Intent = Literal["time", "date", "system", "open_url", "list_reminders", "create_reminder", "help"]`; `QuickMatch(intent: Intent, lang: Lang, args: dict[str, Any])`; `match_quick(text: str, now: datetime) -> QuickMatch | None`; `async run_quick(match: QuickMatch, executor: ToolExecutor, user_text: str, now: datetime) -> str`.
- Matching is anchored to the whole message (after trimming spaces and a trailing `?`, `.` or `!`), so "what time does the bank open tomorrow?" does not match. Tools: time and date use `get_datetime`, system uses `system_info`, open_url uses `open_url` (a bare domain gets `https://`), reminders use `list_reminders` / `create_reminder` (due = now + N minutes or hours, ISO with offset). `run_quick` always passes `RequestContext(user_text=user_text, ai_sharing="none")`. A non-ok result replies with `reply("tool_failed", lang, detail=result.summary)`.

- [ ] **Step 1: Write the failing tests**

```python
NOW = datetime(2026, 12, 23, 13, 25, tzinfo=ZoneInfo("Asia/Kolkata"))

@pytest.mark.parametrize(("text", "intent", "lang"), [
    ("what time is it", "time", "en"), ("What's the time?", "time", "en"), ("time enna", "time", "tanglish"),
    ("mani enna", "time", "tanglish"), ("மணி என்ன", "time", "ta"), ("நேரம் என்ன?", "time", "ta"),
    ("what's the date today", "date", "en"), ("inniki date enna", "date", "tanglish"),
    ("இன்று தேதி என்ன", "date", "ta"), ("system status", "system", "en"),
    ("battery evlo irukku", "system", "tanglish"), ("பேட்டரி எவ்வளவு", "system", "ta"),
    ("show my reminders", "list_reminders", "en"), ("reminders enna", "list_reminders", "tanglish"),
    ("நினைவூட்டல்கள் காட்டு", "list_reminders", "ta"), ("what can you do", "help", "en"),
    ("enna panna mudiyum", "help", "tanglish"), ("நீ என்ன செய்ய முடியும்", "help", "ta")])
def test_match_intents(text, intent, lang):
    m = match_quick(text, NOW)
    assert m is not None and (m.intent, m.lang) == (intent, lang)

@pytest.mark.parametrize(("text", "url"), [("open youtube.com", "https://youtube.com"),
                                           ("open https://example.com/a?b=1", "https://example.com/a?b=1"),
                                           ("youtube.com open pannu", "https://youtube.com")])
def test_open_url(text, url):
    assert match_quick(text, NOW).args == {"url": url}

@pytest.mark.parametrize(("text", "lang", "reminder", "due"), [
    ("remind me in 10 minutes to call amma", "en", "call amma", "2026-12-23T13:35:00+05:30"),
    ("remind me in 2 hours to check the oven", "en", "check the oven", "2026-12-23T15:25:00+05:30"),
    ("10 nimishathula amma ku call pannanum nu remind pannu", "tanglish", "amma ku call pannanum",
     "2026-12-23T13:35:00+05:30"),
    ("10 நிமிடத்தில் அம்மாவை அழைக்க நினைவூட்டு", "ta", "அம்மாவை அழைக்க", "2026-12-23T13:35:00+05:30")])
def test_reminders(text, lang, reminder, due):
    m = match_quick(text, NOW)
    assert (m.intent, m.lang, m.args) == ("create_reminder", lang, {"text": reminder, "due_at": due})

@pytest.mark.parametrize("text", ["open the report I wrote yesterday and summarize it",
                                  "what time does the bank open tomorrow?", "remind me later",
                                  "delete my files", ""])
def test_no_match(text):
    assert match_quick(text, NOW) is None

def test_registry_has_every_tool(tmp_path):
    names = {t.name for t in build_registry(JarvisConfig(), open_database(":memory:")).available()}
    assert {"list_dir", "read_file", "delete", "read_clipboard", "open_url", "get_datetime", "system_info",
            "create_reminder", "list_reminders", "run_command", "fetch_page"} <= names

async def test_run_quick_uses_local_context_and_language():
    spy = SpyExecutor(ExecutionResult("ok", "x", "id", {"iso": NOW.isoformat()}))
    text = await run_quick(match_quick("time enna", NOW), spy, "time enna", NOW)
    assert spy.calls == [("get_datetime", {}, "none")] and "1:25 PM" in text

async def test_run_quick_creates_reminder_row(executor_with_db, conn):
    text = await run_quick(match_quick("remind me in 10 minutes to call amma", NOW), executor_with_db,
                           "remind me in 10 minutes to call amma", NOW)
    assert tuple(conn.execute("SELECT text, status FROM reminders").fetchone()) == ("call amma", "pending")
    assert "1:35 PM" in text
```

(`SpyExecutor.execute(name, args, ctx, reason="")` records `(name, args, ctx.ai_sharing)` and returns its scripted result. `executor_with_db` is a real `ToolExecutor` over `build_registry` with an approver that approves. Because `create_reminder` rejects past times, `NOW` for that test must be in the future: inject `NOW = datetime.now(IST).replace(second=0, microsecond=0)` there and compare with `format_time(NOW + 10 minutes)`.)

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_quick.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement `catalog.py` and `quick.py`**

- [ ] **Step 4: Run the tests and mypy**

Run: `cd core && uv run pytest tests/unit/test_brain_quick.py -q && uv run mypy jarvis/safety jarvis/tools`
Expected: PASS; mypy clean.

- [ ] **Step 5: Commit** (`Brain: quick commands in English, Tamil and Tanglish; tool catalog`)

---

### Task 9: Agent loop

**Files:**
- Create: `core/jarvis/brain/agent.py`, `core/tests/fakes.py`
- Test: `core/tests/unit/test_brain_agent.py`

**Interfaces:**
- Consumes: Tasks 4 to 8 (types, replies, prompt, meter, router, `build_registry`), `ToolExecutor`, `Approver`/`ApprovalRequest`, `GateResult`, `AssistantState`, server events `ToolStarted`, `ToolFinished`, `Notification`.
- Produces: `TurnResult(text: str, stop_reason: str, model: str | None, usage: Usage, cost_usd: float)`; `Agent(*, model: ChatModel, executor: ToolExecutor, registry: ToolRegistry, meter: UsageMeter, config: JarvisConfig, key_type: KeyType, send: Send, set_state: Callable[[AssistantState], Awaitable[None]], confirm: Approver, clock: Callable[[], datetime] = local_now, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep)`; `async run_turn(text: str) -> TurnResult`; property `history_length -> int`.
- Stop reasons: `end_turn`, `max_tool_calls`, `timeout`, `rate_limited`, `daily_limit`, `auth`, `unreachable`, `blocked`, `model_error`, `budget`, `unavailable`.
- Loop (spec 7.6): route once per turn (`None` returns `reply("daily_limit", lang, reset=format_time(meter.next_reset()))`, stop `unavailable`); send the route notice as a `Notification`; `RequestContext(user_text=text, ai_sharing=key_type)`; first message is `model.user_message(stamp_user_text(redact_text(text), clock()))`. Before each model call: set THINKING; on a paid key check `budget_status()` (warn: one `Notification` per period via `should_warn`; over: `confirm` an `ApprovalRequest(tool="continue_past_budget", args={"period", "spent_usd", "cap_usd"}, gate=GateResult(Decision.ASK, RiskTier.CONSEQUENTIAL, [reason]), reason=reason)` within `config.safety.approval_timeout_s`; approve calls `approve_overage(p)` for every `p` in `periods_over()`, so one card covers both caps; otherwise stop `budget` with `reply("budget_declined")`); on a free key `await sleep(seconds_until_slot(model))` when positive. A per-minute 429 sleeps `min(retry_after_s or 10, 60)` and retries once (a second one stops `rate_limited`); a daily 429 calls `mark_exhausted` and stops `daily_limit`. Each reply is recorded with `meter.record`. Tool calls: set ACTING; count them against `max_tool_calls_per_request` before running (over the limit stops `max_tool_calls`); for each call in order send `ToolStarted(tool_call_id=call.id, tool, args=redact(args), risk_tier=spec tier or 0)`, run `executor.execute(call.name, call.args, ctx)`, send `ToolFinished(status, summary=redact_text(summary)[:500], undoable=spec.reversible and ok)`; then append one `tool_results_message` with all results (output = `redact_text(result.as_tool_result_text())`, `is_error = status != "ok"`). Past `max_request_seconds` stops `timeout`. Empty final text becomes `reply("empty", lang)`.
- History: a finished turn is committed whole (its native messages). Any other stop commits `[user_message(stamped text), assistant_message(reply text)]` instead, so no unanswered function call is ever kept. Cancel commits nothing. Keep the last `config.brain.history_turns` turns.
- `tests/fakes.py`: `FakeChatModel(replies: list[ModelReply | BrainError])` with `calls: list[dict[str, Any]]` and an optional `block: asyncio.Event | None` that `complete()` awaits before taking the next reply, plain-dict messages (`{"role": "user", "text": ...}`, `{"role": "model", "text": ...}`, `{"role": "tool", "results": [(id, output, is_error), ...]}`); helpers `text_reply(text, usage=Usage(100, 0, 10))` and `tool_reply(*calls)`.

- [ ] **Step 1: Write the failing tests** (fixture `harness(key_type, replies, approve=True, max_tool_calls=20, history_turns=6)` returns an object with `agent`, `model`, `meter`, `events`, `states`, `approvals` and `sleeps`; it builds DB, config with `allowed_roots=[tmp_path]`, `build_registry`, a real executor whose approver records requests and approves or denies, the meter, `send` collecting events, `set_state` collecting states, and an `Agent`)

```python
async def test_plain_answer(harness):
    h = harness("free", [text_reply("Hi!")])
    r = await h.agent.run_turn("hello")
    assert (r.text, r.stop_reason, h.agent.history_length) == ("Hi!", "end_turn", 1)
    assert h.meter.requests_today("gemini-3.5-flash-lite") == 1
    assert h.model.calls[0]["system"] and h.model.calls[0]["tools"]

async def test_tool_call_then_answer(harness, tmp_path):
    (tmp_path / "a.txt").write_text("x")
    h = harness("free", [tool_reply(ToolCall("c1", "list_dir", {"path": str(tmp_path)})), text_reply("1 file.")])
    r = await h.agent.run_turn("what's in my folder")
    assert r.text == "1 file."
    assert [(e.type, e.payload.tool_call_id) for e in h.events if e.type.startswith("tool_")] == \
        [("tool_started", "c1"), ("tool_finished", "c1")]
    last = h.model.calls[1]["history"][-1]
    assert last["role"] == "tool" and last["results"][0][1].startswith("[ok]")

async def test_results_sent_together_in_call_order(harness):
    h = harness("free", [tool_reply(ToolCall("a", "get_datetime", {}), ToolCall("b", "system_info", {})),
                         text_reply("done")])
    await h.agent.run_turn("time and battery")
    assert [x[0] for x in h.model.calls[1]["history"][-1]["results"]] == ["a", "b"]

async def test_free_key_privacy_card_then_deny(harness, tmp_path):
    f = tmp_path / "secret.txt"; f.write_text("office plan")
    h = harness("free", [tool_reply(ToolCall("c1", "read_file", {"path": str(f)})), text_reply("Okay.")],
                approve=False)
    await h.agent.run_turn("read secret.txt")
    assert h.approvals and "free Gemini tier" in " ".join(h.approvals[0].gate.reasons)
    assert h.model.calls[1]["history"][-1]["results"][0][1].startswith("[denied]")

async def test_paid_key_reads_without_card(harness, tmp_path):
    f = tmp_path / "notes.txt"; f.write_text("hello")
    h = harness("paid", [tool_reply(ToolCall("c1", "read_file", {"path": str(f)})), text_reply("Done.")])
    await h.agent.run_turn("read notes.txt")
    assert h.approvals == []

async def test_unknown_tool_and_bad_args_go_back_to_model(harness):
    h = harness("free", [tool_reply(ToolCall("c1", "no_such_tool", {}), ToolCall("c2", "list_dir", {"wrong": 1})),
                         text_reply("Sorry.")])
    r = await h.agent.run_turn("do it")
    assert r.stop_reason == "end_turn"
    assert [x[2] for x in h.model.calls[1]["history"][-1]["results"]] == [True, True]

async def test_empty_model_reply_gets_fallback_text(harness):
    r = await harness("free", [text_reply("")]).agent.run_turn("hello")
    assert r.text == reply("empty", "en")

async def test_user_secret_is_redacted_before_model(harness):
    h = harness("free", [text_reply("ok")])
    await h.agent.run_turn("my key is sk-abcdefghijklmnopqrstuvwxyz123456 save it")
    sent = h.model.calls[0]["history"][-1]["text"]
    assert "[REDACTED]" in sent and "sk-abcdef" not in sent

async def test_cancel_mid_request_commits_nothing(harness):
    h = harness("free", [text_reply("later")])
    h.model.block = asyncio.Event()            # complete() waits on it before answering
    task = asyncio.create_task(h.agent.run_turn("slow question"))
    await asyncio.sleep(0); task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert h.agent.history_length == 0
    h.model.block = None
    assert (await h.agent.run_turn("again")).text == "later"

async def test_max_tool_calls_stops_and_keeps_history_clean(harness):
    h = harness("free", [tool_reply(ToolCall(f"c{i}", "get_datetime", {})) for i in range(3)] + [text_reply("x")],
                max_tool_calls=2)
    r = await h.agent.run_turn("loop")
    assert r.stop_reason == "max_tool_calls" and h.agent.history_length == 1
    await h.agent.run_turn("next")
    assert all(m["role"] in ("user", "model") for m in h.model.calls[-1]["history"][:2])

async def test_daily_limit_marks_model(harness):
    h = harness("free", [RateLimitedError("quota", daily=True)])
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "daily_limit" and h.meter.is_exhausted("gemini-3.5-flash-lite")

async def test_per_minute_429_waits_and_retries_once(harness):
    h = harness("free", [RateLimitedError("slow", retry_after_s=7), text_reply("done")])
    assert (await h.agent.run_turn("hi")).text == "done" and h.sleeps == [7.0]

async def test_auth_and_network_errors_reply_in_users_language(harness):
    assert (await harness("free", [AuthError("bad")]).agent.run_turn("hi")).text == reply("bad_key", "en")
    r = await harness("free", [TransientError("x")]).agent.run_turn("மணி என்ன ஆச்சு?")
    assert (r.stop_reason, r.text) == ("unreachable", reply("unreachable", "ta"))

async def test_budget_over_asks_and_stops_on_deny(harness):
    h = harness("paid", [text_reply("never")], approve=False)
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 1_500_000))   # $11.25 > $10
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "budget" and h.model.calls == []

async def test_budget_over_approved_continues_and_is_remembered(harness):
    h = harness("paid", [text_reply("one"), text_reply("two")])
    h.meter.record("gemini-helium", "paid", Usage(0, 0, 1_500_000))
    await h.agent.run_turn("hi"); await h.agent.run_turn("again")
    assert len(h.approvals) == 1 and h.meter.overage_approved("month")

async def test_unavailable_when_everything_exhausted(harness):
    h = harness("free", [text_reply("never")])
    h.meter.mark_exhausted("gemini-3.5-flash-lite"); h.meter.mark_exhausted("gemini-3.1-flash-lite")
    r = await h.agent.run_turn("hi")
    assert r.stop_reason == "unavailable" and h.model.calls == []

async def test_history_is_trimmed(harness):
    h = harness("free", [text_reply(str(i)) for i in range(4)], history_turns=2)
    for t in ("a", "b", "c"):
        await h.agent.run_turn(t)
    assert h.agent.history_length == 2
    await h.agent.run_turn("d")
    assert h.model.calls[-1]["history"][0]["text"].endswith("\nb")

async def test_deep_fallback_sends_notification(harness):
    h = harness("free", [text_reply("ok")])
    for _ in range(18): h.meter.record("gemini-helium", "free", Usage(1, 0, 1))
    await h.agent.run_turn("think carefully about this")
    assert any(e.type == "notification" and "Helium" in e.payload.body for e in h.events)
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_brain_agent.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement `agent.py` and `tests/fakes.py`**

- [ ] **Step 4: Run the tests**

Run: `cd core && uv run pytest tests/unit/test_brain_agent.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** (`Brain: agent loop through the safety-gated executor`)

---

### Task 10: Reminder alerts

**Files:**
- Create: `core/jarvis/scheduler/reminders.py`
- Test: `core/tests/unit/test_reminder_scheduler.py`

**Interfaces:**
- Produces: `Notify = Callable[[str, str], Awaitable[int]]` (title, body; returns how many windows got it); `ReminderScheduler(conn, notify: Notify, *, clock: Callable[[], datetime] = utc_now, interval_s: float = 15.0)` with `async fire_due() -> int` and `async run() -> None` (loop forever: `fire_due`, then sleep; log and keep going on errors).
- A pending reminder whose `due_at` (ISO with offset) is at or before now is sent as `notify("Reminder", text)`; if at least one window got it, its status becomes `fired`; otherwise it stays pending.

- [ ] **Step 1: Write the failing tests**

```python
async def test_due_reminder_fires_once(conn, notes):
    add(conn, "call amma", minutes=-1)
    s = ReminderScheduler(conn, notes.notify)
    assert await s.fire_due() == 1 and notes.got == [("Reminder", "call amma")]
    assert status(conn) == "fired" and await s.fire_due() == 0

async def test_future_reminder_waits(conn, notes):
    add(conn, "later", minutes=5)
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 0 and status(conn) == "pending"

async def test_no_window_keeps_it_pending(conn):
    add(conn, "x", minutes=-1)
    async def nobody(title, body): return 0
    assert await ReminderScheduler(conn, nobody).fire_due() == 0 and status(conn) == "pending"

async def test_cancelled_reminders_are_ignored(conn, notes):
    add(conn, "x", minutes=-1, status="cancelled")
    assert await ReminderScheduler(conn, notes.notify).fire_due() == 0
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_reminder_scheduler.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement the scheduler**

- [ ] **Step 4: Run the tests**

Run: `cd core && uv run pytest tests/unit/test_reminder_scheduler.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** (`Reminders: in-app alerts when a reminder is due`)

---

### Task 11: Protocol, session and server wiring

**Files:**
- Modify: `core/jarvis/server/events.py`, `core/jarvis/orchestrator/session.py`, `core/jarvis/orchestrator/approvals.py` (readback for `continue_past_budget`), `core/jarvis/server/app.py`, `core/jarvis/main.py`, `core/jarvis/secrets.py` (remove `ANTHROPIC_API_KEY`)
- Create: `core/jarvis/brain/services.py`
- Test: `core/tests/unit/test_server.py` (rewrite the key and user-text tests, add the new ones)

**Interfaces:**
- Events: `SettingsUpdatePayload(gemini_api_key: str | None = None, key_type: Literal["free", "paid"] | None = None, changes: dict[str, Any] = {})`; `AuthOkPayload(version, assistant_name, has_api_key, key_type: Literal["free", "paid"] = "free")`; `UsageUpdatedPayload(key_type: Literal["free", "paid"], summary: str, warn: bool = False, requests_today: int = 0, request_limit: int | None = None, today_usd: float = 0.0, month_usd: float = 0.0, daily_cap_usd: float = 0.0, monthly_cap_usd: float = 0.0)`.
- `services.py`: `ModelFactory = Callable[[str, KeyType], ChatModel]`; `BrainServices(config, conn, registry, settings, meter, model_factory, clock)` with `BrainServices.create(config: JarvisConfig, conn: sqlite3.Connection, model_factory: ModelFactory | None = None) -> BrainServices` (default factory: `make_gemini_model(key, key_type, config.brain.request_timeout_s)`).
- `Session(send, services: BrainServices)`: builds one `ToolExecutor` (policy from `resolved_allowed_roots()` and `allowlisted_commands`, audit, undo, permissions on `services.conn`, approver = `_approve`, which sets AWAITING_APPROVAL, awaits `approvals.request`, then sets ACTING). `_handle_settings`: a key is stripped; empty sends `Error(code="bad_key")`; otherwise saved and a `Notification(title="API key saved")`; a `key_type` is saved with `Notification(title="Key type saved")`; either change drops the cached `Agent`. `_handle_user_text`: THINKING; quick command (if enabled) via `run_quick`; else no key gives `reply("no_key", lang)`; else the `Agent` (built on demand with `model_factory(key, key_type)`); then `AssistantDelta` + `AssistantDone(stop_reason)`; `UsageUpdated` after AI turns; the user text and reply are stored in `conversations` / `messages` (one conversation per session; model, tokens and cost on the reply row); IDLE. Unexpected exceptions log, send `Error(code="internal")`, go to ERROR then IDLE; `CancelledError` propagates.
- `create_app(config, token, *, db_path: Path | None = None, model_factory: ModelFactory | None = None)`: opens `open_database(db_path or data_dir() / "jarvis.db")`, builds `BrainServices`, tracks live sessions for a `notify` that sends a `Notification` to each and returns the count, starts `ReminderScheduler(conn, notify).run()` in the app lifespan and cancels it on shutdown; `auth_ok` reports `has_api_key` for `GEMINI_API_KEY` and the saved key type. `main.run()` no longer opens and closes the DB itself.

- [ ] **Step 1: Write the failing tests** (fixture: `create_app(JarvisConfig(), TOKEN, db_path=tmp_path / "j.db", model_factory=factory)`; `collect_until_idle(ws)` reads events until a `state_changed` to idle)

```python
def test_settings_update_saves_key_and_type(client):
    with client.websocket_connect("/ws") as ws:
        _auth(ws); ws.receive_text()
        ws.send_text(json.dumps({"type": "settings_update", "id": "2", "payload": {
            "gemini_api_key": "  AIzaSyA1234567890abcdefghijklmnopqrstuv\n", "key_type": "paid"}}))
        notes = [json.loads(ws.receive_text()) for _ in range(2)]
        assert {n["payload"]["title"] for n in notes} == {"API key saved", "Key type saved"}
        assert "AIza" not in json.dumps(notes)
    assert secrets.get_secret(secrets.GEMINI_API_KEY) == "AIzaSyA1234567890abcdefghijklmnopqrstuv"
    with client.websocket_connect("/ws") as ws:
        payload = _auth(ws)["payload"]
        assert (payload["has_api_key"], payload["key_type"]) == (True, "paid")

def test_empty_key_is_refused(client):
    with client.websocket_connect("/ws") as ws:
        _auth(ws); ws.receive_text()
        ws.send_text(json.dumps({"type": "settings_update", "id": "2", "payload": {"gemini_api_key": "   "}}))
        err = json.loads(ws.receive_text())
        assert (err["type"], err["payload"]["code"]) == ("error", "bad_key")
    assert not secrets.has_secret(secrets.GEMINI_API_KEY)

def test_user_text_without_key_explains_setup(client):
    with client.websocket_connect("/ws") as ws:
        _auth(ws); ws.receive_text()
        ws.send_text(json.dumps({"type": "user_text", "id": "3", "payload": {"text": "hello there"}}))
        events = collect_until_idle(ws)
        assert [e["type"] for e in events] == ["state_changed", "assistant_delta", "assistant_done", "state_changed"]
        assert events[2]["payload"]["text"] == reply("no_key", "en")

def test_quick_command_works_without_key(client):
    with client.websocket_connect("/ws") as ws:
        _auth(ws); ws.receive_text()
        ws.send_text(json.dumps({"type": "user_text", "id": "3", "payload": {"text": "what time is it"}}))
        done = [e for e in collect_until_idle(ws) if e["type"] == "assistant_done"][0]
        assert done["payload"]["text"].startswith("It's")

def test_ai_turn_with_fake_model(tmp_path):
    secrets.set_secret(secrets.GEMINI_API_KEY, "AIza-test")
    app = create_app(JarvisConfig(), TOKEN, db_path=tmp_path / "j.db",
                     model_factory=lambda key, kt: FakeChatModel([text_reply("Hello from Gemini")]))
    with TestClient(app).websocket_connect("/ws") as ws:
        assert _auth(ws)["payload"]["has_api_key"] is True
        ws.receive_text()
        ws.send_text(json.dumps({"type": "user_text", "id": "3", "payload": {"text": "tell me a joke"}}))
        events = collect_until_idle(ws)
    assert [e for e in events if e["type"] == "assistant_done"][0]["payload"]["text"] == "Hello from Gemini"
    usage = [e for e in events if e["type"] == "usage_updated"][0]["payload"]
    assert usage["key_type"] == "free" and "of 500" in usage["summary"]
```

Keep the health, bad-token, non-auth-first, initial-state, cancel, invalid-event and unknown-approval tests.

- [ ] **Step 2: Run them to see them fail**

Run: `cd core && uv run pytest tests/unit/test_server.py -q`
Expected: FAIL (old payload fields, no brain).

- [ ] **Step 3: Implement the events, `services.py`, the session, the app and `main.py` changes**

- [ ] **Step 4: Regenerate the TypeScript protocol and run everything**

Run: `cd core && uv run python scripts/gen_ts_types.py && uv run pytest -q && uv run ruff check . && uv run mypy jarvis/safety jarvis/tools`
Expected: all pass, clean.

- [ ] **Step 5: Commit** (`Wire the Gemini brain into the session: settings, quick commands, agent, usage, reminders`)

---

### Task 12: App UI for the key and usage

**Files:**
- Modify: `app/src/components/ApiKeyForm.tsx`, `app/src/state/store.ts`, `app/src/App.tsx` (and `app/src/lib/protocol.ts`, already regenerated)

**Interfaces:**
- Consumes: regenerated `protocol.ts` types (`SettingsUpdatePayload.gemini_api_key`, `key_type`; `AuthOkPayload.key_type`; `UsageUpdatedPayload.summary`, `warn`).
- Store adds `keyType: "free" | "paid"` (from `auth_ok`, and from the key form after saving), `usageSummary: string | null` and `usageWarn: boolean` (from `usage_updated`); a `notification` titled "Reminder" shows like other notifications.
- Key form: placeholder "Paste your Gemini API key", a line "Get one free at aistudio.google.com → Get API key", a Free / Paid-or-credits choice with one line each ("Free: JARVIS asks before sending files or clipboard to Google." / "Paid or credits: billing on, e.g. Google AI Pro's $10 monthly credit."), Save sends `settings_update` with both fields; when a key already exists the choice can be changed alone. The usage line sits under the status orb, amber when `usageWarn`.

- [ ] **Step 1: Implement the store and component changes**

- [ ] **Step 2: Type-check and build**

Run: `cd app && npm run typecheck && npm run build`
Expected: both succeed.

- [ ] **Step 3: Confirm the protocol file is current**

Run: `cd core && uv run python scripts/gen_ts_types.py --check`
Expected: exit 0.

- [ ] **Step 4: Commit** (`App: Gemini key form with free or paid choice, usage line`)

---

### Task 13: Docs and full verification

**Files:**
- Modify: `PROGRESS.md`, `README.md`, `CLAUDE.md` (repo root)

- [ ] **Step 1: Update the docs**

PROGRESS.md: Phase 1 done (Gemini brain, quick commands, privacy guard, usage meter, reminder alerts), decision 6 answered ($1/day, $10/month on paid keys; free keys count requests), decision 7 changed to English, Tamil and Tanglish, how to try it on Windows (get a key in AI Studio, paste it, pick Free or Paid), known issues (not tested against the live API from this container; streaming later; Windows toast for reminders later). README: Gemini key setup instead of Anthropic. CLAUDE.md: brain package notes, "verify Gemini API details against https://ai.google.dev/gemini-api/docs before implementing them", the `ai_sharing` rule.

- [ ] **Step 2: Run the full verification**

Run: `cd core && uv run pytest -q && uv run ruff check . && uv run mypy jarvis/safety jarvis/tools && uv run python scripts/gen_ts_types.py --check && cd ../app && npm run typecheck && npm run build`
Expected: every command succeeds.

- [ ] **Step 3: Commit and push**

```bash
git add PROGRESS.md README.md CLAUDE.md
git commit -m "Docs: Phase 1 Gemini brain, languages, budget decision"
git push -u origin claude/pensive-hopper-rxmg55
```
