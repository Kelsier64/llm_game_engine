// Optional pixel-art tileset loader — the seam for dropping in a Kenney atlas.
//
// Procedural rendering (spriteMap.ts + entityToken.ts) needs no images, so this
// returns null today. When a tileset is added, load it here with
// `scaleMode: 'nearest'` for crisp pixels and return a frame lookup that
// scene.ts prefers over procedural tokens.

export async function loadTileset(): Promise<null> {
  return null;
}
