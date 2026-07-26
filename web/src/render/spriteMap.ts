// Resolve an entity to a procedural token style (colour + shape + a letter
// glyph). The engine is art-agnostic; all of this lives frontend-side. When a
// real tileset is wired in later, this same resolution order picks a sprite
// frame instead of a colour — the priority chain stays.
//
// Priority (first hit wins): props.sprite → tags → name keyword → kind → letter
// fallback. The glyph is always the entity's initial (except the player: "@"),
// so an unknown, freshly /spawn-ed entity always renders as *something*.

import type { PropValue } from "../net/protocol";

export interface TokenStyle {
  color: number;
  glyph: string;
  shape: "circle" | "square";
}

export interface TokenInput {
  kind: string;
  tags: string[];
  name: string;
  props: Record<string, PropValue>;
  isPlayer?: boolean;
}

const GOLD = 0xe0b83a;
const STEEL = 0xc2c8d2;
const BROWN = 0x9c7748;
const AMBER = 0xd39a4a;
const GRAY = 0x8a8f9c;
const PLAYER = 0xffcf4a;
const CHAR_PALETTE = [0x6ea8ff, 0x7ed6a5, 0xd88fd0, 0xe0a86a, 0x8fd0e0, 0xc98f8f];

type Palette = { color: number; shape: TokenStyle["shape"] };

// props.sprite hints (a scenario may set `sprite: "chest"` etc.).
const SPRITE_TABLE: Record<string, Palette> = {
  chest: { color: BROWN, shape: "square" },
  crate: { color: BROWN, shape: "square" },
  barrel: { color: BROWN, shape: "square" },
  cabinet: { color: BROWN, shape: "square" },
  drawer: { color: BROWN, shape: "square" },
  key: { color: GOLD, shape: "square" },
  coin: { color: GOLD, shape: "square" },
  pouch: { color: GOLD, shape: "square" },
  sword: { color: STEEL, shape: "square" },
  blade: { color: STEEL, shape: "square" },
  axe: { color: STEEL, shape: "square" },
  dagger: { color: STEEL, shape: "square" },
  mug: { color: AMBER, shape: "square" },
  bottle: { color: AMBER, shape: "square" },
  villager: { color: CHAR_PALETTE[0], shape: "circle" },
  guard: { color: CHAR_PALETTE[1], shape: "circle" },
  soldier: { color: CHAR_PALETTE[1], shape: "circle" },
  merchant: { color: CHAR_PALETTE[2], shape: "circle" },
  innkeeper: { color: CHAR_PALETTE[3], shape: "circle" },
};

const TAG_TABLE: Record<string, Palette> = {
  key: { color: GOLD, shape: "square" },
  weapon: { color: STEEL, shape: "square" },
  container: { color: BROWN, shape: "square" },
  currency: { color: GOLD, shape: "square" },
};

const NAME_TABLE: Array<[RegExp, Palette]> = [
  [/chest|crate|barrel|cabinet|drawer|box|strongbox/i, { color: BROWN, shape: "square" }],
  [/key/i, { color: GOLD, shape: "square" }],
  [/sword|blade|axe|dagger|spear|bow|knife/i, { color: STEEL, shape: "square" }],
  [/coin|purse|pouch|gold|silver/i, { color: GOLD, shape: "square" }],
  [/ale|mug|bottle|cup|drink|pint|beer|flask/i, { color: AMBER, shape: "square" }],
];

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function initial(name: string): string {
  for (const ch of name) {
    if (/[a-z0-9]/i.test(ch)) return ch.toUpperCase();
  }
  return "?";
}

function palette(input: TokenInput): Palette {
  const sprite = typeof input.props.sprite === "string" ? input.props.sprite.toLowerCase() : null;
  if (sprite && SPRITE_TABLE[sprite]) return SPRITE_TABLE[sprite];

  for (const tag of input.tags) {
    const hit = TAG_TABLE[tag];
    if (hit) return hit;
  }
  for (const [re, style] of NAME_TABLE) {
    if (re.test(input.name)) return style;
  }
  if (input.kind === "character") {
    return { color: CHAR_PALETTE[hash(input.name) % CHAR_PALETTE.length], shape: "circle" };
  }
  if (input.kind === "item") return { color: AMBER, shape: "square" };
  if (input.kind === "prop") return { color: BROWN, shape: "square" };
  return { color: GRAY, shape: "square" };
}

export function resolveToken(input: TokenInput): TokenStyle {
  if (input.isPlayer) return { color: PLAYER, glyph: "@", shape: "circle" };
  const { color, shape } = palette(input);
  return { color, glyph: initial(input.name), shape };
}

// ------------------------------------------------------------- landmarks

/** Which pictogram scene.ts draws for a landmark's footprint. */
export type LandmarkIcon =
  | "hearth"
  | "counter"
  | "table"
  | "seat"
  | "bed"
  | "shelf"
  | "crate"
  | "water"
  | "plain";

export interface LandmarkStyle {
  color: number;
  glyph: string;
  icon: LandmarkIcon;
}

// Landmarks are scenario prose ("the long table", "a soot-black hearth"), so
// matching is by keyword — same "always render *something*" contract as the
// token table: an unrecognised landmark falls back to a plain marked footprint.
const LANDMARK_TABLE: Array<[RegExp, { color: number; icon: LandmarkIcon }]> = [
  [/hearth|fireplace|fire|forge|brazier|stove/i, { color: 0xd98a4a, icon: "hearth" }],
  [/bar\b|counter|bench top|taproom/i, { color: 0x9c7748, icon: "counter" }],
  [/table|desk|workbench|altar/i, { color: 0x8d6f4a, icon: "table" }],
  [/chair|stool|seat|pew/i, { color: 0x7d6448, icon: "seat" }],
  [/bed|bunk|cot|hammock/i, { color: 0x7a6a86, icon: "bed" }],
  [/shelf|shelves|rack|bookcase|cupboard|cabinet/i, { color: 0x8a7350, icon: "shelf" }],
  [/crate|barrel|cask|chest|box|strongbox|sack/i, { color: 0x9c7748, icon: "crate" }],
  [/water|well|trough|dock|pier|river|pool|fountain/i, { color: 0x4a8ba8, icon: "water" }],
];

export function resolveLandmark(name: string): LandmarkStyle {
  for (const [re, style] of LANDMARK_TABLE) {
    if (re.test(name)) return { ...style, glyph: initial(name) };
  }
  return { color: 0x5a6070, glyph: initial(name), icon: "plain" };
}
