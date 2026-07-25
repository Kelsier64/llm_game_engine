import { describe, expect, it } from "vitest";
import { AnimationQueue } from "../src/anim/queue";

describe("AnimationQueue", () => {
  it("runs tasks serially in FIFO order", async () => {
    const q = new AnimationQueue();
    const order: number[] = [];
    q.run(async () => {
      await Promise.resolve();
      order.push(1);
    });
    q.run(async () => {
      order.push(2);
    });
    await q.idle();
    expect(order).toEqual([1, 2]);
  });

  it("continues after a failing task", async () => {
    const q = new AnimationQueue();
    const order: number[] = [];
    q.run(async () => {
      throw new Error("boom");
    });
    q.run(async () => {
      order.push(2);
    });
    await q.idle();
    expect(order).toEqual([2]);
  });
});
