import { useState } from "react";
import { core } from "../lib/ws";
import { type ToolActivity, useJarvis } from "../state/store";

const STATUS: Record<ToolActivity["status"], { label: string; className: string }> = {
  running: { label: "Running", className: "text-cyan-300" },
  ok: { label: "Done", className: "text-emerald-300" },
  error: { label: "Failed", className: "text-red-300" },
  denied: { label: "Denied", className: "text-amber-300" },
  blocked: { label: "Blocked", className: "text-red-300" },
  cancelled: { label: "Stopped", className: "text-neutral-400" },
};

const UNDO_LABEL: Record<ToolActivity["undo"], string> = {
  none: "Undo",
  sent: "Undoing…",
  done: "Undone",
  failed: "Undo failed",
};

export function ToolCard({ activity }: { activity: ToolActivity }) {
  const [open, setOpen] = useState(false);
  const markUndoSent = useJarvis((s) => s.markUndoSent);
  const status = STATUS[activity.status];
  const canUndo = activity.undoable && activity.auditId !== null;

  const undo = () => {
    if (!activity.auditId) return;
    core.send({ type: "undo", payload: { tool_call_id: activity.auditId } });
    markUndoSent(activity.id);
  };

  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-xs">
      <div className="flex items-center gap-2">
        <span className={`${status.className} ${activity.status === "running" ? "animate-pulse" : ""}`}>
          {status.label}
        </span>
        <span className="font-mono text-neutral-300">{activity.tool}</span>
        <span className="flex-1" />
        {canUndo && (
          <button
            onClick={undo}
            disabled={activity.undo !== "none"}
            className="rounded border border-neutral-700 px-2 py-0.5 text-neutral-300 enabled:hover:border-cyan-400 disabled:opacity-60"
          >
            {UNDO_LABEL[activity.undo]}
          </button>
        )}
        <button onClick={() => setOpen((v) => !v)} aria-expanded={open} className="text-neutral-500 hover:text-cyan-300">
          {open ? "Hide details" : "Details"}
        </button>
      </div>
      {activity.summary && <p className="mt-1 whitespace-pre-wrap text-neutral-400">{activity.summary}</p>}
      {open && (
        <pre className="mt-2 max-h-48 overflow-auto rounded bg-neutral-950 p-2 text-neutral-300">
          {JSON.stringify(activity.args, null, 2)}
        </pre>
      )}
    </div>
  );
}
