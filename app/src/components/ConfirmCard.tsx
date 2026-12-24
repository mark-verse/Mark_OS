import { useEffect, useState } from "react";
import { DIFF_LINE_CLASS, classifyDiffLine, looksLikeDiff } from "../lib/diff";
import type { ApprovalRequestedPayload } from "../lib/protocol";
import { core } from "../lib/ws";
import { useJarvis } from "../state/store";

const TIER_LABEL = ["Read-only", "Reversible", "Consequential", "Forbidden"];
const NOT_EDITABLE = new Set(["continue_past_budget"]); // JARVIS's own questions have nothing to edit

type Choice = "approve" | "deny" | "always_allow";

function Preview({ text }: { text: string }) {
  if (!looksLikeDiff(text)) {
    return <pre className="max-h-60 overflow-auto rounded-md bg-neutral-900 p-3 text-xs text-neutral-200">{text}</pre>;
  }
  return (
    <pre className="max-h-72 overflow-auto rounded-md bg-neutral-900 py-2 text-xs" aria-label="Changes">
      {text.split("\n").map((line, i) => (
        <div key={i} className={`px-3 ${DIFF_LINE_CLASS[classifyDiffLine(line)]}`}>
          {line || " "}
        </div>
      ))}
    </pre>
  );
}

/** Parses the edited JSON: an object, or an error message to show (and nothing is sent). */
export function parseEditedArgs(text: string): { args: Record<string, unknown> } | { error: string } {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (err) {
    return { error: `That isn't valid JSON: ${(err as Error).message}` };
  }
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return { error: "The details must be a JSON object, like the ones shown." };
  }
  return { args: value as Record<string, unknown> };
}

export function ConfirmCard({ request }: { request: ApprovalRequestedPayload }) {
  const resolveApproval = useJarvis((s) => s.resolveApproval);
  const [secondsLeft, setSecondsLeft] = useState(request.timeout_s);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(() => JSON.stringify(request.args, null, 2));
  const [editError, setEditError] = useState<string | null>(null);
  const [showArgs, setShowArgs] = useState(!request.preview);

  useEffect(() => {
    const timer = window.setInterval(() => setSecondsLeft((s) => Math.max(0, s - 1)), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const answer = (choice: Choice) => {
    core.send({ type: "approval_response", payload: { request_id: request.request_id, choice } });
    resolveApproval(request.request_id);
  };

  const sendEdit = () => {
    const parsed = parseEditedArgs(draft);
    if ("error" in parsed) {
      setEditError(parsed.error);
      return;
    }
    core.send({
      type: "approval_response",
      payload: { request_id: request.request_id, choice: "edit", edited_args: parsed.args },
    });
    resolveApproval(request.request_id);
  };

  return (
    <div role="alertdialog" aria-label={`Approve ${request.tool}?`}
      className="rounded-xl border border-orange-500/40 bg-orange-500/5 p-4 text-sm">
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="font-semibold text-orange-300">Approval needed: {request.tool}</span>
        <span className="text-xs text-neutral-400">
          Tier {request.risk_tier} · {TIER_LABEL[request.risk_tier]} · auto-deny in {secondsLeft}s
        </span>
      </div>

      <p className="mb-3 text-base text-neutral-100">{request.readback}</p>

      {request.untrusted_warning && (
        <p className="mb-3 rounded-md bg-red-500/15 px-3 py-2 text-red-300">
          Warning: this came after reading untrusted content (a web page, an email or a file). Check it carefully.
        </p>
      )}

      <p className="mb-2 text-neutral-300">
        <span className="text-neutral-500">Why JARVIS asks: </span>
        {request.reason}
      </p>

      {request.model_note && (
        <blockquote className="mb-3 border-l-2 border-cyan-500/50 pl-3 text-neutral-300">
          <span className="block text-xs text-cyan-400/80">The AI says (its own words, not a safety check):</span>
          {request.model_note}
        </blockquote>
      )}

      {editing ? (
        <div className="mb-3">
          <label className="mb-1 block text-xs text-neutral-400" htmlFor={`edit-${request.request_id}`}>
            Edit the details, then send. JARVIS checks the edited version again before anything runs.
          </label>
          <textarea
            id={`edit-${request.request_id}`}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              setEditError(null);
            }}
            spellCheck={false}
            rows={Math.min(16, draft.split("\n").length + 1)}
            className="w-full rounded-md border border-neutral-700 bg-neutral-900 p-3 font-mono text-xs text-neutral-100 outline-none focus:border-cyan-400"
          />
          {draft.includes("[REDACTED]") && (
            <p className="mt-1 text-xs text-amber-300">
              Some values are hidden as [REDACTED]. Sending them unchanged replaces the real value with that text.
            </p>
          )}
          {editError && <p role="alert" className="mt-1 text-xs text-red-300">{editError}</p>}
        </div>
      ) : (
        <div className="mb-3 space-y-2">
          {request.preview && <Preview text={request.preview} />}
          {request.preview && (
            <button onClick={() => setShowArgs((v) => !v)} className="text-xs text-neutral-500 hover:text-cyan-300">
              {showArgs ? "Hide details" : "Show details"}
            </button>
          )}
          {showArgs && (
            <pre className="max-h-60 overflow-auto rounded-md bg-neutral-900 p-3 text-xs text-neutral-200">
              {JSON.stringify(request.args, null, 2)}
            </pre>
          )}
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        {editing ? (
          <>
            <button onClick={sendEdit}
              className="rounded-md bg-emerald-500 px-3 py-1.5 font-medium text-neutral-950 hover:bg-emerald-400">
              Send edited version
            </button>
            <button onClick={() => { setEditing(false); setEditError(null); }}
              className="rounded-md bg-neutral-800 px-3 py-1.5 text-neutral-200 hover:bg-neutral-700">
              Cancel edit
            </button>
          </>
        ) : (
          <>
            <button autoFocus onClick={() => answer("approve")}
              className="rounded-md bg-emerald-500 px-3 py-1.5 font-medium text-neutral-950 hover:bg-emerald-400">
              Approve
            </button>
            {!NOT_EDITABLE.has(request.tool) && (
              <button onClick={() => setEditing(true)}
                className="rounded-md border border-neutral-700 px-3 py-1.5 text-neutral-200 hover:border-cyan-400">
                Edit
              </button>
            )}
            <button onClick={() => answer("deny")}
              className="rounded-md bg-neutral-800 px-3 py-1.5 text-neutral-200 hover:bg-neutral-700">
              Deny
            </button>
            {request.allow_always_option && (
              <button onClick={() => answer("always_allow")}
                className="rounded-md border border-neutral-700 px-3 py-1.5 text-neutral-300 hover:border-cyan-400">
                Always allow this exact action
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}
