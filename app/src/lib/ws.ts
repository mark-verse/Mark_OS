// WebSocket client for the core daemon (127.0.0.1 only). Auth: first message carries the token.
import type { ClientEvent, ServerEvent } from "./protocol";

export interface CoreConnection {
  host: string;
  port: number;
  token: string;
}

type Listener = (event: ServerEvent) => void;
type StatusListener = (status: "connecting" | "connected" | "disconnected") => void;

// Distributive Omit keeps the discriminated union intact.
type WithoutId<T> = T extends unknown ? Omit<T, "id"> : never;

const newId = () => crypto.randomUUID().replace(/-/g, "");

export async function discoverCore(): Promise<CoreConnection> {
  // Inside Tauri, Rust reads %LOCALAPPDATA%\Jarvis\session.json written by the core.
  if ("__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<CoreConnection>("core_connection");
  }
  // Browser dev mode: http://127.0.0.1:1420/?port=8765&token=...
  const params = new URLSearchParams(window.location.search);
  return { host: "127.0.0.1", port: Number(params.get("port") ?? 8765), token: params.get("token") ?? "" };
}

export class CoreClient {
  private socket: WebSocket | null = null;
  private listeners = new Set<Listener>();
  private statusListeners = new Set<StatusListener>();
  private retryMs = 500;
  private stopped = false;

  onEvent(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  onStatus(listener: StatusListener): () => void {
    this.statusListeners.add(listener);
    return () => this.statusListeners.delete(listener);
  }

  async start(): Promise<void> {
    this.stopped = false;
    this.emitStatus("connecting");
    let conn: CoreConnection;
    try {
      conn = await discoverCore();
    } catch {
      this.scheduleReconnect();
      return;
    }
    const socket = new WebSocket(`ws://${conn.host}:${conn.port}/ws`);
    this.socket = socket;
    socket.onopen = () => socket.send(JSON.stringify({ type: "auth", id: newId(), payload: { token: conn.token } }));
    socket.onmessage = (msg) => {
      const event = JSON.parse(String(msg.data)) as ServerEvent;
      if (event.type === "auth_ok") {
        this.retryMs = 500;
        this.emitStatus("connected");
      }
      this.listeners.forEach((l) => l(event));
    };
    socket.onclose = () => {
      this.emitStatus("disconnected");
      if (!this.stopped) this.scheduleReconnect();
    };
  }

  send(event: WithoutId<ClientEvent>): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ ...event, id: newId() }));
    }
  }

  stop(): void {
    this.stopped = true;
    this.socket?.close();
  }

  private scheduleReconnect(): void {
    // Core and UI survive each other's restarts: keep retrying with capped backoff.
    setTimeout(() => void this.start(), this.retryMs);
    this.retryMs = Math.min(this.retryMs * 2, 5000);
  }

  private emitStatus(status: "connecting" | "connected" | "disconnected"): void {
    this.statusListeners.forEach((l) => l(status));
  }
}

export const core = new CoreClient();
