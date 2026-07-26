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
import { drawToken, type Token } from "./entityToken";
import { resolveLandmark, resolveToken, type LandmarkIcon } from "./spriteMap";
import { theme, type Theme } from "./themes";
import { tween } from "./tween";

const STEP_MS = 120; // per-tile walk step
const BUBBLE_MS = 3200;
const FLOAT_MS = 950;
const FADE_MS = 200;

/** What a token click hands back for the inspector panel. */
export interface Inspectable {
  id: string;
  name: string;
  description: string;
  props: Record<string, PropValue>;
  propMeta: Record<string, string>;
}

interface Box {
  x0: number;
  x1: number;
  y0: number;
  y1: number;
}

function num(value: PropValue | undefined): number | null {
  return typeof value === "number" ? value : null;
}

function hpBar(props: Record<string, PropValue>): { cur: number; max: number } | null {
  const cur = num(props.hp);
  const max = num(props.hp_max);
  if (cur === null || max === null || max <= 0) return null;
  return { cur, max };
}

// Landmark and exit names come straight from scenario ids ("corner_table"),
// which read badly under a picture. Cosmetic only.
function prettify(name: string): string {
  return name.replace(/_/g, " ");
}

function caption(text: string, size: number, fill: number): Text {
  const t = new Text({
    text,
    style: new TextStyle({
      fontFamily: "system-ui, Segoe UI, sans-serif",
      fontSize: Math.max(6, Math.round(size)),
      fill,
      stroke: { color: 0x08080c, width: Math.max(2, Math.round(size * 0.3)) },
    }),
  });
  t.anchor.set(0.5, 0);
  return t;
}

