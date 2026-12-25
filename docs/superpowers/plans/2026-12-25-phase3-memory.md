# Phase 3 (Memory) Implementation Plan — draft

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Status: task list and decisions written 2026-12-25 (13:19–13:25 IST, the time box the owner set).
> Before Task 1, expand each task into RED/GREEN steps (writing-plans format). Nothing below is built yet.

**Goal:** JARVIS remembers the owner: profile facts, past conversations, saved routines and chosen
documents. It recalls them inside a token budget, never resurfaces forgotten items, and lets the owner
view, edit, pin, export and wipe everything.

**Architecture:** `core/jarvis/memory/` holds the store (SQLite + FTS5, migration 0004), retrieval
(keyword + vector + recency, budgeted), extraction (fast model after each conversation, JSON candidates),
and document indexing. Memory reaches the brain only through tools (memory_search Tier 0,
memory_save / memory_forget Tier 1 with undo) and a budgeted profile block in the system prompt.

**Tech stack:** Python 3.12+, sqlite3 FTS5, Gemini via `brain/gemini.py` (fast model from `[models]`),
React + Zustand for the Memory tab.

**Spec:** the owner's original message, section 6.3 (Memory), section 3 scenario 7, section 14 Phase 3
("Scenario 7 passes. Deleted memories never resurface. Export and wipe work.").

## Global Constraints

- Memory types: profile (always injected), episodic (conversation and task summaries with timestamps),
  knowledge (indexed documents from folders the owner picks), procedural (saved routines).
- Write path: after each conversation the fast model extracts candidates as JSON with `content`, `kind`,
  `category`, `confidence`, `source`; dedupe and merge with existing memories.
- Never store secrets, passwords or API keys (reuse `safety/redact.py` detection; refuse, do not mask).
  Health, finance and other sensitive details are stored only when the owner explicitly says "remember".
- Read path: hybrid retrieval (vector + keyword) with recency weighting, inside a fixed token budget.
- Commands in English, Tamil and Tanglish: "Remember that …", "Forget …", "What do you know about me?"
  (all fixed replies go in `brain/replies.py` in all three languages).
- Memory manager UI: view, search, edit, pin, delete; export as JSON; wipe everything.
- Migrations are append-only: this phase adds 0004 and never edits 0001–0003.
- Every tool call goes through `ToolExecutor.execute`; Tier 1 tools need undo handlers.
- Tests never call the live Gemini API (FakeChatModel) and never touch real folders (tmp_path).

## Decisions taken while drafting (rulings, each reversible)

1. Claude's memory tool (spec 6.3 asks to evaluate it): it is a Claude API feature and JARVIS's brain is
   Gemini, so it does not apply; JARVIS keeps its own store. Tell the owner (spec says "tell me").
2. Vectors: the spec's default is a local sentence-transformers model, which pulls PyTorch (hundreds of
   MB) onto an office laptop. Plan: build keyword + recency retrieval first behind an `Embedder`
   protocol, then add vectors as an optional extra (`jarvis-core[vectors]`), with Gemini embeddings as
   the opt-in API alternative. Confirm the size trade-off with the owner before making it the default.
3. "Deleted memories never resurface": forgetting deletes the row and keeps a tombstone (normalized
   content hash), and extraction drops any candidate whose hash is tombstoned. Wipe clears tombstones
   only when the owner asks for a full reset.
4. Extraction runs only when a key is saved, uses the router's fast model, and sends the conversation
   already shared with Google for that turn (no new data leaves the machine).

## Review Focus

1. A forgotten fact said again in a later conversation must not come back through extraction.
2. A secret pasted in chat ("my password is …") must never be stored, even with "remember".
3. Tamil and Tanglish "remember / forget / what do you know about me" phrasings route to memory.
4. The profile block must stay inside its token budget with hundreds of memories.
5. Document indexing must stay inside allowed roots (path guard) and skip credential paths.

---

### Task 1: Memory store and migration 0004
Files: `core/jarvis/storage/migrations.py` (append 0004), `core/jarvis/memory/store.py`,
`core/tests/unit/test_memory_store.py`.
Tables: memories (id, kind, category, content, confidence, source, pinned, created_at, updated_at,
last_used_at), memories_fts (FTS5, external content), memory_tombstones (hash, forgotten_at).
Tests: add/update/pin/delete; FTS search; forget writes tombstone; export JSON round-trip; wipe.

### Task 2: Safety filter for memory content
Files: `core/jarvis/memory/filter.py`, test. Refuse secrets (redact patterns, "password", key shapes);
flag sensitive categories (health, finance) unless the request text contains an explicit remember.

### Task 3: Retrieval inside a token budget
Files: `core/jarvis/memory/retrieval.py`, test. Score = keyword rank + recency decay (+ vector score
when an embedder is configured); pinned and profile first; stop at the budget (chars/4 estimate).

### Task 4: Memory tools with undo
Files: `core/jarvis/tools/memory.py`, test. memory_search (Tier 0), memory_save and memory_forget
(Tier 1, undo restores or removes; forget's undo also clears the tombstone).

### Task 5: Quick commands in three languages
Files: `core/jarvis/brain/quick.py`, `core/jarvis/brain/replies.py`, tests. "Remember that …",
"Forget …", "What do you know about me?" work without a key (no AI), in English, Tamil, Tanglish.

### Task 6: Profile in the system prompt
Files: `core/jarvis/brain/prompt.py`, `core/jarvis/brain/agent.py`, tests. Budgeted profile block,
marked as owner-provided data; procedural routines listed by name.

### Task 7: Extraction after each conversation
Files: `core/jarvis/memory/extraction.py`, `core/jarvis/orchestrator/session.py`, tests with
FakeChatModel. JSON candidates, validation, filter, tombstone check, dedupe/merge, episodic summary.

### Task 8: Document indexing for chosen folders
Files: `core/jarvis/memory/documents.py`, config `[memory] index_folders`, tests. Text, Markdown and
PDF (reuse textract) chunked into FTS; path guard enforced; re-index on request.

### Task 9: Optional vectors
Files: `core/jarvis/memory/embeddings.py`, `pyproject.toml` extra, tests with a fake embedder.

### Task 10: Protocol events and Memory tab
Files: `core/jarvis/server/events.py` (memory_query, memory_list, memory_update, memory_delete,
memory_export, memory_wipe), regenerate `app/src/lib/protocol.ts`, `app/src/components/MemoryPanel.tsx`,
store and tab wiring. Checks: gen --check, npm typecheck and build, headless browser check.

### Task 11: Scenario 7 and docs
Files: `core/tests/acceptance/test_phase3_scenarios.py`, PROGRESS.md, README.md, CLAUDE.md.
Scenario 7: "Remember that I prefer meetings after 11 am." saves; a later scheduling request sees it in
context; "What do you know about me?" lists it; forget, then it never resurfaces; export and wipe work.
