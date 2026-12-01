/** Story 31.8: the caption renderer with a recording fake 2D context, fonts loading, and the stored model. */
import { describe, expect, it, vi } from "vitest";
import { buildClipTimeline } from "@/lib/clipping/timeline";
import { fixedRatioMeasurer, layoutCaptions, type CaptionWordInput } from "@/lib/clipping/captions/layout";
import { activeWord, createCanvasMeasurer, drawCaptions, type CaptionContext } from "@/lib/clipping/captions/render";
import { CAPTION_STYLE_LIST, CAPTION_STYLES } from "@/lib/clipping/captions/styles";
import { CAPTION_FONT_FAMILY, CAPTION_FONT_FILES, loadCaptionFonts, type FontScope } from "@/lib/clipping/captions/fonts";
import {
  CAPTION_STYLE_IDS,
  cleanCaptionText,
  correctionsWithin,
  defaultCaptions,
  parseClipCaptions,
  type CaptionStyleId,
} from "@/lib/clipping/captions/model";

type Call = { op: string; args: unknown[]; fill?: unknown; stroke?: unknown; font?: string; shadow?: string };

function recordingContext() {
  const calls: Call[] = [];
  const ctx = {
    font: "",
    fillStyle: "" as unknown,
    strokeStyle: "" as unknown,
    lineWidth: 1,
    lineJoin: "miter",
    textBaseline: "alphabetic",
    textAlign: "start",
    shadowColor: "transparent",
    shadowBlur: 0,
    shadowOffsetX: 0,
    shadowOffsetY: 0,
    save: () => calls.push({ op: "save", args: [] }),
    restore: () => calls.push({ op: "restore", args: [] }),
    scale: (...args: unknown[]) => calls.push({ op: "scale", args }),
    beginPath: () => {},
    roundRect: (...args: unknown[]) => calls.push({ op: "roundRect", args, fill: ctx.fillStyle }),
    fill: () => {},
    fillText: (...args: unknown[]) =>
      calls.push({ op: "fillText", args, fill: ctx.fillStyle, font: ctx.font, shadow: ctx.shadowColor }),
    strokeText: (...args: unknown[]) => calls.push({ op: "strokeText", args, stroke: ctx.strokeStyle }),
    measureText: (text: string) => ({ width: text.length * 10 }),
  };
  return { ctx: ctx as CaptionContext, calls };
}

const words: CaptionWordInput[] = [
  { i: 0, start: 0.0, end: 0.3, text: "one" },
  { i: 1, start: 0.4, end: 0.7, text: "two" },
  { i: 2, start: 0.8, end: 1.1, text: "three" },
];

function layoutFor(style: CaptionStyleId) {
  return layoutCaptions({
    words,
    captions: { ...defaultCaptions(), uppercase: false, style },
    timeline: buildClipTimeline({ start: 0, end: 5 }),
    output: { width: 1080, height: 1920 },
    aspect: "9:16",
    measure: fixedRatioMeasurer(),
  });
}

describe("drawCaptions", () => {
  it("draws nothing outside every cue", () => {
    const { ctx, calls } = recordingContext();
    expect(drawCaptions(ctx, layoutFor("clean"), 4.9)).toBe(-1);
    expect(calls).toEqual([]);
  });

  it("strokes every word before filling, with the style font", () => {
    const { ctx, calls } = recordingContext();
    expect(drawCaptions(ctx, layoutFor("bold_outline"), 0.5)).toBe(0);
    const ops = calls.map((c) => c.op);
    expect(ops.filter((o) => o === "strokeText")).toHaveLength(3);
    expect(ops.lastIndexOf("strokeText")).toBeLessThan(ops.indexOf("fillText"));
    const fill = calls.find((c) => c.op === "fillText")!;
    expect(fill.font).toContain("900");
    expect(fill.font).toContain(CAPTION_FONT_FAMILY);
    expect(ops[0]).toBe("save");
    expect(ops.at(-1)).toBe("restore");
  });

  it("follows time with the word highlight colour (karaoke)", () => {
    const layout = layoutFor("karaoke");
    const hl = CAPTION_STYLES.karaoke.highlight!;
    for (const [t, active] of [[0.1, "one"], [0.5, "two"], [1.0, "three"], [1.4, "three"]] as const) {
      const { ctx, calls } = recordingContext();
      drawCaptions(ctx, layout, t);
      const fills = calls.filter((c) => c.op === "fillText");
      const lit = fills.filter((c) => c.fill === hl.fill).map((c) => c.args[0]);
      expect(lit).toEqual([active]);
    }
  });

  it("draws a box behind the spoken word for the pill style, after the line pill", () => {
    const layout = layoutFor("pop_pill");
    const { ctx, calls } = recordingContext();
    drawCaptions(ctx, layout, 0.5);
    const rects = calls.filter((c) => c.op === "roundRect");
    expect(rects.map((r) => r.fill)).toEqual(["#FFFFFF", "#FFD60A"]);
    const word = layout.cues[0].lines[0].words[1];
    expect(rects[1].args[0]).toBeCloseTo(word.x - 0.12 * layout.cues[0].fontPx, 6);
  });

  it("draws a box per line for boxed styles and no outline", () => {
    const { ctx, calls } = recordingContext();
    drawCaptions(ctx, layoutFor("high_contrast"), 0.2);
    expect(calls.filter((c) => c.op === "roundRect")).toHaveLength(1);
    expect(calls.some((c) => c.op === "strokeText")).toBe(false);
  });

  it("scales from output pixels to the target context", () => {
    const { ctx, calls } = recordingContext();
    drawCaptions(ctx, layoutFor("clean"), 0.2, 0.25);
    expect(calls[1]).toEqual({ op: "scale", args: [0.25, 0.25] });
  });

  it("puts the shadow on text only when the style has no box", () => {
    const { ctx, calls } = recordingContext();
    drawCaptions(ctx, layoutFor("clean"), 0.2);
    expect(calls.find((c) => c.op === "fillText")!.shadow).toBe(CAPTION_STYLES.clean.shadow!.color);
    const pill = recordingContext();
    drawCaptions(pill.ctx, layoutFor("pop_pill"), 0.2);
    expect(pill.calls.find((c) => c.op === "fillText")!.shadow).toBe("transparent");
  });

  it("activeWord returns null between highlight windows", () => {
    const cue = layoutFor("karaoke").cues[0];
    expect(activeWord(cue, 99)).toBeNull();
    expect(activeWord(cue, 0)).toEqual({ line: 0, word: 0 });
  });
});

