// Per-location colour palettes. A scenario may (Phase D) declare an optional
// `theme` on a location; until then everything uses "default".
//
// A palette carries more than two floor colours because the floor is drawn in
// layers: two base tones alternating, a per-tile grain tint hashed from the
// coordinates (so stone/planking doesn't read as a flat checkerboard), a grout
// line, and — for blocked tiles — a wall face with a lit top edge. Values stay
// muted: the lettered tokens have to stay legible on top of all of it.

export interface Theme {
  floor: number;
  floorAlt: number;
  grain: number; // sparse speckle over the floor
  grid: number;
  wall: number;
  wallTop: number; // lit edge along a wall's upper side
  wallSide: number; // shaded lower face
  edge: number; // room border
  ambient: number; // vignette colour bleeding in from outside the room
}

const THEMES: Record<string, Theme> = {
  default: {
    floor: 0x2b2e39,
    floorAlt: 0x30333f,
    grain: 0x383c4a,
    grid: 0x1e212a,
    wall: 0x191b23,
    wallTop: 0x2e3242,
    wallSide: 0x101218,
    edge: 0x4a5164,
    ambient: 0x05060a,
  },
  tavern: {
    floor: 0x46331f,
    floorAlt: 0x4d3924,
    grain: 0x5a442c,
    grid: 0x2c2013,
    wall: 0x2a1d11,
    wallTop: 0x4a3520,
    wallSide: 0x180f08,
    edge: 0x7a5a34,
    ambient: 0x0d0803,
  },
  dungeon: {
    floor: 0x2a2a32,
    floorAlt: 0x2f2f39,
    grain: 0x383843,
    grid: 0x1b1b21,
    wall: 0x17171c,
    wallTop: 0x2c2c36,
    wallSide: 0x0d0d11,
    edge: 0x474753,
    ambient: 0x050508,
  },
  outdoor: {
    floor: 0x2c4429,
    floorAlt: 0x324c2e,
    grain: 0x3d5a37,
    grid: 0x1d2f1c,
    wall: 0x1a2718,
    wallTop: 0x2f4a2c,
    wallSide: 0x0f180e,
    edge: 0x527a4a,
    ambient: 0x060b05,
  },
  dock: {
    floor: 0x233039,
    floorAlt: 0x28373f,
    grain: 0x30434e,
    grid: 0x161f26,
    wall: 0x121a20,
    wallTop: 0x263640,
    wallSide: 0x0a0f13,
    edge: 0x3f5c6b,
    ambient: 0x04080b,
  },
};

export function theme(name: string | null): Theme {
  return (name && THEMES[name]) || THEMES.default;
}
