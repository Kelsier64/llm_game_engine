// Entry point: a small start screen (pick a scenario / resume a save) that
// hands off to the game view. The game view wires the four moving parts —
// Store (state), GameConnection (WebSocket), GameApp (Pixi board), and the DOM
// panels — and connects.

import "./style.css";
import { GameConnection } from "./net/connection";
import type { CreateSessionResponse, PropValue, SaveInfo, ScenarioInfo } from "./net/protocol";
import { GameApp } from "./render/app";
import type { Inspectable } from "./render/scene";
import { Store } from "./state/store";
import { createInputBar } from "./ui/inputBar";
import { createInventory } from "./ui/inventory";
import { createLogPanel } from "./ui/logPanel";
import { createStatusBar } from "./ui/statusBar";
import { createSuggestions } from "./ui/suggestions";

const root = document.getElementById("app")!;

async function getJSON<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url} → ${res.status}`);
  return (await res.json()) as T;
}

function el(tag: string, className?: string, text?: string): HTMLElement {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function startScreen(problem?: string): Promise<void> {
  root.replaceChildren();
  const card = el("div", "start-card");
  card.append(
    el("h1", undefined, "LLM Game Engine"),
    el("p", "start-sub", "Choose a world to enter."),
  );

  const list = el("div", "start-list");
  card.appendChild(list);
  const error = el("div", "start-error");
  error.hidden = true;
  card.appendChild(error);
  root.appendChild(card);

  const fail = (message: string) => {
    error.textContent = message;
    error.hidden = false;
  };
  if (problem) fail(problem);

  let scenarios: ScenarioInfo[] = [];
  let saves: SaveInfo[] = [];
  try {
    [scenarios, saves] = await Promise.all([
      getJSON<ScenarioInfo[]>("/api/scenarios"),
      getJSON<SaveInfo[]>("/api/saves").catch(() => []),
    ]);
  } catch (err) {
    fail(`Could not reach the server (${String(err)}). Is it running?`);
    return;
  }

  for (const s of scenarios) {
    const row = el("div", "start-row");
    const name = el("div", "start-name");
    name.appendChild(el("span", "start-title", s.name));
    // Most scenarios name themselves after their file; only show the id when
    // it actually tells the player something new.
    if (s.id !== s.name) name.appendChild(el("span", "start-meta", s.id));
    const play = el("button", undefined, "New game");
    play.addEventListener("click", () => void startGame(s.id, null, fail));
    const save = el("button", "ghost", "New + save");
    save.addEventListener("click", () => void startGame(s.id, s.id, fail));
    row.append(name, play, save);
    list.appendChild(row);
  }

  if (saves.length > 0) {
    list.appendChild(el("div", "panel-title", "Continue a saved game"));
    for (const sv of saves) {
      // A save with no recorded scenario predates `SaveFile.bind_scenario` and
      // can't be replayed against anything in particular — list it, but don't
      // offer a Continue that could only fail.
      const resumable = sv.scenario !== "";
      const row = el("div", `start-row${resumable ? "" : " disabled"}`);
      const name = el("div", "start-name");
      name.append(
        el("span", "start-title", sv.slot),
        el(
          "span",
          "start-meta",
          resumable
            ? `${sv.scenario} · ${sv.events} events`
            : `${sv.events} events · scenario unknown`,
        ),
      );
      const cont = el("button", undefined, "Continue") as HTMLButtonElement;
      cont.disabled = !resumable;
      cont.title = resumable ? "" : "This save doesn't record which scenario it belongs to.";
      cont.addEventListener("click", () => void startGame(sv.scenario, sv.slot, fail));
      row.append(name, cont);
      list.appendChild(row);
    }
  }
}

async function startGame(
  scenario: string,
  save: string | null,
  fail: (message: string) => void,
): Promise<void> {
  let sessionId: string;
  try {
    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario, save }),
    });
    if (!res.ok) {
      const detail = await res
        .json()
        .then((body: { detail?: string }) => body.detail)
        .catch(() => null);
      throw new Error(detail ?? `server said ${res.status}`);
    }
    sessionId = ((await res.json()) as CreateSessionResponse).session_id;
  } catch (err) {
    fail(`Could not start the game: ${err instanceof Error ? err.message : String(err)}`);
    return;
  }
  await gameView(sessionId);
}

// The session id lives in the URL hash so a refresh rejoins the running game
// (the server keeps the session and replays its scrollback) instead of
// dropping the player back to the menu.
function sessionFromHash(): string | null {
  const m = /^#session=([A-Za-z0-9]+)$/.exec(location.hash);
  return m ? m[1] : null;
}

function fmtProp(value: PropValue): string {
  // Numbers cross the wire as floats and land as JS numbers, so 30.0 already
  // prints as "30" — matching the text view's fmt_prop_value.
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}

/** A read-only card describing whatever token was last clicked. */
function createInspector(): { el: HTMLElement; show: (what: Inspectable) => void } {
  const card = el("div", "inspector hidden");
  const head = el("div", "inspector-head");
  const name = el("div", "inspector-name");
  const close = el("button", "inspector-close", "×");
  close.setAttribute("aria-label", "close");
  close.addEventListener("click", () => card.classList.add("hidden"));
  head.append(name, close);
  const desc = el("div", "inspector-desc");
  const props = el("div", "inspector-props");
  card.append(head, desc, props);

  return {
    el: card,
    show(what) {
      name.textContent = what.name;
      desc.textContent = what.description;
      desc.hidden = what.description === "";
      props.replaceChildren(
        ...Object.entries(what.props).map(([key, value]) => {
          const chip = el("span", "prop-chip");
          chip.append(el("b", undefined, key), document.createTextNode(` ${fmtProp(value)}`));
          // A novel prop carries its meaning in prop_meta; without it, an
          // emergent "cursed: true" is just a word.
          const meta = what.propMeta[key];
          if (meta) chip.title = meta;
          return chip;
        }),
      );
      card.classList.remove("hidden");
    },
  };
}

async function gameView(sessionId: string): Promise<void> {
  location.hash = `session=${sessionId}`;
  root.replaceChildren();

  const layout = el("div", "game");
  const board = el("div", "board");
  const panel = el("div", "panel");
  layout.append(board, panel);
  root.appendChild(layout);

  const store = new Store();
  const gameApp = new GameApp();
  // Every message feeds both the UI store (log/suggestions/status) and the
  // board (event animation + authoritative snapshots).
  const conn = new GameConnection(sessionId, {
    onMessage: (m) => {
      store.handle(m);
      gameApp.handle(m);
    },
    onStatus: (st) => store.setStatus(st),
    onGone: () => {
      // The session vanished (server restarted): drop the stale deep link and
      // return to the menu rather than retrying forever on a blank board.
      gameApp.destroy();
      location.hash = "";
      void startScreen("That game is no longer running on the server.");
    },
  });

  const hints = el("label", "hints-toggle");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = true;
  box.addEventListener("change", () => {
    store.setHints(box.checked);
    conn.send({ type: "set_hints", on: box.checked });
  });
  hints.append(box, document.createTextNode("hints"));
  const tray = el("div", "tray");
  tray.append(hints, el("span", "tray-hint", "1–4 picks a suggestion · click a token to inspect"));

  const send = (m: Parameters<typeof conn.send>[0]) => conn.send(m);
  panel.append(
    createStatusBar(store),
    createLogPanel(store),
    createSuggestions(store, send),
    createInputBar(store, send),
    tray,
    createInventory(store),
  );

  // Room name + description over the board — scenario prose the client used to
  // drop on the floor.
  const header = el("div", "board-header");
  const title = el("div", "board-title");
  const desc = el("div", "board-desc");
  header.append(title, desc);
  board.appendChild(header);

  const inspector = createInspector();
  board.appendChild(inspector.el);
  gameApp.onSelect = (what) => inspector.show(what);

  // Game-over veil over the board.
  const overlay = el("div", "game-over hidden");
  const card = el("div", "go-card");
  const heading = el("h2", undefined, "The journey ends.");
  const back = el("button", undefined, "Back to menu");
  back.addEventListener("click", () => {
    conn.close();
    gameApp.destroy();
    location.hash = "";
    void startScreen();
  });
  card.append(heading, back);
  overlay.appendChild(card);
  board.appendChild(overlay);

  let shownLocation: string | null = null;
  store.subscribe((s) => {
    overlay.classList.toggle("hidden", !s.over);
    if (s.scene && s.scene.location.id !== shownLocation) {
      shownLocation = s.scene.location.id;
      title.textContent = s.scene.location.name;
      desc.textContent = s.scene.location.description;
      inspector.el.classList.add("hidden"); // stale: that entity is a room away
    }
  });

  await gameApp.init(board);
  conn.connect();
}

async function boot(): Promise<void> {
  const resumed = sessionFromHash();
  if (resumed) {
    // A refresh (or a bookmarked game): the server still holds the session and
    // replays its scrollback on connect, so play continues where it left off.
    await gameView(resumed);
    return;
  }
  await startScreen();
}

void boot();
