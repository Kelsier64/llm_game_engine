// The board: static layers (floor/features) plus a *persistent* token layer the
// animator can tween. A snapshot reconciles tokens to authoritative positions
// (instant); between snapshots, the director calls the animation primitives
// (moveToken/spawn/despawn/bubble/floatNumber/fade) on the same live tokens.
//
// Snapshots are authoritative: syncTokens rebuilds every token to the snapshot,
// so any animation drift self-heals each turn.

import { Container, Graphics, Text, TextStyle, type Ticker } from "pixi.js";
import type { EntityView, PlayerView, PropValue, SceneSnapshot, Tile } from "../net/protocol";
import { fitCamera, tileCenter } from "./camera";
import { TILE_PX } from "./constants";
import { drawToken } from "./entityToken";
import { resolveLandmark, resolveToken } from "./spriteMap";
import { theme } from "./themes";
import { tween } from "./tween";

const STEP_MS = 120; // per-tile walk step
const BUBBLE_MS = 3200;
const FLOAT_MS = 950;
const FADE_MS = 200;

function num(value: PropValue | undefined): number | null {
  return typeof value === "number" ? value : null;
}

function hpBar(props: Record<string, PropValue>): { cur: number; max: number } | null {
  const cur = num(props.hp);
  const max = num(props.hp_max);
  if (cur === null || max === null || max <= 0) return null;
  return { cur, max };
}

function caption(text: string, size: number, fill: number): Text {
  const t = new Text({
    text,
    style: new TextStyle({
      fontFamily: "sans-serif",
      fontSize: Math.max(6, Math.round(size)),
      fill,
      stroke: { color: 0x08080c, width: Math.max(2, Math.round(size * 0.24)) },
    }),
  });
  t.anchor.set(0.5, 0);
  return t;
}

interface TokenView {
  id: string;
  kind: string;
  tags: string[];
  name: string;
  props: Record<string, PropValue>;
  tile: Tile | null;
  isPlayer: boolean;
}

function asToken(e: EntityView): TokenView {
  return { id: e.id, kind: e.kind, tags: e.tags, name: e.name, props: e.props, tile: e.tile, isPlayer: false };
}

function playerToken(p: PlayerView): TokenView {
  return { id: p.id, kind: "character", tags: [], name: p.name, props: p.props, tile: p.tile, isPlayer: true };
}

export class Board {
  readonly root = new Container();
  private readonly floor = new Container();
  private readonly features = new Container();
  private readonly tokenLayer = new Container();
  private readonly fx = new Container();
  private readonly tokens = new Map<string, Container>();

  private locId: string | null = null;
  private lastScene: SceneSnapshot | null = null;
  private viewW = 800;
  private viewH = 600;
  ticker: Ticker | null = null;

  constructor() {
    this.root.addChild(this.floor, this.features, this.tokenLayer, this.fx);
  }

  setViewport(width: number, height: number): void {
    this.viewW = width;
    this.viewH = height;
    if (this.lastScene) {
      this.applyCamera(this.lastScene);
      this.drawStatic(this.lastScene); // tokens keep world coords; camera re-scales root
    }
  }

  isLocation(id: string): boolean {
    return this.locId === id;
  }

  private applyCamera(scene: SceneSnapshot): void {
    const cam = fitCamera(scene.location.width, scene.location.height, this.viewW, this.viewH);
    this.root.scale.set(cam.scale);
    this.root.position.set(cam.offsetX, cam.offsetY);
  }

  // Authoritative, instant apply of a snapshot.
  applySnapshot(scene: SceneSnapshot): void {
    const locChanged = scene.location.id !== this.locId;
    this.lastScene = scene;
    this.applyCamera(scene);
    if (locChanged) {
      this.locId = scene.location.id;
      this.drawStatic(scene);
      this.wipe(this.fx); // drop stale bubbles/floats from the room we just left
    }
    this.syncTokens(scene);
  }

  private wipe(layer: Container): void {
    for (const child of layer.removeChildren()) child.destroy({ children: true });
  }

