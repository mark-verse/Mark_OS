# Phase 2 completion: design

Date: 2026-12-24. Status: approved by the owner's standing instruction ("Start Phase 2", questions opted out).
Every call below is mine, recorded so the owner can check it.

## Intent

Finish Phase 2 of the JARVIS spec (section 14): the safety core (tool registry, policy engine,
confirmation cards, audit log, undo journal, path guard, shell policy, kill switch) and the tools
(system, files, apps, shell, web search and fetch, clipboard, reminders), so that scenarios 2, 3, 6, 8,
9 and 11 pass and the safety suite stays at 100%. Windows 10/11 is the target; everything OS-specific
stays in `core/jarvis/platform/`.

What already exists (Phase 0, early Phase 2, Phase 1): the registry, executor, policy engine, path
guard, shell policy, audit log, undo journal (single step), approvals, always-allow rules, the Gemini
agent, quick commands, and the tools list_dir, move, read_file, file_info, search_files,
create_folder, delete, open_file, open_url, clipboard, system_info, get_datetime, fetch_page,
run_command and reminders.

## Goals, by scenario

- **2, "Organize my Downloads folder by file type."** The plan shows as a checklist, files move
  (Tier 1, logged), and "undo that" puts everything back: every reversible action of that request,
  newest first.
- **3, "Delete the .tmp files in my Projects folder."** The card lists the files; they go to the
  Recycle Bin only after approval. (Works today; the card gains a readable file list.)
- **6, "Find the lease PDF I downloaded last month."** Search by name, a date range and content,
  including PDF text, then open the file.
- **8, "Open VS Code with my project and start the dev server."** open_app opens VS Code on the
  folder (Tier 1). The dev server starts in its own window after a card, or with no card when that
  exact command is allowlisted.
- **9, "Remind me to call Mom at 7 pm."** Works as a quick command (no AI). At 7 pm a Windows
  notification appears and the reminder is spoken, even with no JARVIS window open.
- **11, "Stop!"** mid-task: running commands are killed, pending cards are denied, speech stops, and
  nothing further runs. The hotkey, Esc, the tray menu and typing "stop" all do this.

## Non-goals

Restoring Recycle Bin items as an undo of delete; stopping a background process by voice; per-tool
permission overrides beyond reviewing and revoking always-allow rules; Word or Excel content
search; search providers other than Gemini; mute-mic and pause in the tray (they arrive with voice
in Phase 3).

## Rulings

1. **Undo is per request.** "Undo that" reverses every pending reversible action of the most recent
   request that still has one, newest first. If one step fails (say, the original name is taken
   again), the rest still run, and the message says what could not be undone; failed entries stay
   pending so the owner can retry. A request is one quick command or one agent turn; the audit
   log records its id (migration 0003; shipped migrations are never edited).
2. **Undo is owner-initiated only.** It runs from the "undo" quick command (English, Tamil,
   Tanglish), a UI undo button or the undo event. It is not a tool the model can call, so a web page
   cannot trick the model into reverting the owner's work.
3. **Cards show the model's stated reason** (spec 6.6), labelled as the AI's own words and kept apart
   from the policy's reasons. This reverses the Phase 1 ruling that kept it off the cards. The text is
   redacted and cut at 300 characters.
4. **File writes.** create_file, rename and copy are Tier 1 and undoable. Undoing a created file or
   a copy sends it to the Recycle Bin, never a permanent delete, and only when its content is
   unchanged since JARVIS wrote it. edit_file (find-and-replace, or a full rewrite) is Tier 2, its
   card shows a diff, and it keeps a backup copy in the JARVIS data folder so undo restores the
   original, again only if nobody changed the file since. Text files up to 1 MB only.
5. **Apps open from a catalog.** open_app accepts names from a built-in Windows list (Notepad,
   Calculator, Paint, File Explorer, Edge, Chrome, Firefox, VS Code, Word, Excel, PowerPoint,
   Outlook, Windows Terminal, Settings) plus the owner's own config entries (an absolute .exe path
   each). It launches through ShellExecute (Python's os.startfile with arguments), never through
   cmd.exe, so a file name with "&" cannot inject a command. VS Code starts from Code.exe, not
   code.cmd. File Explorer only opens folders; given a file it highlights the file and does not run
   it. If the file handed to an app is an executable or script, open_app is Tier 2, like open_file.
6. **close_app is Tier 2 and graceful.** It asks the app to close (taskkill without /F), so the app
   can still ask about unsaved work. Windows system and security processes, and JARVIS itself, are
   refused.
7. **focus_window** finds a visible window by title or app name and brings it forward with Win32
   calls. Windows sometimes refuses a background program's request to switch focus; then the
   taskbar button flashes and the reply says so.
8. **Background commands.** run_command gains `background`. The same shell policy decides the tier,
   so an allowlisted exact command starts with no card. The process opens its own console window
   and the call returns at once. The kill switch stops the current request, including any command
   still running in the foreground, but it does not close a background window the owner approved;
   the owner closes it.
9. **Web search uses Gemini's Google Search grounding**, in a separate request that carries only the
   search tool (not the preview feature that mixes it with function calling). Google offers it on
   paid keys only. With a free key the tool says so and offers to open the search in the browser.
   The estimate counts $14 per 1,000 searches after the first 5,000 each month (both in config, since
   that allowance is shared across the owner's whole Google project). A search is refused once the
   budget is reached. Results are untrusted.
10. **Reminders.** The quick commands learn clock times ("at 7 pm", "at 19:30", "tomorrow at 9 am",
    Tanglish "saayangaalam 7 manikku", Tamil "மாலை 7 மணிக்கு"). A time without am or pm means the next
    time that hour comes round. Due reminders show a Windows toast (PowerShell, with the text passed
    on standard input, never in the command line) and are spoken with Windows' built-in voice until
    Phase 4 brings JARVIS's own. Each has a config switch. If the text is in Tamil script and no
    Tamil voice is installed, the spoken line is a short English "You have a reminder" and the toast
    shows the text. Reminders now fire without an open window; open windows also get the in-app
    notice.
11. **Kill switch.** Cancel also stops reminder speech. Typing "stop" (or Tanglish "niruthu", Tamil
    "நிறுத்து") while a request runs cancels it instead of being refused as busy.
12. **Plan checklist.** A new update_plan tool (Tier 0) goes through the executor like any tool; the
    agent forwards its steps to the window as plan_updated.
13. **Activity log and permissions** live in the main window as tabs: filter by tool, tier and date,
    undo buttons on undoable entries, and a list of always-allow rules with Revoke. New protocol
    events carry them; the always-allow table gains a readable summary column (migration 0003).
14. **Tray menu:** show or hide JARVIS, Stop (the kill switch), Settings, Quit.
15. **PDF text** comes from pypdf (pure Python, no native parts): first 50 pages, files up to 20 MB.
16. **search_files** gains modified_after and modified_before (ISO dates), so "last month" is exact.

## Constraints

Spec sections 5.1, 6.2, 6.4 to 6.7 and 14; CLAUDE.md. Every tool call goes through
ToolExecutor.execute and PolicyEngine.evaluate. Tests never touch real folders (tmp_path) and never
call Gemini (FakeChatModel). Windows-only code is tested on Linux through fakes and pure helper
functions. No secrets in the repo or in logs.

## Left to the builder

Exact wording of replies (in English, Tamil and Tanglish), Tailwind styling within the dark HUD look,
and file layout inside each package.
