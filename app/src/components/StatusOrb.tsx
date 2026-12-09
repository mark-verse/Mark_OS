import type { AssistantState } from "../lib/protocol";

const COLORS: Record<AssistantState, string> = {
  idle: "bg-cyan-400/60",
  listening: "bg-emerald-400",
  transcribing: "bg-emerald-300",
  thinking: "bg-violet-400",
  acting: "bg-amber-400",
  awaiting_approval: "bg-orange-500",
  speaking: "bg-cyan-300",
  cancelled: "bg-neutral-500",
  error: "bg-red-500",
};

export function StatusOrb({ state }: { state: AssistantState }) {
  const animate = state !== "idle" && state !== "cancelled";
  return (
    <div className="flex items-center gap-2" role="status" aria-label={`Assistant is ${state}`}>
      <span className={`inline-block h-3 w-3 rounded-full ${COLORS[state]} ${animate ? "orb-animate" : ""}`} />
      <span className="text-xs uppercase tracking-widest text-neutral-400">{state.replace("_", " ")}</span>
    </div>
  );
}