// Deterministic per-tile noise, so the floor grain is stable across redraws
// (a redraw that re-rolled its speckle would shimmer on every resize).
function tileNoise(x: number, y: number): number {
  let h = (x * 73856093) ^ (y * 19349663);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

function overlaps(a: Box, b: Box): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

interface TokenView {
  id: string;
  kind: string;
  tags: string[];
  name: string;
  description: string;
  props: Record<string, PropValue>;
  propMeta: Record<string, string>;
  tile: Tile | null;
  isPlayer: boolean;
}

function asToken(e: EntityView): TokenView {
  return {
    id: e.id,
    kind: e.kind,
    tags: e.tags,
    name: e.name,
    description: e.description,
    props: e.props,
    propMeta: e.prop_meta,
    tile: e.tile,
    isPlayer: false,
  };
}

function playerToken(p: PlayerView): TokenView {
  return {
    id: p.id,
    kind: "character",
    tags: [],
    name: p.name,
    description: p.description,
    props: p.props,
    propMeta: p.prop_meta,
    tile: p.tile,
    isPlayer: true,
  };
}

interface Placed {
  token: Token;
  view: TokenView;
}

export class Board {
  readonly root = new Container();
  private readonly floor = new Container();
  private readonly features = new Container();
  private readonly tokenLayer = new Container();
  private readonly fx = new Container();
  private readonly tokens = new Map<string, Placed>();
  // Landmark/exit captions are drawn once per room; the token name plates lay
  // themselves out around these instead of straight through them.
  private staticLabels: Box[] = [];

  private locId: string | null = null;
  private lastScene: SceneSnapshot | null = null;
  private viewW = 800;
  private viewH = 600;
  ticker: Ticker | null = null;
  /** Set by the app: a token was clicked (inspection only, never an action). */
  onSelect: ((what: Inspectable) => void) | null = null;

  constructor() {
    this.root.addChild(this.floor, this.features, this.tokenLayer, this.fx);
  }

  setViewport(width: number, height: number): void {
    this.viewW = width;
    this.viewH = height;
    if (this.lastScene) {
      this.applyCamera(this.lastScene);
      this.drawStatic(this.lastScene); // tokens keep world coords; camera re-scales root
      this.layoutLabels();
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
    this.staticLabels = [];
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
    for (const [id, p] of [...this.tokens]) {
      if (!seen.has(id)) {
        p.token.root.destroy({ children: true });
        this.tokens.delete(id);
      }
    }
    this.layoutLabels();
  }

  private buildToken(v: TokenView): Token {
    const style = resolveToken({
      kind: v.kind,
      tags: v.tags,
      name: v.name,
      props: v.props,
      isPlayer: v.isPlayer,
    });
    const token = drawToken(style, {
      tile: TILE_PX,
      label: v.name,
      hp: v.isPlayer ? hpBar(v.props) : null,
      dead: Boolean(v.props.dead),
      bound: Boolean(v.props.immobilized || v.props.bound),
      subtle: v.kind !== "character",
      highlight: v.isPlayer,
    });
    // Clicking inspects; it never submits anything. The board is a view.
    token.root.eventMode = "static";
    token.root.cursor = "pointer";
    token.root.on("pointertap", () => {
      this.onSelect?.({
        id: v.id,
        name: v.name,
        description: v.description,
        props: v.props,
        propMeta: v.propMeta,
      });
    });
    return token;
  }

  // Create or replace a token at its snapshot tile (instant snap).
  private placeToken(v: TokenView): void {
    const old = this.tokens.get(v.id);
    if (old) {
      old.token.root.destroy({ children: true });
      this.tokens.delete(v.id);
    }
    if (!v.tile) return;
    const token = this.buildToken(v);
    const [x, y] = tileCenter(v.tile[0], v.tile[1]);
    token.root.position.set(x, y);
    this.tokenLayer.addChild(token.root);
    this.tokens.set(v.id, { token, view: v });
  }

  /** Keep name plates from drawing through each other (or through captions).
   *
   * Two characters on neighbouring tiles used to render "Kai the Traveler" and
   * "Old Tobb" straight over one another. Plates are clamped in width when
   * built; this pass drops whatever still collides onto the next line down,
   * top-down and left-to-right so the arrangement is stable between frames.
   */
  private layoutLabels(): void {
    const placed: Box[] = [...this.staticLabels];
    const line = TILE_PX * 0.28;
    const entries = [...this.tokens.values()].filter((p) => p.token.plate !== null);
    entries.sort(
      (a, b) =>
        a.token.root.position.y - b.token.root.position.y ||
        a.token.root.position.x - b.token.root.position.x,
    );
    for (const { token } of entries) {
      const plate = token.plate!;
      const { x, y } = token.root.position;
      const halfW = plate.width / 2 + 1;
      const h = plate.height;
      let level = 0;
      for (; level < 4; level++) {
        const y0 = y + token.plateBaseY + level * line;
        const box = { x0: x - halfW, x1: x + halfW, y0, y1: y0 + h };
        if (!placed.some((p) => overlaps(p, box))) {
          placed.push(box);
          break;
        }
      }
      plate.position.y = token.plateBaseY + Math.min(level, 3) * line;
    }
  }

  // ------------------------------------------------- animation primitives

  async moveToken(id: string, tile: Tile): Promise<void> {
    const placed = this.tokens.get(id);
    const ticker = this.ticker;
    const [tx, ty] = tileCenter(tile[0], tile[1]);
    if (!placed) return;
    const c = placed.token.root;
    if (!ticker) {
      c.position.set(tx, ty);
      this.layoutLabels();
      return;
    }
    const sx = c.position.x;
    const sy = c.position.y;
    await tween(ticker, STEP_MS, (p) => c.position.set(sx + (tx - sx) * p, sy + (ty - sy) * p));
    this.layoutLabels();
  }

  async spawnToken(entity: EntityView): Promise<void> {
    this.placeToken(asToken(entity));
    const placed = this.tokens.get(entity.id);
    const ticker = this.ticker;
    if (!placed) return;
    this.layoutLabels();
    if (!ticker) return;
    const c = placed.token.root;
    c.alpha = 0;
    await tween(ticker, FADE_MS, (p) => (c.alpha = p));
  }

  async despawnToken(id: string): Promise<void> {
    const placed = this.tokens.get(id);
    if (!placed) return;
    const ticker = this.ticker;
    const c = placed.token.root;
    if (ticker) await tween(ticker, FADE_MS, (p) => (c.alpha = 1 - p));
    c.destroy({ children: true });
    this.tokens.delete(id);
    this.layoutLabels();
  }

  bubble(id: string, text: string): void {
    const placed = this.tokens.get(id);
    const ticker = this.ticker;
    if (!placed || !ticker) return; // no ticker → skip (an fx node with no timer would leak)
    const { root: b, tail } = this.makeBubble(text);
    const c = placed.token.root;
    // Keep the bubble inside the room: a speaker by the left wall would
    // otherwise trail half of it off the board. The tail then slides along the
    // bubble's underside so it still points at whoever is talking.
    const width = this.lastScene ? this.lastScene.location.width * TILE_PX : Infinity;
    const half = b.width / 2;
    const x = Math.min(Math.max(c.position.x, half + 2), Math.max(half + 2, width - half - 2));
    b.position.set(x, c.position.y - TILE_PX * 0.55);
    const reach = Math.max(0, half - TILE_PX * 0.2);
    tail.position.x = Math.max(-reach, Math.min(reach, c.position.x - x));
    this.fx.addChild(b);
    void tween(ticker, BUBBLE_MS, () => {}).then(() => b.destroy({ children: true }));
  }

  floatNumber(id: string, text: string, color: number): void {
    const placed = this.tokens.get(id);
    const ticker = this.ticker;
    if (!placed || !ticker) return;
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
    const baseY = placed.token.root.position.y - TILE_PX * 0.4;
    t.position.set(placed.token.root.position.x, baseY);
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
    const isWall = (x: number, y: number) => blocked.has(`${x},${y}`);

    const cells = new Graphics();
    const grain = new Graphics();
    for (let y = 0; y < loc.height; y++) {
      for (let x = 0; x < loc.width; x++) {
        const px = x * TILE_PX;
        const py = y * TILE_PX;
        if (isWall(x, y)) continue;
        cells.rect(px, py, TILE_PX, TILE_PX).fill((x + y) % 2 === 0 ? th.floor : th.floorAlt);
        // A few stable speckles per tile break up the checkerboard.
        const n = tileNoise(x, y);
        if (n > 0.55) {
          const sx = px + TILE_PX * (0.2 + ((n * 7) % 1) * 0.6);
          const sy = py + TILE_PX * (0.2 + ((n * 13) % 1) * 0.6);
          grain.circle(sx, sy, TILE_PX * 0.045).fill({ color: th.grain, alpha: 0.5 });
          grain
            .circle(sx + TILE_PX * 0.18, sy + TILE_PX * 0.1, TILE_PX * 0.03)
            .fill({ color: th.grain, alpha: 0.32 });
        }
      }
    }
    this.floor.addChild(cells, grain);

    // Grout: only between walkable tiles, so wall blocks stay solid masses.
    const grid = new Graphics();
    for (let y = 0; y < loc.height; y++) {
      for (let x = 0; x < loc.width; x++) {
        if (isWall(x, y)) continue;
        grid.rect(x * TILE_PX, y * TILE_PX, TILE_PX, TILE_PX);
      }
    }
    grid.stroke({ color: th.grid, pixelLine: true, alpha: 0.55 });
    this.floor.addChild(grid);

    this.drawWalls(loc.width, loc.height, isWall, th);
    this.drawRoomEdge(loc.width, loc.height, th);
  }

  /** Blocked tiles as lit blocks: a face, a bright top edge, a dark underside. */
  private drawWalls(
    width: number,
    height: number,
    isWall: (x: number, y: number) => boolean,
    th: Theme,
  ): void {
    const faces = new Graphics();
    const tops = new Graphics();
    const unders = new Graphics();
    const lip = TILE_PX * 0.16;
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (!isWall(x, y)) continue;
        const px = x * TILE_PX;
        const py = y * TILE_PX;
        faces.rect(px, py, TILE_PX, TILE_PX).fill(th.wall);
        // Light catches a wall only where it rises above open floor.
        if (!isWall(x, y - 1)) tops.rect(px, py, TILE_PX, lip).fill(th.wallTop);
        if (!isWall(x, y + 1)) {
          unders.rect(px, py + TILE_PX - lip * 0.7, TILE_PX, lip * 0.7).fill(th.wallSide);
        }
      }
    }
    this.floor.addChild(faces, tops, unders);
  }

  /** A framed room: bright rule at the boundary, shadow falling inward. */
  private drawRoomEdge(width: number, height: number, th: Theme): void {
    const w = width * TILE_PX;
    const h = height * TILE_PX;
    const vignette = new Graphics();
    for (let i = 0; i < 6; i++) {
      const inset = i * TILE_PX * 0.14;
      vignette
        .rect(inset, inset, w - inset * 2, h - inset * 2)
        .stroke({ width: TILE_PX * 0.14, color: th.ambient, alpha: 0.26 - i * 0.04 });
    }
    vignette.rect(0, 0, w, h).stroke({ width: Math.max(1, TILE_PX * 0.06), color: th.edge, alpha: 0.5 });
    this.floor.addChild(vignette);
  }

  private drawFeatures(scene: SceneSnapshot): void {
    for (const lm of scene.landmarks) {
      const [x, y] = lm.anchor;
      const { color, icon } = resolveLandmark(lm.name);
      this.features.addChild(drawLandmark(icon, color, x, y));
      this.addCaption(prettify(lm.name), TILE_PX * 0.23, 0xb3bacb, x, y);
    }

    for (const ex of scene.exits) {
      const [x, y] = ex.position;
      this.features.addChild(drawDoor(x, y));
      this.addCaption(`→ ${prettify(ex.to_name)}`, TILE_PX * 0.22, 0xe6cf95, x, y);
    }
  }

  /** Draw a static caption under a tile and reserve its box from the labeller. */
  private addCaption(text: string, size: number, fill: number, x: number, y: number): void {
    const label = caption(text, size, fill);
    const [cx] = tileCenter(x, y);
    const top = y * TILE_PX + TILE_PX * 0.9;
    label.position.set(cx, top);
    this.features.addChild(label);
    this.staticLabels.push({
      x0: cx - label.width / 2,
      x1: cx + label.width / 2,
      y0: top,
      y1: top + label.height,
    });
  }

  private makeBubble(text: string): { root: Container; tail: Graphics } {
    const c = new Container();
    const label = new Text({
      text,
      style: new TextStyle({
        fontFamily: "Georgia, serif",
        fontSize: Math.round(TILE_PX * 0.28),
        fill: 0x1b1a17,
        wordWrap: true,
        wordWrapWidth: TILE_PX * 4.5,
        align: "center",
      }),
    });
    label.anchor.set(0.5, 1);
    const pad = TILE_PX * 0.22;
    const w = label.width + pad * 2;
    const h = label.height + pad * 1.6;
    const bg = new Graphics()
      .roundRect(-w / 2, -h, w, h, TILE_PX * 0.2)
      .fill({ color: 0xf4f0e4, alpha: 0.97 })
      .stroke({ width: Math.max(1, TILE_PX * 0.04), color: 0x2a2622, alpha: 0.55 });
    // Tail pointing down at the speaker; `bubble()` slides it along x.
    const tail = new Graphics()
      .moveTo(-TILE_PX * 0.12, -1)
      .lineTo(TILE_PX * 0.12, -1)
      .lineTo(0, TILE_PX * 0.2)
      .fill({ color: 0xf4f0e4, alpha: 0.97 });
    c.addChild(bg, tail, label);
    return { root: c, tail };
  }
}

