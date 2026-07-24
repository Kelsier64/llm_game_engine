// The narration / perception / system scrollback. This text log is the heart
// of the game — the 2D board is context around it.

import type { AppState, LogEntry, Store } from "../state/store";

function entryEl(entry: LogEntry): HTMLElement {
  const div = document.createElement("div");
  div.className = `log-entry log-${entry.kind}`;
  div.textContent = entry.text;
  return div;
}

export function createLogPanel(store: Store): HTMLElement {
  const el = document.createElement("div");
  el.className = "log-panel";
  let lastLog: LogEntry[] | null = null;
  store.subscribe((s: AppState) => {
    if (s.log === lastLog) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    lastLog = s.log;
    el.replaceChildren(...s.log.map(entryEl));
    if (nearBottom) el.scrollTop = el.scrollHeight;
  });
  return el;
}
