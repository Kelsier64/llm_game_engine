// The player's own carried items, from the snapshot's dedicated inventory
// field (never inferred from the map). Each row carries the same colour the
// item's token has on the board, so "the gold thing by the door" and the line
// in this list are visibly the same object.

import type { EntityView, SceneSnapshot } from "../net/protocol";
import { resolveToken } from "../render/spriteMap";
import type { Store } from "../state/store";

function hex(color: number): string {
  return `#${color.toString(16).padStart(6, "0")}`;
}

function itemRow(item: EntityView): HTMLElement {
  const row = document.createElement("div");
  row.className = "inv-item";

  const dot = document.createElement("span");
  dot.className = "inv-dot";
  const style = resolveToken({
    kind: item.kind,
    tags: item.tags,
    name: item.name,
    props: item.props,
  });
  dot.style.background = hex(style.color);
  if (style.shape === "circle") dot.style.borderRadius = "50%";
  row.appendChild(dot);

  const name = document.createElement("span");
  name.className = "inv-name";
  name.textContent = item.name;
  row.appendChild(name);

  if (item.contents && item.contents.length > 0) {
    const sub = document.createElement("span");
    sub.className = "inv-sub";
    sub.textContent = `(${item.contents.map((c) => c.name).join(", ")})`;
    row.appendChild(sub);
  }
  // Descriptions and novel prop meanings ("wet", "cursed") would otherwise be
  // carried in the snapshot and never shown anywhere.
  const notes = [item.description, ...Object.values(item.prop_meta)].filter(Boolean);
  if (notes.length > 0) row.title = notes.join(" · ");
  return row;
}

export function createInventory(store: Store): HTMLElement {
  const el = document.createElement("div");
  el.className = "inventory";
  let lastScene: SceneSnapshot | null = null;

  store.subscribe((s) => {
    if (s.scene === lastScene) return;
    lastScene = s.scene;
    const items = s.scene?.inventory ?? [];
    const title = document.createElement("div");
    title.className = "panel-title";
    title.textContent = `Carrying (${items.length})`;
    if (items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "inv-empty";
      empty.textContent = "nothing";
      el.replaceChildren(title, empty);
    } else {
      el.replaceChildren(title, ...items.map(itemRow));
    }
  });

  return el;
}
