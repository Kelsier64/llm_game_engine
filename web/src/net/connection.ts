// WebSocket client. Owns the socket lifecycle, buffers sends until the socket
// opens, and auto-reconnects with backoff. On reconnect the server replays the
// scrollback and a fresh snapshot, so the client needs no resync logic of its
// own — it just keeps feeding frames to the handler.

import type { ClientMessage, ServerMessage } from "./protocol";
import { parseServerMessage } from "./protocol";

export type ConnectionStatus = "connecting" | "open" | "reconnecting" | "closed";

export interface ConnectionHandlers {
  onMessage: (message: ServerMessage) => void;
  onStatus?: (status: ConnectionStatus) => void;
  /** The session no longer exists server-side (e.g. after a restart). */
  onGone?: () => void;
}

const MAX_BACKOFF_MS = 8000;
// Server's close code for an unknown session id — retrying can never succeed.
const CLOSE_UNKNOWN_SESSION = 4404;

export class GameConnection {
  private ws: WebSocket | null = null;
  private outbox: string[] = [];
  private backoff = 500;
  private closedByUser = false;
  private hasConnected = false;

  constructor(
    private readonly sessionId: string,
    private readonly handlers: ConnectionHandlers,
  ) {}

  connect(): void {
    this.closedByUser = false;
    this.open();
  }

  private url(): string {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    // Relative to the current host so the Vite dev proxy (and the prod static
    // mount) both route /ws to the backend.
    return `${proto}//${location.host}/ws/${this.sessionId}`;
  }

  private open(): void {
    this.handlers.onStatus?.(this.hasConnected ? "reconnecting" : "connecting");
    const ws = new WebSocket(this.url());
    this.ws = ws;

    ws.onopen = () => {
      this.hasConnected = true;
      this.backoff = 500;
      this.handlers.onStatus?.("open");
      for (const text of this.outbox) ws.send(text);
      this.outbox = [];
    };

    ws.onmessage = (ev: MessageEvent) => {
      this.handlers.onMessage(parseServerMessage(ev.data as string));
    };

    ws.onclose = (ev: CloseEvent) => {
      this.ws = null;
      if (this.closedByUser) {
        this.handlers.onStatus?.("closed");
        return;
      }
      if (ev.code === CLOSE_UNKNOWN_SESSION) {
        // Stale deep link / restarted server: no amount of retrying helps.
        this.closedByUser = true;
        this.handlers.onStatus?.("closed");
        this.handlers.onGone?.();
        return;
      }
      this.handlers.onStatus?.("reconnecting");
      window.setTimeout(() => this.open(), this.backoff);
      this.backoff = Math.min(this.backoff * 2, MAX_BACKOFF_MS);
    };

    ws.onerror = () => {
      // A failed connect fires onerror then onclose; let onclose drive retry.
      ws.close();
    };
  }

  send(message: ClientMessage): void {
    const text = JSON.stringify(message);
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(text);
    } else {
      this.outbox.push(text);
    }
  }

  close(): void {
    this.closedByUser = true;
    this.ws?.close();
    this.ws = null;
  }
}
