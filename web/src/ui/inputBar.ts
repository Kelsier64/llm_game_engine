// Free-text intent entry. Whatever the player types is plain intent text — it
// re-enters the same submit_intent pipeline as everything else, no authority.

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

  store.subscribe((s) => {
    const disabled = s.turnInProgress || s.over;
    input.disabled = disabled;
    button.disabled = disabled;
    input.placeholder = s.over
      ? "The game has ended."
      : s.turnInProgress
        ? "Resolving…"
        : "What do you do?";
  });

  return form;
}
