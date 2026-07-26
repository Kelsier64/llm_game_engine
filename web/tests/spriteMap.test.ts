import { describe, expect, it } from "vitest";
import { initial, resolveLandmark, resolveToken } from "../src/render/spriteMap";

const GOLD = 0xe0b83a;
const STEEL = 0xc2c8d2;
const BROWN = 0x9c7748;
const AMBER = 0xd39a4a;

describe("resolveToken", () => {
  it("marks the player as a gold @ circle", () => {
    const t = resolveToken({ kind: "character", tags: [], name: "Hero", props: {}, isPlayer: true });
    expect(t.glyph).toBe("@");
    expect(t.shape).toBe("circle");
  });

  it("draws characters as circles", () => {
    const t = resolveToken({ kind: "character", tags: [], name: "Gorm", props: {} });
    expect(t.shape).toBe("circle");
    expect(t.glyph).toBe("G");
  });

  it("lets props.sprite win over tags and kind", () => {
    const t = resolveToken({ kind: "item", tags: ["weapon"], name: "Whatsit", props: { sprite: "chest" } });
    expect(t.color).toBe(BROWN);
    expect(t.shape).toBe("square");
    expect(t.glyph).toBe("W");
  });

  it("lets a tag win over name and kind", () => {
    const t = resolveToken({ kind: "item", tags: ["weapon"], name: "Whatsit", props: {} });
    expect(t.color).toBe(STEEL);
  });

  it("falls back to a name keyword", () => {
    const t = resolveToken({ kind: "item", tags: [], name: "Mug of Ale", props: {} });
    expect(t.color).toBe(AMBER);
    expect(t.shape).toBe("square");
    expect(t.glyph).toBe("M");
  });

  it("matches the 'key' tag to gold", () => {
    const t = resolveToken({ kind: "item", tags: ["key"], name: "Brass Key", props: {} });
    expect(t.color).toBe(GOLD);
  });

  it("always renders an unknown kind as a lettered token", () => {
    const t = resolveToken({ kind: "gizmo", tags: [], name: "zztop", props: {} });
    expect(t.glyph).toBe("Z");
    expect(t.shape).toBe("square");
  });
});

describe("resolveLandmark", () => {
  it("picks a pictogram from the landmark's name", () => {
    expect(resolveLandmark("the soot-black hearth").icon).toBe("hearth");
    expect(resolveLandmark("corner_table").icon).toBe("table");
    expect(resolveLandmark("bar").icon).toBe("counter");
    expect(resolveLandmark("stacked crates").icon).toBe("crate");
  });

  it("still renders something for an unknown landmark", () => {
    const lm = resolveLandmark("orrery");
    expect(lm.icon).toBe("plain");
    expect(lm.glyph).toBe("O");
  });
});

describe("initial", () => {
  it("uppercases the first alphanumeric", () => {
    expect(initial("  brass key")).toBe("B");
    expect(initial("42 things")).toBe("4");
    expect(initial("···")).toBe("?");
  });
});
