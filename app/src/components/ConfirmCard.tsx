import type { ApprovalRequestedPayload } from "../lib/protocol";
import { core } from "../lib/ws";
import { useJarvis } from "../state/store";

const TIER_LABEL = ["Read-only", "Reversible", "Consequential", "Forbidden"];

export function ConfirmCard({ request }: { request: ApprovalRequestedPayload }) {
  const resolveApproval = useJarvis((s) => s.resolveApproval);
  const answer = (choice: "approve" | "deny" | "always_allow") => {
    core.send({ type: "approval_response", payload: { request_id: request.request_id, choice } });
    resolveApproval(request.request_id);
  };

  return (
    <div role="alertdialog" aria-label={`Approve ${request.tool}?`}
      className="rounded-xl border border-orange-500/40 bg-orange-500/5 p-4 text-sm">
      <div className="mb-2 flex items-center justify-between">
        <span className="font-semibold text-orange-300">Approval needed: {request.tool}</span>
        <span className="text-xs text-neutral-400">
          Tier {request.risk_tier} · {TIER_LABEL[request.risk_tier]} · auto-deny in {request.timeout_s}s
        </span>
      </div>
      {request.untrusted_warning && (
        <p className="mb-2 rounded-md bg-red-500/15 px-3 py-2 text-red-300">
          Warning: this request came after reading untrusted content (web, email or files). Check it carefully.
        </p>
      )}
      <pre className="mb-2 max-h-60 overflow-auto rounded-md bg-neutral-900 p-3 text-xs text-neutral-200">
        {JSON.stringify(request.args, null, 2)}
      </pre>
      <p className="mb-3 text-neutral-400">Why: {request.reason}</p>
      <div className="flex gap-2">
        <button autoFocus onClick={() => answer("approve")}
          className="rounded-md bg-emerald-500 px-3 py-1.5 font-medium text-neutral-950 hover:bg-emerald-400">
          Approve
        </button>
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
      </div>
    </div>
  );
}
