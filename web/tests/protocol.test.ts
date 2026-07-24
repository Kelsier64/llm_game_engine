import { describe, expect, it } from "vitest";
import { parseServerMessage } from "../src/net/protocol";

describe("parseServerMessage", () => {
  it("parses a narration frame", () => {
    const m = parseServerMessage('{"type":"narration","text":"You wait.","ok":true}');
    expect(m.type).toBe("narration");
    if (m.type === "narration") {
      expect(m.text).toBe("You wait.");
      expect(m.ok).toBe(true);
    }
  });

  it("parses a snapshot frame with tile arrays intact", () => {
    const raw = JSON.stringify({
      type: "snapshot",
      scene: {
        game_time: "1200-05-01T08:00:00",
        location: { id: "f", name: "Forest", description: "", width: 3, height: 3, blocked: [[1, 1]], theme: null },
        landmarks: [],
        exits: [],
        entities: [],
        inventory: [],
        player: { id: "p", name: "P", description: "", tile: [0, 0], props: {}, prop_meta: {} },
        over: false,
      },
    });
    const m = parseServerMessage(raw);
    expect(m.type).toBe("snapshot");
    if (m.type === "snapshot") {
      expect(m.scene.location.blocked[0]).toEqual([1, 1]);
      expect(m.scene.player.tile).toEqual([0, 0]);
    }
  });

  it("parses an error frame", () => {
    const m = parseServerMessage('{"type":"error","code":"busy","message":"x"}');
    expect(m.type).toBe("error");
    if (m.type === "error") expect(m.code).toBe("busy");
  });
});
