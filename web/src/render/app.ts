// Owns the PixiJS Application and hands the server message stream to the
// animation director (which drives the Board). The renderer tracks the mount
// element, so the grid refits on resize.

import { Application } from "pixi.js";
import { AnimationDirector } from "../anim/director";
import type { ServerMessage } from "../net/protocol";
import { Board } from "./scene";

export class GameApp {
  readonly app = new Application();
  private readonly board = new Board();
  private readonly director = new AnimationDirector(this.board);

  async init(mount: HTMLElement): Promise<void> {
    await this.app.init({
      background: 0x0f1014,
      antialias: false,
      resizeTo: mount,
      resolution: window.devicePixelRatio || 1,
      autoDensity: true,
    });
    mount.appendChild(this.app.canvas);
    this.app.stage.addChild(this.board.root);
    this.board.ticker = this.app.ticker;
    this.board.setViewport(this.app.screen.width, this.app.screen.height);
    this.app.renderer.on("resize", () =>
      this.board.setViewport(this.app.screen.width, this.app.screen.height),
    );
  }

  handle(message: ServerMessage): void {
    this.director.handle(message);
  }

  // Tear down the WebGL context + ticker when leaving a game, so repeated
  // menu round-trips don't leak contexts (browsers cap ~16).
  destroy(): void {
    this.app.destroy(true, { children: true });
  }
}
