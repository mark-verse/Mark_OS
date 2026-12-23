import { create } from "zustand";
import type { ApprovalRequestedPayload, AssistantState, ServerEvent } from "../lib/protocol";

export type KeyType = "free" | "paid";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
}

interface JarvisStore {
  connection: "connecting" | "connected" | "disconnected";
  assistantState: AssistantState;
  hasApiKey: boolean;
  keyType: KeyType;
  usageSummary: string | null;
  usageWarn: boolean;
  messages: ChatMessage[];
  notice: string | null;
  approvals: ApprovalRequestedPayload[];
  resolveApproval: (requestId: string) => void;
  setConnection: (c: JarvisStore["connection"]) => void;
  setKeyType: (k: KeyType) => void;
  addUserMessage: (text: string) => void;
  apply: (event: ServerEvent) => void;
}

export const useJarvis = create<JarvisStore>((set) => ({
  connection: "connecting",
  assistantState: "idle",
  hasApiKey: false,
  keyType: "free",
  usageSummary: null,
  usageWarn: false,
  messages: [],
  notice: null,
  approvals: [],
  resolveApproval: (requestId) =>
    set((s) => ({ approvals: s.approvals.filter((a) => a.request_id !== requestId) })),
  setConnection: (connection) => set({ connection }),
  setKeyType: (keyType) => set({ keyType }),
  addUserMessage: (text) =>
    set((s) => ({ messages: [...s.messages, { id: crypto.randomUUID(), role: "user", text }] })),
  apply: (event) =>
    set((s) => {
      switch (event.type) {
        case "auth_ok":
          return { hasApiKey: event.payload.has_api_key, keyType: event.payload.key_type ?? "free" };
        case "usage_updated":
          return {
            usageSummary: event.payload.summary,
            usageWarn: event.payload.warn ?? false,
            keyType: event.payload.key_type,
          };
        case "state_changed":
          // Leaving AWAITING_APPROVAL (answer, timeout or cancel) clears any open cards.
          return event.payload.state === "awaiting_approval" || event.payload.state === "acting"
            ? { assistantState: event.payload.state }
            : { assistantState: event.payload.state, approvals: [] };
        case "approval_requested":
          return { approvals: [...s.approvals, event.payload] };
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
