import { useEffect, useMemo, useState } from "react";
import type { ActivityEntry } from "../lib/protocol";
import { core } from "../lib/ws";
import { useJarvis } from "../state/store";

const TIER_LABEL = ["Read-only", "Reversible", "Consequential", "Forbidden"];
type Range = "today" | "7d" | "30d" | "all";
const RANGES: { value: Range; label: string }[] = [
  { value: "today", label: "Today" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "all", label: "All" },
];

function sinceFor(range: Range): string | null {
  if (range === "all") return null;
  const start = new Date();
  if (range === "today") start.setHours(0, 0, 0, 0);
  else start.setDate(start.getDate() - (range === "7d" ? 7 : 30));
  return start.toISOString();
}

const STATUS_CLASS: Record<string, string> = {
  ok: "text-emerald-300",
  error: "text-red-300",
  blocked: "text-red-300",
  denied: "text-amber-300",
  cancelled: "text-neutral-400",
  edited: "text-cyan-300",
};

function Entry({ entry, undone }: { entry: ActivityEntry; undone: boolean }) {
  const [open, setOpen] = useState(false);
  const [sent, setSent] = useState(false);
  const when = new Date(entry.started_at);
  return (
    <li className="rounded-lg border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-xs">
      <div className="flex items-center gap-2">
        <time className="w-32 shrink-0 text-neutral-500" dateTime={entry.started_at}>
          {Number.isNaN(when.getTime()) ? entry.started_at : when.toLocaleString()}
        </time>
        <span className="font-mono text-neutral-200">{entry.tool}</span>
        <span className="rounded bg-neutral-800 px-1.5 py-0.5 text-neutral-400">
          Tier {entry.risk_tier} · {TIER_LABEL[entry.risk_tier] ?? "?"}
        </span>
        <span className={STATUS_CLASS[entry.status] ?? "text-neutral-300"}>{entry.status}</span>
        <span className="flex-1" />
        {entry.undoable && (
          <button
            disabled={sent || undone}
            onClick={() => {
              core.send({ type: "undo", payload: { tool_call_id: entry.id } });
              setSent(true);
            }}
            className="rounded border border-neutral-700 px-2 py-0.5 text-neutral-300 enabled:hover:border-cyan-400 disabled:opacity-60"
          >
            {undone ? "Undone" : sent ? "Undoing…" : "Undo"}
          </button>
        )}
        <button onClick={() => setOpen((v) => !v)} aria-expanded={open} className="text-neutral-500 hover:text-cyan-300">
          {open ? "Hide" : "Details"}
        </button>
      </div>
      {entry.summary && <p className="mt-1 whitespace-pre-wrap text-neutral-400">{entry.summary}</p>}
      {open && (
        <pre className="mt-2 max-h-48 overflow-auto rounded bg-neutral-950 p-2 text-neutral-300">
          {JSON.stringify(entry.args, null, 2)}
          {`\ndecision: ${entry.decision}`}
        </pre>
      )}
    </li>
  );
}

export function ActivityLog() {
  const activity = useJarvis((s) => s.activity);
  const undoneIds = useJarvis((s) => s.undoneIds);
  const [tool, setTool] = useState("");
  const [tier, setTier] = useState("");
  const [range, setRange] = useState<Range>("7d");
  const [knownTools, setKnownTools] = useState<string[]>([]);

  const query = useMemo(
    () => ({ tool: tool || null, tier: tier === "" ? null : Number(tier), since: sinceFor(range), limit: 200 }),
    [tool, tier, range],
  );

  useEffect(() => {
    core.send({ type: "activity_query", payload: query });
  }, [query]);

  // Refresh after an undo so the list shows what can still be undone.
  useEffect(() => {
    if (undoneIds.length > 0) core.send({ type: "activity_query", payload: query });
  }, [undoneIds, query]);

  useEffect(() => {
    setKnownTools((known) => Array.from(new Set([...known, ...activity.map((e) => e.tool)])).sort());
  }, [activity]);

  const select = "rounded-md border border-neutral-800 bg-neutral-900 px-2 py-1 text-xs text-neutral-200";
  return (
    <section className="flex min-h-0 flex-1 flex-col gap-3" aria-label="Activity log">
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Tool" value={tool} onChange={(e) => setTool(e.target.value)} className={select}>
          <option value="">All tools</option>
          {knownTools.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <select aria-label="Risk tier" value={tier} onChange={(e) => setTier(e.target.value)} className={select}>
          <option value="">All tiers</option>
          {TIER_LABEL.map((label, i) => (
            <option key={label} value={String(i)}>
              Tier {i} · {label}
            </option>
          ))}
        </select>
        <select aria-label="Date" value={range} onChange={(e) => setRange(e.target.value as Range)} className={select}>
          {RANGES.map((r) => (
            <option key={r.value} value={r.value}>
              {r.label}
            </option>
          ))}
        </select>
        <button
          onClick={() => core.send({ type: "activity_query", payload: query })}
          className="text-xs text-neutral-500 hover:text-cyan-300"
        >
          Refresh
        </button>
      </div>
      {activity.length === 0 ? (
        <p className="text-sm text-neutral-500">Nothing here yet for these filters.</p>
      ) : (
        <ol className="flex-1 space-y-2 overflow-y-auto">
          {activity.map((entry) => (
            <Entry key={entry.id} entry={entry} undone={undoneIds.includes(entry.id)} />
          ))}
        </ol>
      )}
    </section>
  );
}
