import { useEffect, useRef, useState } from "react";
import { useJarvis } from "../state/store";
import { core } from "../lib/ws";

export function CommandBar({ onSent }: { onSent?: () => void }) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const addUserMessage = useJarvis((s) => s.addUserMessage);

  useEffect(() => inputRef.current?.focus(), []);

  return (
    <form
      className="flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!text.trim()) return;
        addUserMessage(text);
        core.send({ type: "user_text", payload: { text, voice_mode: false } });
        setText("");
        onSent?.();
      }}
    >
      <input
        ref={inputRef}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") core.send({ type: "cancel", payload: {} });
        }}
        placeholder="Ask Jarvis anything…  (Esc cancels)"
        className="flex-1 rounded-xl border border-neutral-800 bg-neutral-900/80 px-4 py-3 outline-none focus:border-cyan-400"
      />
    </form>
  );
}
