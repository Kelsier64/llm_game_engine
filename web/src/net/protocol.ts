// TypeScript mirror of src/engine/io/web/protocol.py. Hand-kept in sync — it's
// small and changes rarely. The server serializes pydantic models to exactly
// these shapes; JSON tuples arrive as [x, y] arrays.

export type Tile = [number, number];
export type PropValue = string | number | boolean;

export interface LandmarkView {
  name: string;
  description: string;
  anchor: Tile;
  sprite: string | null;
}

export interface ExitView {
  name: string;
  to_location: string;
  to_name: string;
  position: Tile;
  arrival: Tile;
}

export interface LocationView {
  id: string;
  name: string;
  description: string;
  width: number;
  height: number;
  blocked: Tile[];
  theme: string | null;
}

export interface EntityView {
  id: string;
  kind: string;
  name: string;
  description: string;
  tags: string[];
  tile: Tile | null;
  props: Record<string, PropValue>;
  prop_meta: Record<string, string>;
  contents: EntityView[] | null;
}

export interface PlayerView {
  id: string;
  name: string;
  description: string;
  tile: Tile | null;
  props: Record<string, PropValue>;
  prop_meta: Record<string, string>;
}

export interface SceneSnapshot {
  game_time: string;
  location: LocationView;
  landmarks: LandmarkView[];
  exits: ExitView[];
  entities: EntityView[];
  inventory: EntityView[];
  player: PlayerView;
  over: boolean;
}

// The engine's own Event, streamed verbatim. Effects are a discriminated union
// on `type`; Phase B ignores them and repaints from snapshots, so they stay
// loosely typed here and get refined when animation lands (Phase C).
export interface Effect {
  type: string;
  [key: string]: unknown;
}

export interface EngineEvent {
  seq: number;
  game_time: string;
  actor_id: string;
  effects: Effect[];
  intent: string;
  note: string;
  location_id: string | null;
}

// ----------------------------------------------------------- server → client

export type ServerMessage =
  | { type: "session_info"; session_id: string; scenario: string; player_id: string; debug: boolean }
  | { type: "snapshot"; scene: SceneSnapshot }
  | { type: "turn_started"; intent: string }
  | { type: "event"; event: EngineEvent }
  | { type: "narration"; text: string; ok: boolean }
  | { type: "perception"; lines: string[] }
  | { type: "suggestions"; options: string[] }
  | { type: "game_over"; text: string }
  | { type: "turn_ended" }
  | { type: "error"; code: string; message: string };

export type ServerMessageType = ServerMessage["type"];

// ----------------------------------------------------------- client → server

export type ClientMessage =
  | { type: "intent"; text: string }
  | { type: "look" }
  | { type: "set_hints"; on: boolean }
  | { type: "debug_set_prop"; entity_id: string; key: string; value: PropValue };

// ---------------------------------------------------------------- REST shapes

export interface ScenarioInfo {
  id: string;
  name: string;
}

export interface SaveInfo {
  slot: string;
  scenario: string;
  events: number;
}

export interface CreateSessionResponse {
  session_id: string;
}

export function parseServerMessage(raw: string): ServerMessage {
  // The server is the sole author of these frames; a bad frame is a bug, not
  // untrusted input, so a thrown SyntaxError surfacing in the console is fine.
  return JSON.parse(raw) as ServerMessage;
}
