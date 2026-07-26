// Build a procedural entity token: a shaded disc/plaque with a letter, an
// optional name plate, and (player only) an HP bar. Positioned by the caller
// at the tile centre; drawn centred on its own origin.
//
// The token is lit from above — a contact shadow underneath, a darker rim, and
// a highlight arc across the top — so a flat colour still reads as an object
// standing on the floor rather than a sticker on it.

import { Container, Graphics, Text, TextStyle } from "pixi.js";
import { shade } from "./constants";
import type { TokenStyle } from "./spriteMap";

export interface TokenOptions {
  tile: number;
  label?: string;
  hp?: { cur: number; max: number } | null;
  dead?: boolean;
  bound?: boolean;
  /** Items/props get a smaller, dimmer name so they don't fight character labels. */
  subtle?: boolean;
  /** The player's own token gets a standing ring so it's findable at a glance. */
  highlight?: boolean;
}

/** A built token plus the handles the board needs to keep adjusting it. */
export interface Token {
  root: Container;
  /** The name plate, so the board can lay labels out without overlapping. */
  plate: Container | null;
  /** Plate offset from the token centre when nothing is in the way. */
  plateBaseY: number;
}

// Long names ("Gorm the Barkeep") are wider than a tile; two tokens standing
// side by side used to render their names straight through each other. Clamp
// the text first, then the board's layout pass separates whatever still
// collides.
const MAX_LABEL_CHARS = 14;

function clamp(text: string): string {
  const trimmed = text.trim();
  if (trimmed.length <= MAX_LABEL_CHARS) return trimmed;
  return `${trimmed.slice(0, MAX_LABEL_CHARS - 1).trimEnd()}…`;
}

/** A name plate: text on its own pill, so overlaps stay readable. */
function namePlate(text: string, tile: number, subtle: boolean): Container {
  const c = new Container();
  const size = Math.max(6, Math.round(tile * (subtle ? 0.2 : 0.25)));
  const label = new Text({
    text: clamp(text),
    style: new TextStyle({
      fontFamily: "system-ui, Segoe UI, sans-serif",
      fontSize: size,
      fill: subtle ? 0x9aa2b4 : 0xe8ebf3,
      letterSpacing: 0.2,
    }),
  });
  label.anchor.set(0.5, 0);
  const padX = tile * 0.14;
  const padY = tile * 0.05;
  const bg = new Graphics()
    .roundRect(
      -label.width / 2 - padX,
      -padY,
      label.width + padX * 2,
      label.height + padY * 2,
      tile * 0.12,
    )
    .fill({ color: 0x0a0c11, alpha: subtle ? 0.5 : 0.68 });
  c.addChild(bg, label);
  return c;
}

export function drawToken(style: TokenStyle, opts: TokenOptions): Token {
  const { tile } = opts;
  const c = new Container();
  const r = tile * 0.34;

  // Contact shadow: a squashed ellipse under the token, so it sits *on* the
  // floor instead of floating over it.
  const shadow = new Graphics().ellipse(0, r * 0.82, r * 0.95, r * 0.34).fill({
    color: 0x000000,
    alpha: 0.35,
  });
  c.addChild(shadow);

  if (opts.highlight) {
    const ring = new Graphics()
      .ellipse(0, r * 0.8, r * 1.15, r * 0.45)
      .stroke({ width: Math.max(1, tile * 0.045), color: 0xffd45e, alpha: 0.55 });
    c.addChild(ring);
  }

  const body = new Graphics();
  if (style.shape === "circle") body.circle(0, 0, r);
  else body.roundRect(-r, -r, r * 2, r * 2, tile * 0.14);
  body
    .fill(style.color)
    .stroke({ width: Math.max(1, tile * 0.06), color: shade(style.color, 0.42) });
  c.addChild(body);

  // Top-lit highlight, clipped to the body so it hugs whichever shape it is.
  const gloss = new Graphics();
  if (style.shape === "circle") gloss.circle(0, -r * 0.3, r * 0.72);
  else gloss.roundRect(-r * 0.78, -r * 0.82, r * 1.56, r * 0.86, tile * 0.1);
  gloss.fill({ color: shade(style.color, 1.45), alpha: 0.22 });
  const mask = new Graphics();
  if (style.shape === "circle") mask.circle(0, 0, r);
  else mask.roundRect(-r, -r, r * 2, r * 2, tile * 0.14);
  mask.fill(0xffffff);
  gloss.mask = mask;
  c.addChild(mask, gloss);

  const glyph = new Text({
    text: style.glyph,
    style: new TextStyle({
      fontFamily: "monospace",
      fontSize: Math.round(tile * 0.46),
      fontWeight: "bold",
      fill: shade(style.color, 0.2),
    }),
  });
  glyph.anchor.set(0.5);
  glyph.position.y = tile * 0.01;
  c.addChild(glyph);

  if (opts.bound) {
    // A restraint ring around a bound character.
    const ring = new Graphics().circle(0, 0, r + tile * 0.09).stroke({
      width: Math.max(1, tile * 0.05),
      color: 0xcf5a5a,
      alpha: 0.9,
    });
    c.addChild(ring);
  }

  if (opts.hp) {
    const frac = Math.max(0, Math.min(1, opts.hp.max > 0 ? opts.hp.cur / opts.hp.max : 0));
    const w = tile * 0.72;
    const h = tile * 0.11;
    const y = -r - tile * 0.32;
    const fill = frac > 0.5 ? 0x6fce6f : frac > 0.25 ? 0xd9c24a : 0xd96f6f;
    const bar = new Graphics();
    // In v8, fill()/stroke() apply to the current path only; a new rect after a
    // fill() starts a fresh path. So stroke the full-width background in its own
    // chain (framing the whole bar), then draw the fill overlay on top.
    bar.rect(-w / 2, y, w, h).fill(0x121016).stroke({ width: 1, color: 0x05060a });
    if (frac > 0) bar.rect(-w / 2, y, w * frac, h).fill(fill);
    c.addChild(bar);
  }

  let plate: Container | null = null;
  const plateBaseY = r + tile * 0.16;
  if (opts.label) {
    plate = namePlate(opts.label, tile, Boolean(opts.subtle));
    plate.position.set(0, plateBaseY);
    c.addChild(plate);
  }

  if (opts.dead) {
    c.alpha = 0.45;
    const cross = new Graphics()
      .moveTo(-r * 0.6, -r * 0.6)
      .lineTo(r * 0.6, r * 0.6)
      .moveTo(r * 0.6, -r * 0.6)
      .lineTo(-r * 0.6, r * 0.6)
      .stroke({ width: Math.max(1, tile * 0.06), color: 0x1a1a1f });
    c.addChild(cross);
  }

  return { root: c, plate, plateBaseY };
}
