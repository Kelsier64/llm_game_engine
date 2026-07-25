// A serial animation queue. Tasks run one at a time in FIFO order — the next
// starts only when the previous resolves. Movement tweens and snapshot
// applications both go through here, so an end-of-turn snapshot always applies
// *after* the turn's event animations have played out. A failing task is
// swallowed so it can't stall the chain (the next snapshot resyncs anyway).

export class AnimationQueue {
  private tail: Promise<void> = Promise.resolve();

  run(task: () => Promise<void>): void {
    this.tail = this.tail.then(task).catch((err) => {
      console.error("animation task failed", err);
    });
  }

  /** Resolves when the currently-queued tasks have all completed. */
  idle(): Promise<void> {
    return this.tail;
  }
}
