// The app's single source of truth. Server messages fold into this state here
// and nowhere else; UI panels and the renderer subscribe and repaint. No
// framework — a Set of listeners is enough.

import type { ConnectionStatus } from "../net/connection";
import type { SceneSnapshot, ServerMessage } from "../net/protocol";

export type LogKind =
  | "narration"
  | "narration-fail"
  | "perception"
  | "system"
  | "intent"; // the player's own submitted text, echoed back

export interface LogEntry {
  kind: LogKind;
  text: string;
}

export interface SessionInfo {
  session_id: string;
  scenario: string;
  player_id: string;
  debug: boolean;
}

export interface AppState {
  info: SessionInfo | null;
  scene: SceneSnapshot | null;
  log: LogEntry[];
  suggestions: string[];
  turnInProgress: boolean;
  over: boolean;
  status: ConnectionStatus;
  hints: boolean;
}

type Listener = (state: AppState) => void;

const MAX_LOG = 500;

export class Store {
  private state: AppState = {
    info: null,
    scene: null,
    log: [],
    suggestions: [],
    turnInProgress: false,
    over: false,
    status: "connecting",
    hints: true,
  };
  private listeners = new Set<Listener>();

  get(): AppState {
    return this.state;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.state);
    return () => this.listeners.delete(listener);
  }

  private set(patch: Partial<AppState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener(this.state);
  }

  private append(...entries: LogEntry[]): void {
    const log = [...this.state.log, ...entries];
    this.set({ log: log.length > MAX_LOG ? log.slice(-MAX_LOG) : log });
  }

  setStatus(status: ConnectionStatus): void {
    this.set({ status });
  }

  setHints(on: boolean): void {
    this.set({ hints: on });
  }

  // Fold one server message into state. Returns nothing; subscribers repaint.
  handle(message: ServerMessage): void {
    switch (message.type) {
      case "session_info":
        // First frame of every (re)connect — a fresh authoritative resync. The
        // server replays the scrollback right after, so reset the accumulating
        // log (else it doubles on each reconnect) and the transient turn state
        // (else a socket drop mid-turn leaves input stuck disabled, since
        // turn_ended isn't part of the replayed history).
        this.set({
          info: {
            session_id: message.session_id,
            scenario: message.scenario,
            player_id: message.player_id,
            debug: message.debug,
          },
          log: [],
          suggestions: [],
          turnInProgress: false,
          over: false,
        });
        break;
      case "snapshot":
        this.set({ scene: message.scene, over: message.scene.over });
        break;
      case "turn_started":
        this.set({ turnInProgress: true });
        this.append({ kind: "intent", text: `▸ ${message.intent}` });
        break;
      case "narration":
        this.append({
          kind: message.ok ? "narration" : "narration-fail",
          text: message.text,
        });
        break;
      case "perception":
        if (message.lines.length > 0) {
          this.append(
            ...message.lines.map((text): LogEntry => ({ kind: "perception", text })),
          );
        }
        break;
      case "suggestions":
        this.set({ suggestions: message.options });
        break;
      case "game_over":
        this.set({ over: true, turnInProgress: false });
        this.append({ kind: "system", text: message.text });
        break;
      case "turn_ended":
        this.set({ turnInProgress: false });
        break;
      case "error":
        // busy/session_over/etc. are transient UX signals, surfaced quietly.
        this.append({ kind: "system", text: `(${message.code})` });
        break;
      case "event":
        // Phase B repaints from snapshots; event animation arrives in Phase C.
        break;
    }
  }
}
