# Art assets

The renderer draws **procedurally** by default (colored tiles and lettered
tokens via PixiJS `Graphics`), so no image assets are required to build or play.

## Optional pixel-art tileset (drop-in)

To upgrade the look, drop a 16×16 tileset here and wire its frames in
`src/render/assets.ts` / `src/render/frames.ts`. The recommended pack is:

- **Kenney — Tiny Dungeon** (CC0, public domain) — <https://kenney.nl/assets/tiny-dungeon>
  Place `tilemap_packed.png` at `web/public/assets/tiny_dungeon/tilemap_packed.png`.

Kenney assets are released under **CC0 1.0** (no attribution required), but a
credit is appreciated: "Assets by Kenney (kenney.nl)".

When a tileset is present, `assets.ts` loads it with `scaleMode: 'nearest'` for
crisp pixels; when absent, `spriteMap.ts` falls back to procedural tokens. The
game is fully playable either way.
