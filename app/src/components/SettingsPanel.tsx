import { useEffect } from "react";
import { core } from "../lib/ws";
import { useJarvis } from "../state/store";
import { ApiKeyForm } from "./ApiKeyForm";

export function SettingsPanel() {
  const rules = useJarvis((s) => s.rules);

  useEffect(() => {
    core.send({ type: "permissions_query", payload: {} });
  }, []);

  return (
    <section className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto" aria-label="Settings">
      <div className="space-y-2">
        <h2 className="text-sm font-semibold text-cyan-300">Gemini key</h2>
        <ApiKeyForm />
      </div>

      <div className="space-y-2">
        <h2 className="text-sm font-semibold text-cyan-300">Always allowed</h2>
        <p className="text-xs text-neutral-500">
          Actions you chose to always allow. Each covers only that exact action with those exact details. Revoke one
          and JARVIS asks again next time.
        </p>
        {rules.length === 0 ? (
          <p className="text-sm text-neutral-500">None yet.</p>
        ) : (
          <ul className="space-y-2">
            {rules.map((rule) => (
              <li key={rule.id}
                className="flex items-center gap-3 rounded-lg border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-xs">
                <span className="font-mono text-neutral-200">{rule.tool}</span>
                <span className="flex-1 truncate text-neutral-400" title={rule.summary}>
                  {rule.summary}
                </span>
                <time className="text-neutral-600" dateTime={rule.created_at}>
                  {new Date(rule.created_at).toLocaleDateString()}
                </time>
                <button
                  onClick={() => core.send({ type: "permission_revoke", payload: { rule_id: rule.id } })}
                  className="rounded border border-red-500/40 px-2 py-0.5 text-red-300 hover:bg-red-500/10"
                >
                  Revoke
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
