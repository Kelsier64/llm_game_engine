// Owns the PixiJS Application and hands the server message stream to the
// animation director (which drives the Board). The renderer tracks the mount
// element, so the grid refits on resize.

import { Application } from "pixi.js";
import { AnimationDirector } from "../anim/director";
import type { ServerMessage } from "../net/protocol";
import { Board, type Inspectable } from "./scene";

export class GameApp {
  readonly app = new Application();
  private readonly board = new Board();
  private readonly director = new AnimationDirector(this.board);

  /** Called when the player clicks a token — inspection only, no authority. */
  set onSelect(handler: (what: Inspectable) => void) {
    this.board.onSelect = handler;
  }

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
    // `resizeTo` only *schedules* a measurement, so app.screen is still Pixi's
    // 800x600 default right after init(). Force the measure now, or the first
    // camera fit sizes the grid for a canvas that doesn't exist and the board
    // renders clipped until the next window resize.
    this.app.resize();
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