  private drawStatic(scene: SceneSnapshot): void {
    this.wipe(this.floor);
    this.wipe(this.features);
    this.drawFloor(scene);
    this.drawFeatures(scene);
  }

  private syncTokens(scene: SceneSnapshot): void {
    const views: TokenView[] = [...scene.entities.map(asToken), playerToken(scene.player)];
    const seen = new Set<string>();
    for (const v of views) {
      seen.add(v.id);
      this.placeToken(v);
    }
    for (const [id, c] of [...this.tokens]) {
      if (!seen.has(id)) {
        c.destroy({ children: true });
        this.tokens.delete(id);
      }
    }
  }

  private buildToken(v: TokenView): Container {
    const style = resolveToken({ kind: v.kind, tags: v.tags, name: v.name, props: v.props, isPlayer: v.isPlayer });
    return drawToken(style, {
      tile: TILE_PX,
      label: v.name,
      hp: v.isPlayer ? hpBar(v.props) : null,
      dead: Boolean(v.props.dead),
      bound: Boolean(v.props.immobilized || v.props.bound),
    });
  }

  // Create or replace a token at its snapshot tile (instant snap).
  private placeToken(v: TokenView): void {
    const old = this.tokens.get(v.id);
    if (old) {
      old.destroy({ children: true });
      this.tokens.delete(v.id);
    }
    if (!v.tile) return;
    const c = this.buildToken(v);
    const [x, y] = tileCenter(v.tile[0], v.tile[1]);
    c.position.set(x, y);
    this.tokenLayer.addChild(c);
    this.tokens.set(v.id, c);
  }

  // ------------------------------------------------- animation primitives

  async moveToken(id: string, tile: Tile): Promise<void> {
    const c = this.tokens.get(id);
    const ticker = this.ticker;
    const [tx, ty] = tileCenter(tile[0], tile[1]);
    if (!c) return;
    if (!ticker) {
      c.position.set(tx, ty);
      return;
    }
    const sx = c.position.x;
    const sy = c.position.y;
    await tween(ticker, STEP_MS, (p) => c.position.set(sx + (tx - sx) * p, sy + (ty - sy) * p));
  }

  async spawnToken(entity: EntityView): Promise<void> {
    this.placeToken(asToken(entity));
    const c = this.tokens.get(entity.id);
    const ticker = this.ticker;
    if (!c || !ticker) return;
    c.alpha = 0;
    await tween(ticker, FADE_MS, (p) => (c.alpha = p));
  }

  async despawnToken(id: string): Promise<void> {
    const c = this.tokens.get(id);
    if (!c) return;
    const ticker = this.ticker;
    if (ticker) await tween(ticker, FADE_MS, (p) => (c.alpha = 1 - p));
    c.destroy({ children: true });
    this.tokens.delete(id);
  }

  bubble(id: string, text: string): void {
    const c = this.tokens.get(id);
    const ticker = this.ticker;
    if (!c || !ticker) return; // no ticker → skip (an fx node with no timer would leak)
    const b = this.makeBubble(text);
    b.position.set(c.position.x, c.position.y - TILE_PX * 0.5);
    this.fx.addChild(b);
    void tween(ticker, BUBBLE_MS, () => {}).then(() => b.destroy({ children: true }));
  }

  floatNumber(id: string, text: string, color: number): void {
    const c = this.tokens.get(id);
    const ticker = this.ticker;
    if (!c || !ticker) return;
    const t = new Text({
      text,
      style: new TextStyle({
        fontFamily: "monospace",
        fontSize: Math.round(TILE_PX * 0.42),
        fontWeight: "bold",
        fill: color,
        stroke: { color: 0x07080c, width: Math.max(2, Math.round(TILE_PX * 0.08)) },
      }),
    });
    t.anchor.set(0.5);
    const baseY = c.position.y - TILE_PX * 0.4;
    t.position.set(c.position.x, baseY);
    this.fx.addChild(t);
    void tween(ticker, FLOAT_MS, (p) => {
      t.position.y = baseY - TILE_PX * 0.6 * p;
      t.alpha = 1 - p;
    }).then(() => t.destroy());
  }

