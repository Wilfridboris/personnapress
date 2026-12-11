import { describe, it, expect, beforeEach } from "vitest";
import {
  clearStagedItems,
  EXPIRED_MESSAGE,
  readStagedItems,
  stagingStorageKey,
  writeStagedItems,
  type StoredStagedItem,
} from "@/lib/mediaStagingSession";

const NOW = Date.parse("2026-12-11T12:00:00Z");

function item(over: Partial<StoredStagedItem> = {}): StoredStagedItem {
  return {
    key: "k1",
    kind: "image",
    name: "a.jpg",
    status: "ready",
    token: "tok-1",
    uploadToken: null,
    stagedId: "s1",
    previewUrl: "https://cdn/a.jpg",
    expiresAt: "2026-12-12T11:00:00Z",
    durationSeconds: null,
    width: null,
    height: null,
    ...over,
  };
}

beforeEach(() => sessionStorage.clear());

describe("media staging session", () => {
  it("keeps the batch per Client in upload order", () => {
    writeStagedItems("c1", [item(), item({ key: "k2", token: "tok-2", stagedId: "s2", name: "b.png" })]);
    writeStagedItems("c2", [item({ key: "other" })]);
    expect(readStagedItems("c1", NOW).items.map((i) => i.name)).toEqual(["a.jpg", "b.png"]);
    expect(readStagedItems("c2", NOW).items.map((i) => i.key)).toEqual(["other"]);
  });

  it("splits out expired files", () => {
    writeStagedItems("c1", [item(), item({ key: "old", name: "old.mp4", kind: "video", expiresAt: "2026-12-11T11:59:00Z" })]);
    const { items, expired } = readStagedItems("c1", NOW);
    expect(items.map((i) => i.key)).toEqual(["k1"]);
    expect(expired.map((i) => i.name)).toEqual(["old.mp4"]);
    expect(EXPIRED_MESSAGE).toBe("This file expired. Add it again.");
  });

  it("keeps a video still being checked, with its upload token", () => {
    writeStagedItems("c1", [item({ kind: "video", status: "processing", token: null, uploadToken: "up-1", previewUrl: null })]);
    expect(readStagedItems("c1", NOW).items[0]).toMatchObject({ status: "processing", uploadToken: "up-1" });
  });

  it("ignores broken or forged entries", () => {
    sessionStorage.setItem(
      stagingStorageKey("c1"),
      JSON.stringify({
        v: 1,
        items: [item(), { key: "x" }, item({ key: "k3", status: "ready", token: null }), item({ key: "k4", kind: "image", status: "processing", token: null, uploadToken: "u" })],
      }),
    );
    expect(readStagedItems("c1", NOW).items.map((i) => i.key)).toEqual(["k1"]);
    sessionStorage.setItem(stagingStorageKey("c1"), "{not json");
    expect(readStagedItems("c1", NOW)).toEqual({ items: [], expired: [] });
  });

  it("clears the batch", () => {
    writeStagedItems("c1", [item()]);
    clearStagedItems("c1");
    expect(sessionStorage.getItem(stagingStorageKey("c1"))).toBeNull();
  });
});
