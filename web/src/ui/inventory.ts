// The player's own carried items, from the snapshot's dedicated inventory
// field (never inferred from the map).

import type { EntityView, SceneSnapshot } from "../net/protocol";
import type { Store } from "../state/store";

function itemRow(item: EntityView): HTMLElement {
  const row = document.createElement("div");
  row.className = "inv-item";
  const name = document.createElement("span");
  name.className = "inv-name";
  name.textContent = item.name;
  row.appendChild(name);
  if (item.contents && item.contents.length > 0) {
    const sub = document.createElement("span");
    sub.className = "inv-sub";
    sub.textContent = ` (${item.contents.map((c) => c.name).join(", ")})`;
    row.appendChild(sub);
  }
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