  async fade(toOut: boolean): Promise<void> {
    const ticker = this.ticker;
    const to = toOut ? 0 : 1;
    if (!ticker) {
      this.root.alpha = to;
      return;
    }
    const from = this.root.alpha;
    await tween(ticker, FADE_MS, (p) => (this.root.alpha = from + (to - from) * p));
  }

  // -------------------------------------------------------- static drawing

  private drawFloor(scene: SceneSnapshot): void {
    const loc = scene.location;
    const th = theme(loc.theme);
    const blocked = new Set(loc.blocked.map(([x, y]) => `${x},${y}`));

    const cells = new Graphics();
    for (let y = 0; y < loc.height; y++) {
      for (let x = 0; x < loc.width; x++) {
        const wall = blocked.has(`${x},${y}`);
        const color = wall ? th.wall : (x + y) % 2 === 0 ? th.floor : th.floorAlt;
        cells.rect(x * TILE_PX, y * TILE_PX, TILE_PX, TILE_PX).fill(color);
      }
    }
    this.floor.addChild(cells);

    const grid = new Graphics();
    for (let x = 0; x <= loc.width; x++) grid.moveTo(x * TILE_PX, 0).lineTo(x * TILE_PX, loc.height * TILE_PX);
    for (let y = 0; y <= loc.height; y++) grid.moveTo(0, y * TILE_PX).lineTo(loc.width * TILE_PX, y * TILE_PX);
    grid.stroke({ color: th.grid, pixelLine: true, alpha: 0.3 });
    this.floor.addChild(grid);
  }

  private drawFeatures(scene: SceneSnapshot): void {
    for (const lm of scene.landmarks) {
      const [x, y] = lm.anchor;
      const { color } = resolveLandmark(lm.name);
      const marker = new Graphics()
        .roundRect(x * TILE_PX + TILE_PX * 0.12, y * TILE_PX + TILE_PX * 0.12, TILE_PX * 0.76, TILE_PX * 0.76, TILE_PX * 0.16)
        .stroke({ width: Math.max(1, TILE_PX * 0.05), color, alpha: 0.7 });
      this.features.addChild(marker);
      const label = caption(lm.name, TILE_PX * 0.24, 0xaab0c2);
      const [cx] = tileCenter(x, y);
      label.position.set(cx, y * TILE_PX + TILE_PX * 0.88);
      this.features.addChild(label);
    }

    for (const ex of scene.exits) {
      const [x, y] = ex.position;
      const door = new Graphics()
        .rect(x * TILE_PX + TILE_PX * 0.16, y * TILE_PX + TILE_PX * 0.16, TILE_PX * 0.68, TILE_PX * 0.68)
        .fill({ color: 0x3a2f22, alpha: 0.85 })
        .stroke({ width: Math.max(1, TILE_PX * 0.07), color: 0xd8b46a });
      this.features.addChild(door);
      const label = caption(`→ ${ex.to_name}`, TILE_PX * 0.22, 0xe0c98a);
      const [cx] = tileCenter(x, y);
      label.position.set(cx, y * TILE_PX + TILE_PX * 0.86);
      this.features.addChild(label);
    }
  }

  private makeBubble(text: string): Container {
    const c = new Container();
    const label = new Text({
      text: `“${text}”`,
      style: new TextStyle({
        fontFamily: "sans-serif",
        fontSize: Math.round(TILE_PX * 0.3),
        fill: 0x151515,
        wordWrap: true,
        wordWrapWidth: TILE_PX * 4,
      }),
    });
    label.anchor.set(0.5, 1);
    const pad = TILE_PX * 0.2;
    const bg = new Graphics()
      .roundRect(-label.width / 2 - pad, -label.height - pad * 2, label.width + pad * 2, label.height + pad * 2, TILE_PX * 0.18)
      .fill({ color: 0xf2efe6, alpha: 0.96 })
      .stroke({ width: 1, color: 0x2a2a2a });
    c.addChild(bg, label);
    return c;
  }
}
