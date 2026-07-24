// Top strip: scenario, in-world time, the player's own hp/coins, connection
// state, and a turn-in-progress indicator.

import type { PropValue } from "../net/protocol";
import type { AppState, Store } from "../state/store";

function num(value: PropValue | undefined): number | null {
  return typeof value === "number" ? value : null;
}

function fmtTime(iso: string | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function createStatusBar(store: Store): HTMLElement {
  const el = document.createElement("div");
  el.className = "status-bar";

  const left = document.createElement("div");
  left.className = "status-left";
  const right = document.createElement("div");
  right.className = "status-right";
  el.append(left, right);

  store.subscribe((s: AppState) => {
    const scene = s.scene;
    const parts: string[] = [];
    if (s.info) parts.push(`🎲 ${s.info.scenario}`);
    if (scene) parts.push(fmtTime(scene.game_time));
    if (scene) parts.push(`📍 ${scene.location.name}`);
    const hp = scene ? num(scene.player.props.hp) : null;
    const hpMax = scene ? num(scene.player.props.hp_max) : null;
    if (hp !== null) parts.push(`❤ ${hp}${hpMax !== null ? `/${hpMax}` : ""}`);
    const coins = scene ? num(scene.player.props.coins) : null;
    if (coins !== null) parts.push(`🪙 ${coins}`);
    left.textContent = parts.join("   ");

    const status = s.over
      ? "ended"
      : s.turnInProgress
        ? "resolving…"
        : s.status === "open"
          ? "ready"
          : s.status;
    right.textContent = status;
    right.className = `status-right status-${s.turnInProgress ? "busy" : s.status}`;
  });

  return el;
}