describe("styles", () => {
  it("has at least six presets, one word highlight and one high contrast, all legible on any footage", () => {
    expect(CAPTION_STYLE_LIST.map((s) => s.id)).toEqual([...CAPTION_STYLE_IDS]);
    expect(CAPTION_STYLE_LIST.length).toBeGreaterThanOrEqual(6);
    expect(CAPTION_STYLE_LIST.some((s) => s.highlight?.kind === "color")).toBe(true);
    expect(CAPTION_STYLE_LIST.some((s) => s.highlight?.kind === "box")).toBe(true);
    for (const s of CAPTION_STYLE_LIST) expect(Boolean(s.stroke) || Boolean(s.box)).toBe(true);
    expect(CAPTION_STYLES.high_contrast.box!.color).toBe("#000000");
    expect(CAPTION_STYLES.high_contrast.fill).toBe("#FFFFFF");
  });
});

describe("createCanvasMeasurer", () => {
  it("measures with the caption font and caches", () => {
    const { ctx } = recordingContext();
    const spy = vi.spyOn(ctx, "measureText");
    const m = createCanvasMeasurer(ctx);
    expect(m("abc", 700, 50)).toBe(30);
    expect(m("abc", 700, 50)).toBe(30);
    expect(spy).toHaveBeenCalledTimes(1);
    expect(ctx.font).toBe(`700 50px "${CAPTION_FONT_FAMILY}", sans-serif`);
  });
});

describe("loadCaptionFonts", () => {
  it("loads every subset from the app origin before adding them, once per scope", async () => {
    const made: { source: string; descriptors: Record<string, string> }[] = [];
    const added: unknown[] = [];
    class FakeFace {
      constructor(public family: string, public source: string, public descriptors: Record<string, string> = {}) {
        made.push({ source, descriptors });
      }
      load() {
        return Promise.resolve(this);
      }
    }
    const scope: FontScope = { FontFace: FakeFace, fonts: { add: (f: never) => added.push(f) } };
    await loadCaptionFonts(scope);
    await loadCaptionFonts(scope);
    expect(made).toHaveLength(CAPTION_FONT_FILES.length);
    expect(added).toHaveLength(CAPTION_FONT_FILES.length);
    for (const m of made) {
      expect(m.source).toMatch(/^url\(\/fonts\/captions\/inter-[a-z-]+-wght-normal\.woff2\) format\("woff2"\)$/);
      expect(m.descriptors.weight).toBe("100 900");
    }
  });

  it("uses document.fonts on the main thread", async () => {
    const added: unknown[] = [];
    class Face {
      load() {
        return Promise.resolve();
      }
    }
    await loadCaptionFonts({ FontFace: Face, document: { fonts: { add: (f: never) => added.push(f) } } });
    expect(added).toHaveLength(CAPTION_FONT_FILES.length);
  });

  it("treats non-Latin subsets as best effort", async () => {
    const added: string[] = [];
    class Face {
      constructor(public family: string, public source: string) {}
      load() {
        return this.source.includes("greek") ? Promise.reject(new Error("404")) : Promise.resolve();
      }
    }
    await loadCaptionFonts({ FontFace: Face, fonts: { add: (f: never) => added.push((f as unknown as Face).source) } });
    expect(added).toHaveLength(CAPTION_FONT_FILES.length - 2);
  });

  it("rejects without FontFace and can retry", async () => {
    const scope: FontScope = {};
    await expect(loadCaptionFonts(scope)).rejects.toThrow();
    const failing: FontScope = {
      FontFace: class {
        load() {
          return Promise.reject(new Error("404"));
        }
      } as unknown as FontScope["FontFace"],
      fonts: { add: () => {} },
    };
    await expect(loadCaptionFonts(failing)).rejects.toThrow("404");
  });
});

describe("caption model", () => {
  it("parses the stored shape and refuses unknown ones", () => {
    expect(parseClipCaptions(null)).toBeNull();
    expect(parseClipCaptions({ v: 2, enabled: true, style: "clean" })).toBeNull();
    expect(parseClipCaptions({ v: 1, enabled: true, style: "comic" })).toBeNull();
    expect(
      parseClipCaptions({ v: 1, enabled: true, style: "clean", position: "side", corrections: { "3": "x", bad: "y", "4": 5 } }),
    ).toEqual({ v: 1, enabled: true, style: "clean", position: "bottom", size: "medium", uppercase: false, corrections: { "3": "x" } });
  });

  it("cleans text like the server", () => {
    expect(cleanCaptionText("a\u0000b‮c  d\n")).toBe("abc d");
    expect(cleanCaptionText("こん")).toBe("こん");
  });

  it("keeps corrections for the clip's words only", () => {
    expect(correctionsWithin({ "1": "a", "5": "b", "10": "c" }, [10, 5])).toEqual({ "5": "b", "10": "c" });
  });
});
