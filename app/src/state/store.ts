import { create } from "zustand";
import type {
  ActivityEntry,
  ApprovalRequestedPayload,
  AssistantState,
  PermissionRule,
  PlanStep,
  ServerEvent,
  ToolFinishedPayload,
} from "../lib/protocol";

export type KeyType = "free" | "paid";

export interface ChatMessage {
  kind: "message";
  id: string;
  role: "user" | "assistant" | "system";
  text: string;
}

export type ToolStatus = "running" | ToolFinishedPayload["status"];

export interface ToolActivity {
  kind: "tool";
  id: string; // the tool call id shown in the UI
  tool: string;
  args: Record<string, unknown>;
  riskTier: number;
  status: ToolStatus;
  summary: string;
  undoable: boolean;
  auditId: string | null;
  undo: "none" | "sent" | "done" | "failed";
}

export interface PlanChecklist {
  kind: "plan";
  id: string; // the turn id: one checklist per request, updated in place
  steps: PlanStep[];
}

export type FeedItem = ChatMessage | ToolActivity | PlanChecklist;

const BUSY_STATES: AssistantState[] = ["thinking", "acting", "awaiting_approval", "speaking", "transcribing"];
export const isBusy = (state: AssistantState) => BUSY_STATES.includes(state);

interface JarvisStore {
  connection: "connecting" | "connected" | "disconnected";
  assistantState: AssistantState;
  hasApiKey: boolean;
  keyType: KeyType;
  usageSummary: string | null;
  usageWarn: boolean;
  feed: FeedItem[];
  notice: string | null;
  approvals: ApprovalRequestedPayload[];
  activity: ActivityEntry[];
  rules: PermissionRule[];
  undoneIds: string[]; // activity entries undone in this window (until the next activity list arrives)
  resolveApproval: (requestId: string) => void;
  markUndoSent: (toolId: string) => void;
  setConnection: (c: JarvisStore["connection"]) => void;
  setKeyType: (k: KeyType) => void;
  addUserMessage: (text: string) => void;
  apply: (event: ServerEvent) => void;
}

const replaceItem = (feed: FeedItem[], id: string, kind: FeedItem["kind"], update: (item: FeedItem) => FeedItem) =>
  feed.map((item) => (item.id === id && item.kind === kind ? update(item) : item));

export const useJarvis = create<JarvisStore>((set) => ({
  connection: "connecting",
  assistantState: "idle",
  hasApiKey: false,
  keyType: "free",
  usageSummary: null,
  usageWarn: false,
  feed: [],
  notice: null,
  approvals: [],
  activity: [],
  rules: [],
  undoneIds: [],
  resolveApproval: (requestId) =>
    set((s) => ({ approvals: s.approvals.filter((a) => a.request_id !== requestId) })),
  markUndoSent: (toolId) =>
    set((s) => ({
      feed: replaceItem(s.feed, toolId, "tool", (item) => ({ ...(item as ToolActivity), undo: "sent" })),
    })),
  setConnection: (connection) => set({ connection }),
  setKeyType: (keyType) => set({ keyType }),
  addUserMessage: (text) =>
    set((s) => ({ feed: [...s.feed, { kind: "message", id: crypto.randomUUID(), role: "user", text }] })),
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
        case "state_changed": {
          const state = event.payload.state;
          if (state === "awaiting_approval" || state === "acting") return { assistantState: state };
          // Leaving a turn (answer, timeout or cancel) clears open cards; a stopped turn stops its tool cards.
          const feed =
            state === "cancelled" || state === "error"
              ? s.feed.map((item) =>
                  item.kind === "tool" && item.status === "running"
                    ? { ...item, status: "cancelled" as const, summary: "Stopped." }
                    : item,
                )
              : s.feed;
          return { assistantState: state, approvals: [], feed };
        }
        case "approval_requested":
          return { approvals: [...s.approvals, event.payload] };
        case "tool_started":
          return {
            feed: [
              ...s.feed,
              {
                kind: "tool",
                id: event.payload.tool_call_id,
                tool: event.payload.tool,
                args: event.payload.args,
                riskTier: event.payload.risk_tier,
                status: "running",
                summary: "",
                undoable: false,
                auditId: null,
                undo: "none",
              },
            ],
          };
        case "tool_finished": {
          const p = event.payload;
          return {
            feed: replaceItem(s.feed, p.tool_call_id, "tool", (item) => ({
              ...(item as ToolActivity),
              status: p.status,
              summary: p.summary,
              undoable: p.undoable ?? false,
              auditId: p.audit_id ?? null,
            })),
          };
        }
        case "plan_updated": {
          const { turn_id, steps } = event.payload;
          const exists = s.feed.some((item) => item.kind === "plan" && item.id === turn_id);
          return {
            feed: exists
              ? replaceItem(s.feed, turn_id, "plan", (item) => ({ ...(item as PlanChecklist), steps }))
              : [...s.feed, { kind: "plan", id: turn_id, steps }],
          };
        }
        case "assistant_delta": {
          const last = s.feed[s.feed.length - 1];
          if (last && last.kind === "message" && last.id === event.payload.turn_id) {
            const updated = { ...last, text: last.text + event.payload.text };
            return { feed: [...s.feed.slice(0, -1), updated] };
          }
          return {
            feed: [...s.feed, { kind: "message", id: event.payload.turn_id, role: "assistant", text: event.payload.text }],
          };
        }
        case "activity_list":
          return { activity: event.payload.entries, undoneIds: [] };
        case "permissions_list":
          return { rules: event.payload.rules };
        case "undo_done": {
          const id = event.payload.tool_call_id;
          if (!id) return {};
          const result: ToolActivity["undo"] = event.payload.failed.length > 0 ? "failed" : "done";
          return {
            feed: s.feed.map((item) =>
              item.kind === "tool" && item.auditId === id ? { ...item, undo: result } : item,
            ),
            undoneIds: event.payload.failed.length > 0 ? s.undoneIds : [...s.undoneIds, id],
          };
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
