import { useEffect, useState } from "react";
import type { SettingsUpdatePayload } from "../lib/protocol";
import { core } from "../lib/ws";
import { type KeyType, useJarvis } from "../state/store";

const KEY_TYPES: { value: KeyType; label: string; note: string }[] = [
  { value: "free", label: "Free", note: "JARVIS asks before sending files or clipboard to Google." },
  { value: "paid", label: "Paid or credits", note: "Billing on, e.g. Google AI Pro's $10 monthly credit." },
];

export function ApiKeyForm() {
  const hasKey = useJarvis((s) => s.hasApiKey);
  const savedType = useJarvis((s) => s.keyType);
  const setKeyType = useJarvis((s) => s.setKeyType);
  const [value, setValue] = useState("");
  const [choice, setChoice] = useState<KeyType>(savedType);

  useEffect(() => setChoice(savedType), [savedType]);

  const key = value.trim();
  // A new key always needs saving; with a key already saved, the key type can change on its own.
  const canSave = key.length > 0 || (hasKey && choice !== savedType);

  return (
    <form
      className="space-y-2 rounded-lg border border-neutral-800 bg-neutral-950/60 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (!canSave) return;
        const payload: SettingsUpdatePayload = { key_type: choice };
        if (key) payload.gemini_api_key = key;
        core.send({ type: "settings_update", payload });
        setKeyType(choice);
        setValue("");
      }}
    >
      <div className="flex gap-2">
        <input
          type="password"
          autoComplete="off"
          aria-label="Gemini API key"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={hasKey ? "Gemini key saved in Windows Credential Manager" : "Paste your Gemini API key"}
          className="flex-1 rounded-md border border-neutral-800 bg-neutral-900 px-3 py-2 text-sm outline-none focus:border-cyan-400"
        />
        <button
          disabled={!canSave}
          className="rounded-md bg-cyan-500 px-3 py-2 text-sm font-medium text-neutral-950 hover:bg-cyan-400 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Save
        </button>
      </div>
      <p className="text-xs text-neutral-500">Get one free at aistudio.google.com → Get API key</p>
      <fieldset className="flex flex-wrap gap-x-6 gap-y-2">
        <legend className="sr-only">Key type</legend>
        {KEY_TYPES.map((t) => (
          <label key={t.value} className="flex max-w-xs cursor-pointer items-start gap-2 text-xs">
            <input
              type="radio"
              name="key-type"
              value={t.value}
              checked={choice === t.value}
              onChange={() => setChoice(t.value)}
              className="mt-0.5 accent-cyan-400"
            />
            <span>
              <span className="block font-medium text-neutral-200">{t.label}</span>
              <span className="block text-neutral-500">{t.note}</span>
            </span>
          </label>
        ))}
      </fieldset>
    </form>
  );
}
