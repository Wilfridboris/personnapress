import { describe, it, expect } from "vitest";
import { metadata as newMetadata } from "@/app/(app)/campaigns/new/layout";
import { metadata as mediaMetadata } from "@/app/(app)/campaigns/new/media/layout";

// Batch 15 browser pass: `campaigns/new` sets a plain title, which passes no
// template down, so the media route spells out the brand suffix itself.
describe("Post my media tab title", () => {
  it("ends with the brand like every other page", () => {
    expect(newMetadata.title).toBe("Write from my notes");
    expect(mediaMetadata.title).toEqual({ absolute: "Post my media | PersonnaPress" });
    expect(mediaMetadata.robots).toEqual({ index: false });
  });
});
