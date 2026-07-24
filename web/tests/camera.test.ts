import { describe, expect, it } from "vitest";
import { fitCamera, tileCenter } from "../src/render/camera";
import { TILE_PX } from "../src/render/constants";

describe("fitCamera", () => {
  it("fits a square grid to the shorter axis and centers on the other", () => {
    const cam = fitCamera(10, 10, 800, 600, 0);
    expect(cam.scale).toBeCloseTo(600 / (10 * TILE_PX));
    expect(cam.offsetY).toBeCloseTo(0); // height-limited
    expect(cam.offsetX).toBeGreaterThan(0); // slack centered horizontally
  });

  it("is width-limited for a wide grid", () => {
    const cam = fitCamera(20, 5, 800, 400, 0);
    expect(cam.scale).toBeCloseTo(800 / (20 * TILE_PX));
    expect(cam.offsetX).toBeCloseTo(0);
    expect(cam.offsetY).toBeGreaterThan(0);
  });
});

describe("tileCenter", () => {
  it("returns the pixel center of a tile", () => {
    expect(tileCenter(0, 0, 32)).toEqual([16, 16]);
    expect(tileCenter(2, 3, 32)).toEqual([80, 112]);
  });
});
