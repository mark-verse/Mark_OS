import type { PlanStep } from "../lib/protocol";

const MARK: Record<NonNullable<PlanStep["status"]>, { icon: string; className: string; label: string }> = {
  pending: { icon: "○", className: "text-neutral-500", label: "to do" },
  active: { icon: "◐", className: "text-cyan-300 animate-pulse", label: "in progress" },
  done: { icon: "✓", className: "text-emerald-300", label: "done" },
  failed: { icon: "✗", className: "text-red-300", label: "failed" },
};

export function PlanChecklist({ steps }: { steps: PlanStep[] }) {
  const done = steps.filter((s) => s.status === "done").length;
  return (
    <div className="rounded-lg border border-cyan-500/20 bg-cyan-500/5 px-4 py-3 text-sm">
      <div className="mb-2 flex items-center justify-between text-xs">
        <span className="font-semibold uppercase tracking-wide text-cyan-300">Plan</span>
        <span className="text-neutral-400">
          {done} of {steps.length} done
        </span>
      </div>
      <ol className="space-y-1">
        {steps.map((step, i) => {
          const mark = MARK[step.status ?? "pending"];
          return (
            <li key={i} className="flex gap-2">
              <span className={mark.className} aria-label={mark.label}>
                {mark.icon}
              </span>
              <span className={step.status === "done" ? "text-neutral-400" : "text-neutral-200"}>{step.text}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
