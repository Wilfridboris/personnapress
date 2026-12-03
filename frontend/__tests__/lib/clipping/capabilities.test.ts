import { describe, expect, it, vi } from "vitest";
import {
  checkFailedSupport,
  supportsModuleWorker,
  createBrowserCodecEnvironment,
  decideClippingSupport,
  detectClippingCapabilities,
  isMobileNavigator,
  type ClippingCapabilities,
} from "@/lib/clipping/capabilities";
import { getClipOutputSpec } from "@/lib/clipping/outputSpec";
import { fakeEnvironment } from "./fakes";

const FULL: ClippingCapabilities = {
  webCodecs: true,
  worker: true,
  offscreenCanvas: true,
  mobile: false,
  videoDecode: true,
  audioDecode: true,
  videoEncode: {
    "1080p": { supported: true, hardware: true },
    "720p": { supported: true, hardware: true },
  },
  audioEncode: true,
  hardwareEncoder: true,
};

function caps(overrides: Partial<ClippingCapabilities>): ClippingCapabilities {
  return { ...FULL, ...overrides };
}

const BANNED = /[—–]|--|[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;

describe("detectClippingCapabilities", () => {
  it("reports full support with hardware encoders", async () => {
    const result = await detectClippingCapabilities(fakeEnvironment());
    expect(result).toEqual(FULL);
  });

  it("probes H.264 encode at 1080x1920 and 720x1280 with and without hardware preference", async () => {
    const encode = vi.fn(async (config: VideoEncoderConfig) => {
      return !(config.hardwareAcceleration === "prefer-hardware" && config.width === 1080);
    });
    const result = await detectClippingCapabilities(
      fakeEnvironment({ isVideoEncoderConfigSupported: encode }),
    );
    const sizes = encode.mock.calls.map(([c]) => `${c.width}x${c.height}:${c.hardwareAcceleration}`);
    expect(sizes.sort()).toEqual([
      "1080x1920:no-preference",
      "1080x1920:prefer-hardware",
      "720x1280:no-preference",
      "720x1280:prefer-hardware",
    ]);
    expect(encode.mock.calls[0][0].codec).toBe("avc1.640028");
    expect(result.videoEncode["1080p"]).toEqual({ supported: true, hardware: false });
    expect(result.videoEncode["720p"]).toEqual({ supported: true, hardware: true });
    expect(result.hardwareEncoder).toBe(true);
  });

  it("probes AAC decode and encode at the output audio settings", async () => {
    const audioDecode = vi.fn(async () => true);
    const audioEncode = vi.fn(async () => true);
    await detectClippingCapabilities(
      fakeEnvironment({
        isAudioDecoderConfigSupported: audioDecode,
        isAudioEncoderConfigSupported: audioEncode,
      }),
    );
    expect(audioDecode).toHaveBeenCalledWith(
      expect.objectContaining({ codec: "mp4a.40.2", sampleRate: 48000, numberOfChannels: 2 }),
    );
    expect(audioEncode).toHaveBeenCalledWith(
      expect.objectContaining({ codec: "mp4a.40.2", bitrate: 128000 }),
    );
  });

  it("skips every probe when WebCodecs is missing", async () => {
    const probe = vi.fn(async () => true);
    const result = await detectClippingCapabilities(
      fakeEnvironment({
        hasWebCodecs: false,
        isVideoDecoderConfigSupported: probe,
        isVideoEncoderConfigSupported: probe,
        isAudioDecoderConfigSupported: probe,
        isAudioEncoderConfigSupported: probe,
      }),
    );
    expect(probe).not.toHaveBeenCalled();
    expect(result.webCodecs).toBe(false);
    expect(result.videoDecode).toBe(false);
    expect(result.hardwareEncoder).toBe(false);
  });

  it("counts a configuration as supported when only the hardware probe succeeds", async () => {
    const result = await detectClippingCapabilities(
      fakeEnvironment({
        isVideoEncoderConfigSupported: async (c) => c.hardwareAcceleration === "prefer-hardware",
      }),
    );
    expect(result.videoEncode["1080p"]).toEqual({ supported: true, hardware: true });
    expect(decideClippingSupport(result).status).toBe("full");
  });

  it("treats a throwing probe as unsupported", async () => {
    const result = await detectClippingCapabilities(
      fakeEnvironment({
        isAudioEncoderConfigSupported: async () => {
          throw new TypeError("bad config");
        },
      }),
    );
    expect(result.audioEncode).toBe(false);
  });

  it("treats a probe that never settles as unsupported after the timeout", async () => {
    const result = await detectClippingCapabilities(
      fakeEnvironment({ isVideoDecoderConfigSupported: () => new Promise<boolean>(() => {}) }),
      20,
    );
    expect(result.videoDecode).toBe(false);
    expect(result.audioDecode).toBe(true);
  });
});

describe("decideClippingSupport", () => {
  it("full support defaults to local export with a hardware encoder", () => {
    const d = decideClippingSupport(FULL);
    expect(d).toMatchObject({ status: "full", preferredExport: "local", localQuality: "1080p" });
  });

  it("full support without a hardware encoder defaults to cloud export", () => {
    const d = decideClippingSupport(
      caps({
        hardwareEncoder: false,
        videoEncode: {
          "1080p": { supported: true, hardware: false },
          "720p": { supported: true, hardware: false },
        },
      }),
    );
    expect(d).toMatchObject({ status: "full", preferredExport: "cloud" });
  });

  it("falls back to 720p local output when only 720p encodes", () => {
    const d = decideClippingSupport(
      caps({
        videoEncode: {
          "1080p": { supported: false, hardware: false },
          "720p": { supported: true, hardware: true },
        },
      }),
    );
    expect(d).toMatchObject({ status: "full", localQuality: "720p", preferredExport: "local" });
  });

  it.each([
    ["no_video_encode", { videoEncode: { "1080p": { supported: false, hardware: false }, "720p": { supported: false, hardware: false } } }],
    ["no_audio_encode", { audioEncode: false }],
    ["no_offscreen_canvas", { offscreenCanvas: false }],
  ] as const)("no local export when %s", (reason, overrides) => {
    const d = decideClippingSupport(caps(overrides as Partial<ClippingCapabilities>));
    expect(d.status).toBe("local_export_unavailable");
    if (d.status === "local_export_unavailable") {
      expect(d.reason).toBe(reason);
      // The cause only: what to do instead comes from localExportUnavailableCopy.
      expect(d.message).not.toMatch(/cloud/i);
      expect(d.message).toMatch(/^This (computer|browser) cannot .+\.$/);
      expect(d.message).not.toMatch(BANNED);
    }
  });

  it.each([
    ["mobile_device", { mobile: true }],
    ["no_webcodecs", { webCodecs: false }],
    ["no_worker", { worker: false }],
    ["no_video_decode", { videoDecode: false }],
    ["no_audio_decode", { audioDecode: false }],
  ] as const)("unsupported when %s, naming what is needed", (reason, overrides) => {
    const d = decideClippingSupport(caps(overrides));
    expect(d.status).toBe("unsupported");
    if (d.status === "unsupported") {
      expect(d.reason).toBe(reason);
      expect(d.message).toContain("a current desktop version of Chrome or Edge");
      expect(d.message).not.toMatch(BANNED);
    }
  });

  it("defaults to local only at a quality a hardware encoder covers", () => {
    const d = decideClippingSupport(
      caps({
        videoEncode: {
          "1080p": { supported: true, hardware: false },
          "720p": { supported: true, hardware: true },
        },
      }),
    );
    expect(d).toMatchObject({ status: "full", preferredExport: "local", localQuality: "720p" });
  });

  it("checkFailedSupport is unsupported with a plain message", () => {
    const d = checkFailedSupport();
    expect(d).toMatchObject({ status: "unsupported", reason: "check_failed" });
    if (d.status === "unsupported") {
      expect(d.message).toContain("could not be checked");
      expect(d.message).not.toMatch(BANNED);
    }
  });

  it("a phone is unsupported even when WebCodecs works", () => {
    const d = decideClippingSupport(caps({ mobile: true }));
    expect(d).toMatchObject({ status: "unsupported", reason: "mobile_device" });
  });
});

describe("isMobileNavigator", () => {
  it.each([
    [{ userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)" }, true],
    [{ userAgent: "Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile" }, true],
    [{ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", maxTouchPoints: 5 }, true],
    [{ userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", maxTouchPoints: 0 }, false],
    [{ userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/142", userAgentData: { mobile: false } }, false],
    [{ userAgent: "", userAgentData: { mobile: true } }, true],
    [{ userAgent: "Mozilla/5.0 (Linux; Android 14) desktop mode", maxTouchPoints: 5 }, true],
    [{ userAgent: "Mozilla/5.0 (X11; Linux x86_64)", maxTouchPoints: 10 }, false],
    [{ userAgent: "Mozilla/5.0 (X11; CrOS x86_64 15000)", maxTouchPoints: 10 }, false],
    [undefined, false],
  ])("%j is mobile: %s", (nav, expected) => {
    expect(isMobileNavigator(nav)).toBe(expected);
  });
});

describe("createBrowserCodecEnvironment", () => {
  it("reads WebCodecs globals and their isConfigSupported results", async () => {
    const scope = {
      VideoDecoder: Object.assign(function () {}, {
        isConfigSupported: async () => ({ supported: true }),
      }),
      VideoEncoder: Object.assign(function () {}, {
        isConfigSupported: async () => ({ supported: false }),
      }),
      AudioDecoder: Object.assign(function () {}, {
        isConfigSupported: async () => ({ supported: true }),
      }),
      AudioEncoder: Object.assign(function () {}, {
        isConfigSupported: async () => ({}),
      }),
      Worker: class {
        constructor(_url: string, options: WorkerOptions) {
          void options.type;
        }
        terminate() {}
      },
      navigator: { userAgent: "Windows Chrome" },
    } as unknown as typeof globalThis;
    const env = createBrowserCodecEnvironment(scope);
    expect(env.hasWebCodecs).toBe(true);
    expect(env.hasWorker).toBe(true);
    expect(env.hasOffscreenCanvas).toBe(false);
    expect(env.isMobile).toBe(false);
    const cfg = { codec: "x" } as never;
    expect(await env.isVideoDecoderConfigSupported(cfg)).toBe(true);
    expect(await env.isVideoEncoderConfigSupported(cfg)).toBe(false);
    expect(await env.isAudioEncoderConfigSupported(cfg)).toBe(false);
  });

  it("reports no WebCodecs in jsdom", () => {
    expect(createBrowserCodecEnvironment().hasWebCodecs).toBe(false);
  });
});

describe("supportsModuleWorker", () => {
  it("is true when the Worker constructor reads the type option", () => {
    const terminate = vi.fn();
    class ModuleWorker {
      constructor(_url: string, options: WorkerOptions) {
        void options.type;
      }
      terminate = terminate;
    }
    expect(supportsModuleWorker({ Worker: ModuleWorker } as unknown as typeof globalThis)).toBe(true);
    expect(terminate).toHaveBeenCalled();
  });

  it("is false for classic-only workers, a missing Worker, or a throwing constructor that never reads type", () => {
    class ClassicWorker {
      terminate() {}
    }
    class Throwing {
      constructor() {
        throw new Error("blocked");
      }
    }
    expect(supportsModuleWorker({ Worker: ClassicWorker } as unknown as typeof globalThis)).toBe(false);
    expect(supportsModuleWorker({} as typeof globalThis)).toBe(false);
    expect(supportsModuleWorker({ Worker: Throwing } as unknown as typeof globalThis)).toBe(false);
  });
});

describe("getClipOutputSpec", () => {
  it("defines H.264 and AAC output for every aspect and quality", () => {
    expect(getClipOutputSpec()).toMatchObject({
      aspect: "9:16",
      quality: "1080p",
      width: 1080,
      height: 1920,
      frameRate: 30,
      container: "mp4",
      fastStart: true,
      video: { codec: "avc", codecString: "avc1.640028" },
      audio: { codec: "aac", codecString: "mp4a.40.2", sampleRate: 48000, numberOfChannels: 2 },
    });
    expect(getClipOutputSpec("1:1", "720p")).toMatchObject({ width: 720, height: 720 });
    expect(getClipOutputSpec("16:9", "1080p")).toMatchObject({ width: 1920, height: 1080 });
    for (const q of ["1080p", "720p"] as const) {
      for (const a of ["9:16", "1:1", "16:9"] as const) {
        const s = getClipOutputSpec(a, q);
        expect(s.width % 2).toBe(0);
        expect(s.height % 2).toBe(0);
      }
    }
  });

  it("rejects an unknown output", () => {
    expect(() => getClipOutputSpec("4:5" as never)).toThrow(RangeError);
  });
});
