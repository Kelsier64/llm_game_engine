// Draws a SceneSnapshot into a layered Pixi container tree. Phase B is
// snapshot-driven: each render wipes and redraws (fine at these grid sizes).
// Tweening/animation from the event stream lands in Phase C via the `fx` layer.

import { Container, Graphics, Text, TextStyle } from "pixi.js";
import type { SceneSnapshot, PropValue } from "../net/protocol";
import type { Camera } from "./camera";
import { tileCenter } from "./camera";
import { drawToken } from "./entityToken";
import { resolveLandmark, resolveToken } from "./spriteMap";
import { theme } from "./themes";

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

export class SceneRenderer {
  readonly root = new Container();
  private readonly floor = new Container();
  private readonly features = new Container();
  private readonly tokens = new Container();
  readonly fx = new Container(); // reserved for Phase C effects

  constructor() {
    this.root.addChild(this.floor, this.features, this.tokens, this.fx);
  }

  render(scene: SceneSnapshot, camera: Camera): void {
    this.root.scale.set(camera.scale);
    this.root.position.set(camera.offsetX, camera.offsetY);
    this.wipe(this.floor);
    this.wipe(this.features);
    this.wipe(this.tokens);
    this.drawFloor(scene, camera.tile);
    this.drawFeatures(scene, camera.tile);
    this.drawTokens(scene, camera.tile);
  }

  private wipe(layer: Container): void {
    for (const child of layer.removeChildren()) child.destroy({ children: true });
  }

  private drawFloor(scene: SceneSnapshot, tile: number): void {
    const loc = scene.location;
    const th = theme(loc.theme);
    const blocked = new Set(loc.blocked.map(([x, y]) => `${x},${y}`));

    const cells = new Graphics();
    for (let y = 0; y < loc.height; y++) {
      for (let x = 0; x < loc.width; x++) {
        const wall = blocked.has(`${x},${y}`);
        const color = wall ? th.wall : (x + y) % 2 === 0 ? th.floor : th.floorAlt;
        cells.rect(x * tile, y * tile, tile, tile).fill(color);
      }
    }
    this.floor.addChild(cells);

    const grid = new Graphics();
    for (let x = 0; x <= loc.width; x++) grid.moveTo(x * tile, 0).lineTo(x * tile, loc.height * tile);
    for (let y = 0; y <= loc.height; y++) grid.moveTo(0, y * tile).lineTo(loc.width * tile, y * tile);
    grid.stroke({ color: th.grid, pixelLine: true, alpha: 0.3 });
    this.floor.addChild(grid);
  }

  private drawFeatures(scene: SceneSnapshot, tile: number): void {
    for (const lm of scene.landmarks) {
      const [x, y] = lm.anchor;
      const { color } = resolveLandmark(lm.name);
      const marker = new Graphics()
        .roundRect(x * tile + tile * 0.12, y * tile + tile * 0.12, tile * 0.76, tile * 0.76, tile * 0.16)
        .stroke({ width: Math.max(1, tile * 0.05), color, alpha: 0.7 });
      this.features.addChild(marker);
      const label = caption(lm.name, tile * 0.24, 0xaab0c2);
      const [cx] = tileCenter(x, y, tile);
      label.position.set(cx, y * tile + tile * 0.88);
      this.features.addChild(label);
    }

    for (const ex of scene.exits) {
      const [x, y] = ex.position;
      const door = new Graphics()
        .rect(x * tile + tile * 0.16, y * tile + tile * 0.16, tile * 0.68, tile * 0.68)
        .fill({ color: 0x3a2f22, alpha: 0.85 })
        .stroke({ width: Math.max(1, tile * 0.07), color: 0xd8b46a });
      this.features.addChild(door);
      const label = caption(`→ ${ex.to_name}`, tile * 0.22, 0xe0c98a);
      const [cx] = tileCenter(x, y, tile);
      label.position.set(cx, y * tile + tile * 0.86);
      this.features.addChild(label);
    }
  }

  private drawTokens(scene: SceneSnapshot, tile: number): void {
    for (const e of scene.entities) {
      if (!e.tile) continue;
      const style = resolveToken({ kind: e.kind, tags: e.tags, name: e.name, props: e.props });
      const token = drawToken(style, {
        tile,
        label: e.name,
        dead: Boolean(e.props.dead),
        bound: Boolean(e.props.immobilized || e.props.bound),
      });
      const [cx, cy] = tileCenter(e.tile[0], e.tile[1], tile);
      token.position.set(cx, cy);
      this.tokens.addChild(token);
    }

    const p = scene.player;
    if (p.tile) {
      const style = resolveToken({ kind: "character", tags: [], name: p.name, props: p.props, isPlayer: true });
      const token = drawToken(style, { tile, label: p.name, hp: hpBar(p.props) });
      const [cx, cy] = tileCenter(p.tile[0], p.tile[1], tile);
      token.position.set(cx, cy);
      this.tokens.addChild(token);
    }
  }
}
