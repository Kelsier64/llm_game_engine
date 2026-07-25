// Promise-based tweening on the Pixi ticker. A tween resolves when it reaches
// its duration, so animation code can `await` a move and the queue stays in
// order. If the ticker is unavailable, callers should just apply the end state.

import type { Ticker } from "pixi.js";

export function easeInOut(t: number): number {
  return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
}

export function tween(
  ticker: Ticker,
  durationMs: number,
  onUpdate: (progress: number) => void,
): Promise<void> {
  return new Promise((resolve) => {
    if (durationMs <= 0) {
      onUpdate(1);
      resolve();
      return;
    }
    let elapsed = 0;
    const step = (t: Ticker) => {
      elapsed += t.deltaMS;
      const p = Math.min(1, elapsed / durationMs);
      onUpdate(p);
      if (p >= 1) {
        ticker.remove(step);
        resolve();
      }
    };
    ticker.add(step);
  });
}
