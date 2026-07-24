// Owns the PixiJS Application and repaints the scene on new snapshots or on
// canvas resize. The renderer tracks the mount element (`resizeTo`), so the
// grid always refits when the window changes.

import { Application } from "pixi.js";
import type { SceneSnapshot } from "../net/protocol";
import { fitCamera } from "./camera";
import { SceneRenderer } from "./scene";

export class GameApp {
  readonly app = new Application();
  private readonly scene = new SceneRenderer();
  private last: SceneSnapshot | null = null;

  async init(mount: HTMLElement): Promise<void> {
    await this.app.init({
      background: 0x0f1014,
      antialias: false,
      resizeTo: mount,
      resolution: window.devicePixelRatio || 1,
      autoDensity: true,
    });
    mount.appendChild(this.app.canvas);
    this.app.stage.addChild(this.scene.root);
    this.app.renderer.on("resize", () => this.repaint());
  }

  render(snapshot: SceneSnapshot): void {
    this.last = snapshot;
    this.repaint();
  }

  private repaint(): void {
    if (!this.last) return;
    const { width, height } = this.app.screen;
    const cam = fitCamera(this.last.location.width, this.last.location.height, width, height);
    this.scene.render(this.last, cam);
  }
}
