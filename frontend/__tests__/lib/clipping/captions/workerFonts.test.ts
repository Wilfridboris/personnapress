/** Story 31.8: the media worker loads the caption fonts (the "caption-fonts" op) before export frames are drawn. */
import { describe, expect, it, vi } from "vitest";
import { createDefaultOperations } from "@/lib/clipping/worker/handler";
import { isMainToWorkerMessage } from "@/lib/clipping/worker/protocol";
import { prepareWorkerCaptionFonts } from "@/lib/clipping/worker/workerOperations";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { CAPTION_FONT_BASE_PATH, CAPTION_FONT_FAMILY, CAPTION_FONT_FILES } from "@/lib/clipping/captions/fonts";
import { fakeAdapter, fakeHandle } from "../fakes";

const context = () => ({ signal: new AbortController().signal, progress: vi.fn() });

describe("bundled caption fonts (CA-6)", () => {
  it("are served from the app's own origin and every file is committed", () => {
    expect(CAPTION_FONT_BASE_PATH).toBe("/fonts/captions/");
    for (const f of CAPTION_FONT_FILES) {
      expect(existsSync(join(__dirname, "..", "..", "..", "..", "public", "fonts", "captions", f.file)), f.file).toBe(true);
    }
    expect(CAPTION_FONT_FILES.filter((f) => f.required).map((f) => f.file)).toEqual([
      "inter-latin-ext-wght-normal.woff2",
      "inter-latin-wght-normal.woff2",
    ]);
  });
});

describe("caption-fonts worker op", () => {
  it("is a known operation", () => {
    expect(isMainToWorkerMessage({ type: "request", requestId: "1", op: "caption-fonts", params: {} })).toBe(true);
  });

  it("runs the injected font preparation and reports progress", async () => {
    const check = { loaded: true as const, sampleWidth: 700, fallbackWidth: 650 };
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()), { prepareCaptionFonts: async () => check });
    const ctx = context();
    await expect(ops["caption-fonts"]({}, ctx)).resolves.toEqual(check);
    expect(ctx.progress).toHaveBeenCalledWith(1);
  });

  it("fails plainly when the worker has no font preparation", async () => {
    const ops = createDefaultOperations(fakeAdapter(fakeHandle()));
    await expect(ops["caption-fonts"]({}, context())).rejects.toMatchObject({ code: "unknown" });
  });

  it("loads every face into the worker scope and measures with the caption font", async () => {
    const added: unknown[] = [];
    const fonts: string[] = [];
    class FakeFace {
      load() {
        return Promise.resolve();
      }
    }
    class FakeOffscreen {
      getContext() {
        return {
          set font(v: string) {
            fonts.push(v);
          },
          measureText: () => ({ width: fonts.at(-1)!.includes(CAPTION_FONT_FAMILY) ? 720 : 680 }),
        };
      }
    }
    const scope = { FontFace: FakeFace, fonts: { add: (f: unknown) => added.push(f) }, OffscreenCanvas: FakeOffscreen };
    await expect(prepareWorkerCaptionFonts(scope)).resolves.toEqual({ loaded: true, sampleWidth: 720, fallbackWidth: 680 });
    expect(added).toHaveLength(CAPTION_FONT_FILES.length);
    // A canvas still measuring the fallback means the font is not in use: refuse.
    class SameWidth {
      getContext() {
        return { font: "", measureText: () => ({ width: 700 }) };
      }
    }
    await expect(
      prepareWorkerCaptionFonts({ FontFace: FakeFace, fonts: { add: () => {} }, OffscreenCanvas: SameWidth }),
    ).rejects.toMatchObject({ code: "unknown" });
    await expect(prepareWorkerCaptionFonts({ FontFace: FakeFace, fonts: { add: () => {} } })).resolves.toEqual({
      loaded: true,
      sampleWidth: null,
      fallbackWidth: null,
    });
  });
});
