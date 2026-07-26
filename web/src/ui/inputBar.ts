// Free-text intent entry. Whatever the player types is plain intent text — it
// re-enters the same submit_intent pipeline as everything else, no authority.
// The 1–4 shortcuts pick a suggestion, which is the same thing again: the
// menu's text, submitted verbatim.

import type { ClientMessage } from "../net/protocol";
import type { Store } from "../state/store";

export function createInputBar(
  store: Store,
  send: (message: ClientMessage) => void,
): HTMLElement {
  const form = document.createElement("form");
  form.className = "input-bar";

  const input = document.createElement("input");
  input.type = "text";
  input.placeholder = "What do you do?";
  input.autocomplete = "off";
  input.spellcheck = false;

  const button = document.createElement("button");
  button.type = "submit";
  button.textContent = "Act";

  form.append(input, button);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    send({ type: "intent", text });
    input.value = "";
  });

  // A number key picks that suggestion — but only with the box empty, so
  // typing "2 coins for the ale" is never hijacked.
  input.addEventListener("keydown", (event) => {
    if (input.value !== "" || event.ctrlKey || event.metaKey || event.altKey) return;
    const n = Number(event.key);
    if (!Number.isInteger(n) || n < 1) return;
    const s = store.get();
    const text = s.suggestions[n - 1];
    if (!text || s.turnInProgress || s.over) return;
    event.preventDefault();
    send({ type: "intent", text });
  });

  store.subscribe((s) => {
    const disabled = s.turnInProgress || s.over;
    input.disabled = disabled;
    button.disabled = disabled;
    input.placeholder = s.over
      ? "The game has ended."
      : s.turnInProgress
        ? "Resolving…"
        : "What do you do?";
    // Focus returns to the box the moment the turn resolves, so play stays on
    // the keyboard without a click between every action.
    if (!disabled && document.activeElement === document.body) input.focus();
  });

  return form;
}