// ------------------------------------------------------------ pictograms

/** A landmark's footprint: a plinth plus a small pictogram of what it is. */
function drawLandmark(icon: LandmarkIcon, color: number, tx: number, ty: number): Container {
  const c = new Container();
  const [cx, cy] = tileCenter(tx, ty);
  c.position.set(cx, cy);
  const u = TILE_PX; // local units: the container sits at the tile centre
  const g = new Graphics();

  // Every landmark gets a base slab, so unrecognised ones still read as
  // furniture rather than as an empty outline.
  g.roundRect(-u * 0.38, -u * 0.38, u * 0.76, u * 0.76, u * 0.1).fill({ color, alpha: 0.16 });
  g.roundRect(-u * 0.38, -u * 0.38, u * 0.76, u * 0.76, u * 0.1).stroke({
    width: Math.max(1, u * 0.045),
    color,
    alpha: 0.75,
  });

  switch (icon) {
    case "hearth":
      // An arched opening with a flame in it.
      g.roundRect(-u * 0.26, -u * 0.16, u * 0.52, u * 0.4, u * 0.06).fill({ color: 0x120a06 });
      g.moveTo(-u * 0.14, u * 0.22)
        .lineTo(-u * 0.1, u * 0.02)
        .lineTo(-u * 0.02, u * 0.08)
        .lineTo(u * 0.02, -u * 0.14)
        .lineTo(u * 0.1, u * 0.04)
        .lineTo(u * 0.14, u * 0.22)
        .fill({ color: 0xe8913c, alpha: 0.95 });
      break;
    case "counter":
      g.rect(-u * 0.36, -u * 0.16, u * 0.72, u * 0.16).fill({ color, alpha: 0.85 });
      g.rect(-u * 0.36, 0, u * 0.72, u * 0.2).fill({ color, alpha: 0.4 });
      break;
    case "table":
      g.ellipse(0, -u * 0.02, u * 0.3, u * 0.2).fill({ color, alpha: 0.8 });
      g.rect(-u * 0.03, u * 0.14, u * 0.06, u * 0.16).fill({ color, alpha: 0.6 });
      break;
    case "seat":
      g.rect(-u * 0.18, -u * 0.02, u * 0.36, u * 0.12).fill({ color, alpha: 0.8 });
      g.rect(-u * 0.18, -u * 0.26, u * 0.06, u * 0.26).fill({ color, alpha: 0.6 });
      break;
    case "bed":
      g.roundRect(-u * 0.3, -u * 0.18, u * 0.6, u * 0.36, u * 0.06).fill({ color, alpha: 0.55 });
      g.roundRect(-u * 0.26, -u * 0.14, u * 0.2, u * 0.16, u * 0.04).fill({
        color: 0xe8e4da,
        alpha: 0.6,
      });
      break;
    case "shelf":
      g.rect(-u * 0.3, -u * 0.24, u * 0.6, u * 0.48).fill({ color, alpha: 0.3 });
      for (const dy of [-0.08, 0.1]) {
        g.rect(-u * 0.3, u * dy, u * 0.6, u * 0.05).fill({ color, alpha: 0.85 });
      }
      break;
    case "crate":
      g.rect(-u * 0.26, -u * 0.26, u * 0.52, u * 0.52).fill({ color, alpha: 0.5 });
      g.moveTo(-u * 0.26, -u * 0.26)
        .lineTo(u * 0.26, u * 0.26)
        .moveTo(u * 0.26, -u * 0.26)
        .lineTo(-u * 0.26, u * 0.26)
        .stroke({ width: Math.max(1, u * 0.04), color, alpha: 0.9 });
      break;
    case "water":
      for (const dy of [-0.12, 0.02, 0.16]) {
        g.moveTo(-u * 0.28, u * dy)
          .quadraticCurveTo(-u * 0.14, u * (dy - 0.07), 0, u * dy)
          .quadraticCurveTo(u * 0.14, u * (dy + 0.07), u * 0.28, u * dy)
          .stroke({ width: Math.max(1, u * 0.04), color, alpha: 0.8 });
      }
      break;
    case "plain":
      break;
  }
  c.addChild(g);
  return c;
}

/** An exit: a lit doorway in its tile. */
function drawDoor(tx: number, ty: number): Container {
  const c = new Container();
  const [cx, cy] = tileCenter(tx, ty);
  c.position.set(cx, cy);
  const u = TILE_PX;
  const g = new Graphics();
  // Frame, dark opening, and a warm sill glow spilling into the room.
  g.roundRect(-u * 0.34, -u * 0.4, u * 0.68, u * 0.8, u * 0.08).fill({ color: 0x3a2f22 });
  g.roundRect(-u * 0.34, -u * 0.4, u * 0.68, u * 0.8, u * 0.08).stroke({
    width: Math.max(1, u * 0.06),
    color: 0xd8b46a,
    alpha: 0.9,
  });
  g.roundRect(-u * 0.22, -u * 0.3, u * 0.44, u * 0.62, u * 0.06).fill({ color: 0x0d0a07 });
  g.circle(u * 0.14, u * 0.02, u * 0.035).fill({ color: 0xd8b46a, alpha: 0.9 });
  c.addChild(g);
  return c;
}
