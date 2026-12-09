import { useState } from "react";
import { core } from "../lib/ws";

export function ApiKeyForm({ hasKey }: { hasKey: boolean }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!value.trim()) return;
        core.send({ type: "settings_update", payload: { anthropic_api_key: value.trim(), changes: {} } });
        setValue("");
      }}
    >
      <input
        type="password"
        autoComplete="off"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder={hasKey ? "API key saved in Windows Credential Manager" : "Paste your Anthropic API key"}
        className="flex-1 rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2 text-sm outline-none focus:border-cyan-400"
      />
      <button className="rounded-md bg-cyan-500 px-3 py-2 text-sm font-medium text-neutral-950 hover:bg-cyan-400">
        Save key
      </button>
    </form>
  );
}
