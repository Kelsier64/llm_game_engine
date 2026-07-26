# Web frontend (2D browser client)

A PixiJS + TypeScript client for the LLM game engine. It talks to the backend
in `engine.io.web` over one WebSocket per game, rendering the current location
as a tile grid with entity tokens beside the narration log (the text game is
still the heart; the board is context around it).

Rendering is **procedural** — coloured tiles and lettered tokens drawn with
PixiJS `Graphics` — so no image assets are needed to build or play. A pixel-art
tileset is an optional drop-in (see `public/assets/ATTRIBUTION.md`).

## Prerequisites

- **Node.js 18+** and npm (not required for the Python engine or its tests —
  only for building this client).

## Run it

1. Start the backend (needs Azure creds in `.env`, same as the CLI):

   ```bash
   uv run --extra web python -m engine.io.web        # → http://127.0.0.1:8000
   ```

2. **Dev mode** (hot reload; Vite proxies `/api` and `/ws` to the backend):

   ```bash
   cd web && npm install && npm run dev              # → http://127.0.0.1:5173
   ```

   **Or build for production** and let FastAPI serve it:

   ```bash
   cd web && npm install && npm run build            # → web/dist/
   ```

   Then open http://127.0.0.1:8000 — the backend serves `web/dist` when present
   (otherwise it shows a short "build me" placeholder).

## Tests

```bash
cd web && npm test        # vitest: spriteMap resolution, camera math, protocol parsing
```

## Layout

- `src/net/` — `protocol.ts` (TS mirror of `engine/io/web/protocol.py`) and the
  WebSocket client.
- `src/state/store.ts` — the single state store; server messages fold in here.
- `src/render/` — PixiJS: `app` (Application), `scene` (layers), `camera`
  (fixed-fit), `spriteMap`/`themes`/`entityToken` (procedural tokens),
  `assets` (optional tileset seam).
- `src/ui/` — DOM panels: log, input, suggestions, inventory, status.
- `src/main.ts` — start screen → game view wiring.

## Notes

- The client never holds authority: every action (typed, a suggestion, a
  number key) is plain intent text sent to the server, which runs the same
  propose/adjudicate pipeline as the CLI. Clicking a token on the board is the
  one interaction that sends *nothing* — it only opens a local inspector card.
- Snapshots are authoritative; the client repaints from them, so it always
  resyncs on reconnect. Between snapshots the director animates the committed
  event stream (walks, speech bubbles, hp floats) on the same live tokens.
- Name plates are clamped in width and laid out to avoid each other and the
  landmark captions (`Board.layoutLabels`), so neighbouring characters don't
  print their names through one another.
