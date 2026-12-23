import { useEffect } from "react";
import { ApiKeyForm } from "./components/ApiKeyForm";
import { CommandBar } from "./components/CommandBar";
import { ConfirmCard } from "./components/ConfirmCard";
import { StatusOrb } from "./components/StatusOrb";
import { core } from "./lib/ws";
import { useJarvis } from "./state/store";

export default function App() {
  const { connection, assistantState, usageSummary, usageWarn, messages, notice, approvals, apply, setConnection } =
    useJarvis();

  useEffect(() => {
    const offEvent = core.onEvent(apply);
    const offStatus = core.onStatus(setConnection);
    void core.start();
    // Kill switch / Esc from Rust global shortcut handler.
    let unlisten: (() => void) | undefined;
    if ("__TAURI_INTERNALS__" in window) {
      void import("@tauri-apps/api/event").then(({ listen }) =>
        listen("kill-switch", () => core.send({ type: "cancel", payload: {} })).then((u) => (unlisten = u)),
      );
    }
    return () => {
      offEvent();
      offStatus();
      unlisten?.();
      core.stop();
    };
  }, [apply, setConnection]);

  return (
    <main className="mx-auto flex h-screen max-w-3xl flex-col gap-4 p-6">
      <header className="flex items-start justify-between">
        <h1 className="text-lg font-semibold tracking-wide text-cyan-300">JARVIS</h1>
        <div className="flex flex-col items-end gap-1">
          <div className="flex items-center gap-4">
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

      {connection === "connected" && <ApiKeyForm />}
      {notice && <p className="text-sm text-neutral-400">{notice}</p>}

      <section className="flex-1 space-y-3 overflow-y-auto" aria-live="polite">
        {messages.map((m) => (
          <div
            key={m.id}
            className={`max-w-[85%] rounded-xl px-4 py-2 text-sm ${
              m.role === "user" ? "ml-auto bg-cyan-500/15 text-cyan-100" : "bg-neutral-900 text-neutral-200"
            }`}
          >
            {m.text}
          </div>
        ))}
        {approvals.map((a) => (
          <ConfirmCard key={a.request_id} request={a} />
        ))}
      </section>

      <CommandBar />
    </main>
  );
}
