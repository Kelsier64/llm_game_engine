// Build a procedural entity token: a coloured circle/square with a letter, an
// optional name label, and (player only) an HP bar. Positioned by the caller
// at the tile centre; drawn centred on its own origin.

import { Container, Graphics, Text, TextStyle } from "pixi.js";
import { shade } from "./constants";
import type { TokenStyle } from "./spriteMap";

export interface TokenOptions {
  tile: number;
  label?: string;
  hp?: { cur: number; max: number } | null;
  dead?: boolean;
  bound?: boolean;
}

function label(text: string, size: number, fill: number): Text {
  return new Text({
    text,
    style: new TextStyle({
      fontFamily: "sans-serif",
      fontSize: Math.max(6, Math.round(size)),
      fill,
      stroke: { color: 0x0a0a0e, width: Math.max(2, Math.round(size * 0.24)) },
    }),
  });
}

export function drawToken(style: TokenStyle, opts: TokenOptions): Container {
  const { tile } = opts;
  const c = new Container();
  const r = tile * 0.34;

  const body = new Graphics();
  if (style.shape === "circle") body.circle(0, 0, r);
  else body.roundRect(-r, -r, r * 2, r * 2, tile * 0.14);
  body.fill(style.color).stroke({ width: Math.max(1, tile * 0.05), color: shade(style.color, 0.5) });
  c.addChild(body);

  const glyph = new Text({
    text: style.glyph,
    style: new TextStyle({
      fontFamily: "monospace",
      fontSize: Math.round(tile * 0.5),
      fontWeight: "bold",
      fill: shade(style.color, 0.22),
    }),
  });
  glyph.anchor.set(0.5);
  c.addChild(glyph);

  if (opts.bound) {
    // A restraint ring around a bound character.
    const ring = new Graphics().circle(0, 0, r + tile * 0.08).stroke({
      width: Math.max(1, tile * 0.05),
      color: 0xcf5a5a,
      alpha: 0.9,
    });
    c.addChild(ring);
  }

  if (opts.hp) {
    const frac = Math.max(0, Math.min(1, opts.hp.max > 0 ? opts.hp.cur / opts.hp.max : 0));
    const w = tile * 0.72;
    const h = tile * 0.12;
    const y = -r - tile * 0.3;
    const fill = frac > 0.5 ? 0x6fce6f : frac > 0.25 ? 0xd9c24a : 0xd96f6f;
    const bar = new Graphics();
    // In v8, fill()/stroke() apply to the current path only; a new rect after a
    // fill() starts a fresh path. So stroke the full-width background in its own
    // chain (framing the whole bar), then draw the fill overlay on top.
    bar.rect(-w / 2, y, w, h).fill(0x121016).stroke({ width: 1, color: 0x05060a });
    if (frac > 0) bar.rect(-w / 2, y, w * frac, h).fill(fill);
    c.addChild(bar);
  }

  if (opts.label) {
    const t = label(opts.label, tile * 0.28, 0xe6e9f2);
    t.anchor.set(0.5, 0);
    t.position.set(0, r + tile * 0.14);
    c.addChild(t);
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

  return c;
}
