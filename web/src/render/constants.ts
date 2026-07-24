// One tile in world pixels. The scene is drawn in these units and the camera
// scales the whole grid to fit the canvas, so this is just the internal
// resolution — bump it for crisper procedural shapes, or match a tileset's
// cell size (16) when an atlas is wired in.
export const TILE_PX = 32;

export function shade(color: number, factor: number): number {
  const r = (color >> 16) & 0xff;
  const g = (color >> 8) & 0xff;
  const b = color & 0xff;
  const clamp = (c: number) => Math.max(0, Math.min(255, Math.round(c * factor)));
  return (clamp(r) << 16) | (clamp(g) << 8) | clamp(b);
}
