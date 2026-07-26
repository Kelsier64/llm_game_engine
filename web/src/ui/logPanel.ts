// The narration / perception / system scrollback. This text log is the heart
// of the game — the 2D board is context around it.
//
// Perception lines arrive pre-composed by the server in two shapes: a stamped
// observation ("[06-12 19:01] Gorm steps back…") and a line of dialogue
// ('Gorm said: "…"'). Both are split here for typography only — the text is
// never rewritten, just laid out.

import type { AppState, LogEntry, Store } from "../state/store";

const STAMP = /^\[(\d{2}-\d{2} \d{2}:\d{2})\]\s*(.*)$/s;
const SPEECH = /^(.{1,60}?) said: "([\s\S]*)"$/;

function span(className: string, text: string): HTMLElement {
  const el = document.createElement("span");
  el.className = className;
  el.textContent = text;
  return el;
}

function entryEl(entry: LogEntry): HTMLElement {
  let text = entry.text;
  let stamp: string | null = null;
  if (entry.kind === "perception") {
    const stamped = STAMP.exec(text);
    if (stamped) {
      stamp = stamped[1];
      text = stamped[2];
    }
  }
  const said = entry.kind === "perception" ? SPEECH.exec(text) : null;

  const div = document.createElement("div");
  div.className = `log-entry log-${said ? "speech" : entry.kind}`;
  if (stamp !== null) div.appendChild(span("stamp", stamp));
  if (said) {
    div.appendChild(span("speaker", said[1]));
    div.appendChild(span("utterance", `“${said[2]}”`));
  } else {
    div.appendChild(document.createTextNode(text));
  }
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
