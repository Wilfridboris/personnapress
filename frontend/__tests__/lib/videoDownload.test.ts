import { describe, it, expect } from "vitest";
import { videoDownloadUrl } from "@/lib/videoDownload";
import { videoDay, videoDeletedLine, videoDeletesLine } from "@/lib/videoAssets";

describe("videoDownloadUrl (Story 36-9)", () => {
  it("saves the file under the name it was uploaded with", () => {
    expect(videoDownloadUrl({ url: "https://s/c/1.mov", filename: "My day.mov" })).toBe("https://s/c/1.mov?download=My+day.mov");
  });

  it("takes the ending from the stored file when the name has none, or there is no name", () => {
    expect(videoDownloadUrl({ url: "https://s/c/1.mov?v=2", filename: "My day" })).toBe("https://s/c/1.mov?v=2&download=My+day.mov");
    expect(videoDownloadUrl({ url: "https://s/c/1.mp4", filename: null })).toBe("https://s/c/1.mp4?download=video.mp4");
  });

  it("has nothing for a deleted video", () => {
    expect(videoDownloadUrl({ url: null, filename: "a.mp4" })).toBeNull();
  });
});

describe("the days of a video (Story 36-9)", () => {
  it("reads a day as 26 Dec 2026, also without a zone", () => {
    expect(videoDay("2026-12-26T12:00:00Z")).toBe("26 Dec 2026");
    expect(videoDay("2026-12-26T12:00:00")).toBe("26 Dec 2026");
  });

  it("does without a day it cannot read", () => {
    for (const bad of [null, undefined, "", "soon"]) {
      expect(videoDay(bad)).toBeNull();
      expect(videoDeletedLine(bad)).toBe("Deleted.");
      expect(videoDeletesLine(bad)).toBeNull();
    }
  });
});
