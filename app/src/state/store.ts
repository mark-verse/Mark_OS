import { create } from "zustand";
import type { AssistantState, ServerEvent } from "../lib/protocol";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
}

interface JarvisStore {
  connection: "connecting" | "connected" | "disconnected";
  assistantState: AssistantState;
  hasApiKey: boolean;
  messages: ChatMessage[];
  notice: string | null;
  setConnection: (c: JarvisStore["connection"]) => void;
  addUserMessage: (text: string) => void;
  apply: (event: ServerEvent) => void;
}

export const useJarvis = create<JarvisStore>((set) => ({
  connection: "connecting",
  assistantState: "idle",
  hasApiKey: false,
  messages: [],
  notice: null,
  setConnection: (connection) => set({ connection }),
  addUserMessage: (text) =>
    set((s) => ({ messages: [...s.messages, { id: crypto.randomUUID(), role: "user", text }] })),
  apply: (event) =>
    set((s) => {
      switch (event.type) {
        case "auth_ok":
          return { hasApiKey: event.payload.has_api_key };
        case "state_changed":
          return { assistantState: event.payload.state };
        case "assistant_delta": {
          const last = s.messages[s.messages.length - 1];
          if (last && last.id === event.payload.turn_id) {
            const updated = { ...last, text: last.text + event.payload.text };
            return { messages: [...s.messages.slice(0, -1), updated] };
          }
          return { messages: [...s.messages, { id: event.payload.turn_id, role: "assistant", text: event.payload.text }] };
        }
        case "notification":
          return {
            notice: `${event.payload.title}: ${event.payload.body}`,
            hasApiKey: event.payload.title === "API key saved" ? true : s.hasApiKey,
          };
        case "error":
          return { notice: event.payload.message };
        default:
          return {};
      }
    }),
}));
