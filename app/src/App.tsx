import { useEffect, useState } from "react";
import { ActivityLog } from "./components/ActivityLog";
import { ApiKeyForm } from "./components/ApiKeyForm";
import { CommandBar } from "./components/CommandBar";
import { ConfirmCard } from "./components/ConfirmCard";
import { PlanChecklist } from "./components/PlanChecklist";
import { SettingsPanel } from "./components/SettingsPanel";
import { StatusOrb } from "./components/StatusOrb";
import { ToolCard } from "./components/ToolCard";
import { core } from "./lib/ws";
import { type FeedItem, isBusy, useJarvis } from "./state/store";

function FeedEntry({ item }: { item: FeedItem }) {
  if (item.kind === "tool") return <ToolCard activity={item} />;
  if (item.kind === "plan") return <PlanChecklist steps={item.steps} />;
  return (
    <div
      className={`max-w-[85%] whitespace-pre-wrap rounded-xl px-4 py-2 text-sm ${
        item.role === "user" ? "ml-auto bg-cyan-500/15 text-cyan-100" : "bg-neutral-900 text-neutral-200"
      }`}
    >
      {item.text}
    </div>
  );
}

type Tab = "chat" | "activity" | "settings";
const TABS: { value: Tab; label: string }[] = [
  { value: "chat", label: "Chat" },
  { value: "activity", label: "Activity" },
  { value: "settings", label: "Settings" },
];

export default function App() {
  const { connection, assistantState, usageSummary, usageWarn, feed, notice, approvals, hasApiKey, apply, setConnection } =
    useJarvis();
  const [tab, setTab] = useState<Tab>("chat");

  // A confirmation card always comes to the front, whichever tab is open.
  useEffect(() => {
    if (approvals.length > 0) setTab("chat");
  }, [approvals.length]);

  useEffect(() => {
    const offEvent = core.onEvent(apply);
    const offStatus = core.onStatus(setConnection);
    void core.start();
    // The kill-switch hotkey and the tray menu (Stop, Settings) come from the Rust side.
    const unlisteners: (() => void)[] = [];
    if ("__TAURI_INTERNALS__" in window) {
      void import("@tauri-apps/api/event").then(async ({ listen }) => {
        unlisteners.push(await listen("kill-switch", () => core.send({ type: "cancel", payload: {} })));
        unlisteners.push(await listen("open-settings", () => setTab("settings")));
      });
    }
    return () => {
      offEvent();
      offStatus();
      unlisteners.forEach((off) => off());
      core.stop();
    };
  }, [apply, setConnection]);

  // Hovering the tray icon shows what JARVIS is doing.
  useEffect(() => {
    if (!("__TAURI_INTERNALS__" in window)) return;
    const status = connection === "connected" ? assistantState.replace("_", " ") : "core not connected";
    void import("@tauri-apps/api/core").then(({ invoke }) => invoke("set_tray_status", { status }).catch(() => {}));
  }, [assistantState, connection]);

  return (
    <main className="mx-auto flex h-screen max-w-3xl flex-col gap-4 p-6">
      <header className="flex items-start justify-between">
        <div className="flex items-center gap-5">
          <h1 className="text-lg font-semibold tracking-wide text-cyan-300">JARVIS</h1>
          <nav className="flex gap-1" aria-label="Views">
            {TABS.map((t) => (
              <button
                key={t.value}
                onClick={() => setTab(t.value)}
                aria-current={tab === t.value ? "page" : undefined}
                className={`rounded-md px-2.5 py-1 text-xs ${
                  tab === t.value ? "bg-cyan-500/15 text-cyan-200" : "text-neutral-400 hover:text-cyan-300"
                }`}
              >
                {t.label}
              </button>
            ))}
          </nav>
        </div>
        <div className="flex flex-col items-end gap-1">
          <div className="flex items-center gap-4">
            {isBusy(assistantState) && (
              <button
                onClick={() => core.send({ type: "cancel", payload: {} })}
                className="rounded-md border border-red-500/50 px-2 py-0.5 text-xs font-medium text-red-300 hover:bg-red-500/10"
                title="Stop everything (Ctrl+Alt+Shift+X, or type stop)"
              >
                Stop
              </button>
            )}
            <StatusOrb state={assistantState} />
            <span
              className={`rounded-full px-2 py-0.5 text-xs ${
                connection === "connected" ? "bg-emerald-500/20 text-emerald-300" : "bg-red-500/20 text-red-300"
              }`}
            >
              {connection === "connected" ? "Connected" : connection === "connecting" ? "Connecting…" : "Disconnected"}
            </span>
          </div>
          {usageSummary && (
            <p className={`text-xs ${usageWarn ? "text-amber-400" : "text-neutral-500"}`}>{usageSummary}</p>
          )}
        </div>
      </header>

      {notice && <p className="text-sm text-neutral-400">{notice}</p>}

      {tab === "chat" && (
        <>
          {connection === "connected" && !hasApiKey && <ApiKeyForm />}
          <section className="flex-1 space-y-3 overflow-y-auto" aria-live="polite">
            {feed.map((item) => (
              <FeedEntry key={`${item.kind}-${item.id}`} item={item} />
            ))}
            {approvals.map((a) => (
              <ConfirmCard key={a.request_id} request={a} />
            ))}
          </section>
        </>
      )}
      {tab === "activity" && <ActivityLog />}
      {tab === "settings" && <SettingsPanel />}

      <CommandBar onSent={() => setTab("chat")} />
    </main>
  );
}
