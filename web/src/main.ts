// Entry point: a small start screen (pick a scenario / resume a save) that
// hands off to the game view. The game view wires the four moving parts —
// Store (state), GameConnection (WebSocket), GameApp (Pixi board), and the DOM
// panels — and connects.

import "./style.css";
import { GameConnection } from "./net/connection";
import type { CreateSessionResponse, SaveInfo, ScenarioInfo } from "./net/protocol";
import { GameApp } from "./render/app";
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

async function startScreen(): Promise<void> {
  root.replaceChildren();
  const card = document.createElement("div");
  card.className = "start-card";
  card.innerHTML = `<h1>LLM Game Engine</h1><p class="muted">Choose a world to enter.</p>`;

  const list = document.createElement("div");
  list.className = "start-list";
  card.appendChild(list);
  root.appendChild(card);

  let scenarios: ScenarioInfo[] = [];
  let saves: SaveInfo[] = [];
  try {
    [scenarios, saves] = await Promise.all([
      getJSON<ScenarioInfo[]>("/api/scenarios"),
      getJSON<SaveInfo[]>("/api/saves").catch(() => []),
    ]);
  } catch (err) {
    list.textContent = `Could not reach the server (${String(err)}). Is it running?`;
    return;
  }

  for (const s of scenarios) {
    const row = document.createElement("div");
    row.className = "start-row";
    const name = document.createElement("span");
    name.className = "start-name";
    name.textContent = s.name;
    const play = document.createElement("button");
    play.textContent = "New game";
    play.addEventListener("click", () => startGame(s.id, null));
    const save = document.createElement("button");
    save.className = "ghost";
    save.textContent = "New + save";
    save.addEventListener("click", () => startGame(s.id, s.id));
    row.append(name, play, save);
    list.appendChild(row);
  }

  if (saves.length > 0) {
    const sub = document.createElement("div");
    sub.className = "panel-title";
    sub.textContent = "Continue a saved game";
    list.appendChild(sub);
    for (const sv of saves) {
      const row = document.createElement("div");
      row.className = "start-row";
      const name = document.createElement("span");
      name.className = "start-name";
      name.textContent = `${sv.slot} — ${sv.events} events`;
      const cont = document.createElement("button");
      cont.textContent = "Continue";
      // The slot doubles as the scenario id for saves this client created.
      cont.addEventListener("click", () => startGame(sv.slot, sv.slot));
      row.append(name, cont);
      list.appendChild(row);
    }
  }
}

async function startGame(scenario: string, save: string | null): Promise<void> {
  let sessionId: string;
  try {
    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scenario, save }),
    });
    if (!res.ok) throw new Error(`${res.status}`);
    sessionId = ((await res.json()) as CreateSessionResponse).session_id;
  } catch (err) {
    alert(`Could not start the game: ${String(err)}`);
    return;
  }
  await gameView(sessionId);
}

async function gameView(sessionId: string): Promise<void> {
  root.replaceChildren();

  const layout = document.createElement("div");
  layout.className = "game";
  const board = document.createElement("div");
  board.className = "board";
  const panel = document.createElement("div");
  panel.className = "panel";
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
  });

  const hints = document.createElement("label");
  hints.className = "hints-toggle";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = true;
  box.addEventListener("change", () => {
    store.setHints(box.checked);
    conn.send({ type: "set_hints", on: box.checked });
  });
  hints.append(box, document.createTextNode(" hints"));

  const send = (m: Parameters<typeof conn.send>[0]) => conn.send(m);
  panel.append(
    createStatusBar(store),
    createLogPanel(store),
    createSuggestions(store, send),
    createInputBar(store, send),
    hints,
    createInventory(store),
  );

  // Game-over veil over the board.
  const overlay = document.createElement("div");
  overlay.className = "game-over hidden";
  const card = document.createElement("div");
  card.className = "go-card";
  const heading = document.createElement("h2");
  heading.textContent = "The journey ends.";
  const back = document.createElement("button");
  back.textContent = "Back to menu";
  back.addEventListener("click", () => {
    conn.close();
    gameApp.destroy();
    void startScreen();
  });
  card.append(heading, back);
  overlay.appendChild(card);
  board.appendChild(overlay);
  store.subscribe((s) => overlay.classList.toggle("hidden", !s.over));

  await gameApp.init(board);
  conn.connect();
}

void startScreen();
