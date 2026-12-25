import { describe, expect, it } from "vitest";
import { probeVideoEncodeMode, readPlanarFloat32 } from "@/lib/clipping/mediabunnyAdapter";
import { writerSpecFor } from "@/lib/clipping/export/exportClip";
import { getClipOutputSpec } from "@/lib/clipping/outputSpec";

const spec = writerSpecFor(getClipOutputSpec("9:16", "1080p"), 30);

describe("probeVideoEncodeMode", () => {
  it("prefers hardware, then any encoder, else unsupported", async () => {
    const answer = (hw: boolean, sw: boolean) => ({
      isConfigSupported: async (c: VideoEncoderConfig) => ({
        supported: c.hardwareAcceleration === "prefer-hardware" ? hw : sw,
      }),
    });
    expect(await probeVideoEncodeMode(spec, answer(true, true))).toBe("hardware");
    expect(await probeVideoEncodeMode(spec, answer(false, true))).toBe("software");
    expect(await probeVideoEncodeMode(spec, answer(false, false))).toBe("unsupported");
    expect(await probeVideoEncodeMode(spec, undefined)).toBe("unsupported");
  });

  it("treats a throwing probe as unsupported and asks for the spec codec and size", async () => {
    const seen: VideoEncoderConfig[] = [];
    const mode = await probeVideoEncodeMode(spec, {
      isConfigSupported: async (c) => {
        seen.push(c);
        throw new TypeError("bad");
      },
    });
    expect(mode).toBe("unsupported");
    expect(seen[0]).toMatchObject({ codec: "avc1.640028", width: 1080, height: 1920, bitrate: 8_000_000, framerate: 30 });
  });
});

describe("readPlanarFloat32", () => {
  it("copies each channel into its own plane", () => {
    const planes = readPlanarFloat32({
      numberOfFrames: 3,
      numberOfChannels: 2,
      copyTo: (dest, { planeIndex }) => dest.fill(planeIndex + 1),
    });
    expect(planes.map((p) => Array.from(p))).toEqual([
      [1, 1, 1],
      [2, 2, 2],
    ]);
  });
});
