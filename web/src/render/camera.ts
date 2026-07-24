// Fixed-fit camera: scale the whole location grid to fit the canvas, centered.
// Maps are small (roughly 6×6–12×12), so there's no scrolling — the grid always
// fits. Pure math, unit-tested; the renderer just applies the result.

import { TILE_PX } from "./constants";

export interface Camera {
  scale: number;
  offsetX: number;
  offsetY: number;
  tile: number; // world px per tile (before scale)
}

export function fitCamera(
  gridW: number,
  gridH: number,
  viewW: number,
  viewH: number,
  pad = 12,
  tile = TILE_PX,
): Camera {
  const worldW = Math.max(1, gridW) * tile;
  const worldH = Math.max(1, gridH) * tile;
  const usableW = Math.max(1, viewW - pad * 2);
  const usableH = Math.max(1, viewH - pad * 2);
  const scale = Math.min(usableW / worldW, usableH / worldH);
  const offsetX = (viewW - worldW * scale) / 2;
  const offsetY = (viewH - worldH * scale) / 2;
  return { scale, offsetX, offsetY, tile };
}

// Tile → world-pixel center (before the camera transform), for placing tokens.
export function tileCenter(tx: number, ty: number, tile = TILE_PX): [number, number] {
  return [tx * tile + tile / 2, ty * tile + tile / 2];
}
