// Per-location colour palettes. A scenario may (Phase D) declare an optional
// `theme` on a location; until then everything uses "default". Values are
// deliberately muted so the lettered tokens stay legible on top.

export interface Theme {
  floor: number;
  floorAlt: number;
  wall: number;
  grid: number;
}

const THEMES: Record<string, Theme> = {
  default: { floor: 0x2c2f3a, floorAlt: 0x31343f, wall: 0x14151b, grid: 0x3a3e4c },
  tavern: { floor: 0x4a3626, floorAlt: 0x513c2a, wall: 0x2a1c12, grid: 0x5c4433 },
  dungeon: { floor: 0x2b2b33, floorAlt: 0x30303a, wall: 0x121216, grid: 0x3a3a46 },
  outdoor: { floor: 0x2f4a2f, floorAlt: 0x365436, wall: 0x1c2a1c, grid: 0x3c5c3c },
  dock: { floor: 0x24313a, floorAlt: 0x293845, wall: 0x121a20, grid: 0x33454f },
};

export function theme(name: string | null): Theme {
  return (name && THEMES[name]) || THEMES.default;
}
