import { afterEach, describe, expect, it, vi } from "vitest";
import { fittingVideoBitrate, writerSpecFor } from "@/lib/clipping/export/exportClip";
import { getClipOutputSpec } from "@/lib/clipping/outputSpec";
import { videoMaxBytes, videoMaxLabel } from "@/lib/videoLimit";

afterEach(() => vi.unstubAllEnvs());

describe("the video limit", () => {
  it.each([
    ["", 1_000_000_000, "1 GB"],
    ["50", 50_000_000, "50 MB"],
    ["nonsense", 1_000_000_000, "1 GB"],
    ["-5", 1_000_000_000, "1 GB"],
    ["5000", 1_000_000_000, "1 GB"],
  ])("set to '%s' is %i bytes, %s", (value, bytes, label) => {
    vi.stubEnv("NEXT_PUBLIC_VIDEO_MAX_MB", value);
    expect([videoMaxBytes(), videoMaxLabel()]).toEqual([bytes, label]);
  });
});

describe("the size of an exported clip", () => {
  const spec = getClipOutputSpec("9:16", "1080p");
  const bytes = (seconds: number) => ((writerSpecFor(spec, seconds).videoBitrate + spec.audio.bitrate) * seconds) / 8;

  it("keeps full quality while there is room", () => {
    for (const seconds of [15, 60, 90]) expect(writerSpecFor(spec, seconds).videoBitrate).toBe(8_000_000);
    vi.stubEnv("NEXT_PUBLIC_VIDEO_MAX_MB", "50");
    expect(writerSpecFor(spec, 40).videoBitrate).toBe(8_000_000);
  });

  it("stays well under a small limit up to the longest clip", () => {
    vi.stubEnv("NEXT_PUBLIC_VIDEO_MAX_MB", "50");
    for (const seconds of [45, 60, 90]) expect(bytes(seconds)).toBeLessThanOrEqual(42_500_000);
    expect(writerSpecFor(spec, 90).videoBitrate).toBeGreaterThan(3_500_000);
  });

  it("never asks for a picture of nothing", () => {
    expect(fittingVideoBitrate(spec, 90, 1_000)).toBe(500_000);
  });
});
