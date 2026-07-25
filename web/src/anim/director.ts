// Turns the server's message stream into board animations. Events and
// snapshots run through a serial queue, so a turn's move/speak animations play
// out before the end-of-turn snapshot resyncs. A cross-location player move
// fades the board out; the ensuing (mid-turn) snapshot rebuilds the new room
// and fades back in.

import type { Effect, EngineEvent, EntityView, SceneSnapshot, ServerMessage, Tile } from "../net/protocol";
import type { Board } from "../render/scene";
import { AnimationQueue } from "./queue";

const RED = 0xe06b6b;
const GREEN = 0x77d087;

interface MoveEff { entity_id: string; location_id: string; tile: Tile }
interface SpeakEff { entity_id: string; utterance: string }
interface ModEff { entity_id: string; key: string; delta: number }
interface CreateEff { entity: EntityView }
interface DestroyEff { entity_id: string }

function fmtDelta(delta: number): string {
  const n = Math.round(delta);
  return n > 0 ? `+${n}` : `${n}`;
}

export class AnimationDirector {
  private readonly queue = new AnimationQueue();
  private playerId: string | null = null;
  private transitioning = false;

  constructor(private readonly board: Board) {}

  handle(message: ServerMessage): void {
    switch (message.type) {
      case "session_info":
        this.playerId = message.player_id;
        break;
      case "snapshot":
        this.queue.run(() => this.applySnapshot(message.scene));
        break;
      case "event":
        this.queue.run(() => this.playEvent(message.event));
        break;
    }
  }

  private async applySnapshot(scene: SceneSnapshot): Promise<void> {
    this.board.applySnapshot(scene);
    if (this.transitioning) {
      await this.board.fade(false);
      this.transitioning = false;
    }
  }

  private async playEvent(event: EngineEvent): Promise<void> {
    for (const eff of event.effects) {
      const stop = await this.playEffect(eff);
      if (stop) break;
    }
  }

  // Returns true to stop the rest of this event (a location transition began).
  private async playEffect(eff: Effect): Promise<boolean> {
    switch (eff.type) {
      case "move_to": {
        const e = eff as unknown as MoveEff;
        if (!this.board.isLocation(e.location_id)) {
          if (e.entity_id === this.playerId) {
            await this.board.fade(true);
            this.transitioning = true;
            return true;
          }
          await this.board.despawnToken(e.entity_id); // an NPC leaving the room
          return false;
        }
        await this.board.moveToken(e.entity_id, e.tile);
        return false;
      }
      case "speak": {
        const e = eff as unknown as SpeakEff;
        this.board.bubble(e.entity_id, e.utterance);
        return false;
      }
      case "create_entity": {
        const e = eff as unknown as CreateEff;
        // A player create_entity (only at genesis, not normally streamed) is
        // built correctly by the snapshot; don't spawn it as a plain NPC token.
        if (e.entity.id !== this.playerId) await this.board.spawnToken(e.entity);
        return false;
      }
      case "destroy": {
        const e = eff as unknown as DestroyEff;
        await this.board.despawnToken(e.entity_id);
        return false;
      }
      case "modify_num": {
        const e = eff as unknown as ModEff;
        // Only the player's own hp deltas reach the client (others are redacted
        // server-side), so a floating number here is always the player's.
        if (e.entity_id === this.playerId && e.key === "hp") {
          this.board.floatNumber(e.entity_id, fmtDelta(e.delta), e.delta < 0 ? RED : GREEN);
        }
        return false;
      }
      default:
        return false;
    }
  }
}
