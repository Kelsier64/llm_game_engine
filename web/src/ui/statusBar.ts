// Top strip: scenario, in-world time, place, the player's own hp/coins, and a
// connection/turn indicator. Each fact is its own chip, so a long location
// name truncates on its own instead of pushing hp and coins off the line.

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

function chip(className: string): HTMLElement {
  const el = document.createElement("span");
  el.className = `chip ${className}`;
  return el;
}

export function createStatusBar(store: Store): HTMLElement {
  const el = document.createElement("div");
  el.className = "status-bar";

  const scenario = chip("chip-scenario");
  const time = chip("chip-time");
  const place = chip("chip-place");
  const hp = chip("chip-hp");
  const hpText = document.createElement("span");
  const hpTrack = document.createElement("span");
  hpTrack.className = "hp-track";
  const hpFill = document.createElement("span");
  hpFill.className = "hp-fill";
  hpTrack.appendChild(hpFill);
  hp.append("❤", hpText, hpTrack);
  const coins = chip("chip-coins");
  const spacer = document.createElement("span");
  spacer.className = "status-spacer";
  const state = chip("chip-state");

  el.append(scenario, time, place, hp, coins, spacer, state);

  store.subscribe((s: AppState) => {
    const scene = s.scene;
    scenario.hidden = s.info === null;
    scenario.textContent = s.info ? `🎲 ${s.info.scenario}` : "";

    time.hidden = scene === null;
    time.textContent = scene ? fmtTime(scene.game_time) : "";

    place.hidden = scene === null;
    place.textContent = scene ? `📍 ${scene.location.name}` : "";

    const cur = scene ? num(scene.player.props.hp) : null;
    const max = scene ? num(scene.player.props.hp_max) : null;
    hp.hidden = cur === null;
    if (cur !== null) {
      hpText.textContent = max !== null ? `${cur}/${max}` : String(cur);
      const frac = max !== null && max > 0 ? Math.max(0, Math.min(1, cur / max)) : 1;
      hpFill.style.width = `${frac * 100}%`;
      hpTrack.hidden = max === null;
      hp.classList.toggle("hurt", frac <= 0.5 && frac > 0.25);
      hp.classList.toggle("critical", frac <= 0.25);
    }

    const money = scene ? num(scene.player.props.coins) : null;
    coins.hidden = money === null;
    coins.textContent = money === null ? "" : `🪙 ${money}`;

    const [text, tone] = s.over
      ? ["ended", "down"]
      : s.turnInProgress
        ? ["resolving…", "busy"]
        : s.status === "open"
          ? ["ready", "ready"]
          : [s.status, "down"];
    state.textContent = text;
    state.className = `chip chip-state state-${tone}`;
  });

  return el;
}
