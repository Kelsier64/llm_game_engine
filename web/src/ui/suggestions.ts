// The per-turn action menu. A pick is just its intent text fed back through
// submit_intent — the buttons are a convenience, never required and carrying
// no authority the keyboard doesn't.

import type { ClientMessage } from "../net/protocol";
import type { Store } from "../state/store";

export function createSuggestions(
  store: Store,
  send: (message: ClientMessage) => void,
): HTMLElement {
  const el = document.createElement("div");
  el.className = "suggestions";
  let last: string[] | null = null;

  store.subscribe((s) => {
    if (s.suggestions !== last) {
      last = s.suggestions;
      el.replaceChildren(
        ...s.suggestions.map((text) => {
          const b = document.createElement("button");
          b.className = "suggestion";
          b.textContent = text;
          b.addEventListener("click", () => send({ type: "intent", text }));
          return b;
        }),
      );
    }
    const disabled = s.turnInProgress || s.over;
    for (const child of Array.from(el.children)) {
      (child as HTMLButtonElement).disabled = disabled;
    }
  });

  return el;
}
