/**
 * Story 31.8: caption layout engine with the fixed-ratio fake measurer, and
 * the shared fixture the 31.13 Python mirror also reads.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { buildClipTimeline } from "@/lib/clipping/timeline";
import {
  CAPTION_LAYOUT_RULES,
  captionTokens,
  cueIndexAt,
  roundHalfUp,
  fixedRatioMeasurer,
  layoutCaptions,
  type CaptionLayout,
  type CaptionLayoutInput,
  type CaptionWordInput,
} from "@/lib/clipping/captions/layout";
import { CAPTION_STYLE_IDS, type ClipCaptions } from "@/lib/clipping/captions/model";
import { getClipOutputSpec, type ClipAspect } from "@/lib/clipping/outputSpec";

const measure = fixedRatioMeasurer(0.55);

function seq(text: string, start = 0, step = 0.4, len = 0.3, first = 0): CaptionWordInput[] {
  return text.split(" ").map((t, k) => ({
    i: first + k,
    start: Math.round((start + k * step) * 1e6) / 1e6,
    end: Math.round((start + k * step + len) * 1e6) / 1e6,
    text: t,
  }));
}

function cap(o: Partial<ClipCaptions> = {}): ClipCaptions {
  return { v: 1, enabled: true, style: "bold_outline", position: "bottom", size: "medium", uppercase: false, corrections: {}, ...o };
}

function run(words: CaptionWordInput[], o: Partial<CaptionLayoutInput> & { caps?: Partial<ClipCaptions> } = {}): CaptionLayout {
  const aspect = o.aspect ?? "9:16";
  const spec = getClipOutputSpec(aspect, "1080p");
  const last = words.length ? words[words.length - 1].end : 1;
  return layoutCaptions({
    words,
    segmentStarts: o.segmentStarts,
    captions: cap(o.caps),
    timeline: o.timeline ?? buildClipTimeline({ start: 0, end: Math.max(1, last + 1) }),
    output: o.output ?? { width: spec.width, height: spec.height },
    aspect,
    measure: o.measure ?? measure,
  });
}

const texts = (l: CaptionLayout) => l.cues.map((c) => c.lines.map((x) => x.text));

describe("line breaking", () => {
  it("keeps lines within the character limit and at most two lines per cue", () => {
    const words = seq("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen", 0, 0.2, 0.15);
    for (const aspect of ["9:16", "1:1", "16:9"] as ClipAspect[]) {
      for (const size of ["small", "medium", "large"] as const) {
        const layout = run(words, { aspect, caps: { size } });
        const max = CAPTION_LAYOUT_RULES.maxChars[aspect][size];
        const maxWidth = Math.floor(layout.output.width * CAPTION_LAYOUT_RULES.maxLineWidthFraction);
        for (const cue of layout.cues) {
          expect(cue.lines.length).toBeLessThanOrEqual(2);
          for (const line of cue.lines) {
            if (line.words.length > 1) expect(Array.from(line.text).length).toBeLessThanOrEqual(max);
            expect(line.width).toBeLessThanOrEqual(maxWidth + 0.01);
          }
        }
        // Every word appears exactly once, in order.
        expect(layout.cues.flatMap((c) => c.lines.flatMap((l) => l.words.map((w) => w.i)))).toEqual(words.map((w) => w.i));
      }
    }
  });

  it("allows more characters per line on wider outputs", () => {
    const words = seq("a fairly long sentence that needs some room to breathe here", 0, 0.2, 0.15);
    const tall = run(words, { aspect: "9:16" });
    const wide = run(words, { aspect: "16:9" });
    expect(wide.cues.length).toBeLessThan(tall.cues.length);
  });

  it("breaks at segment starts and strong punctuation first", () => {
    const words = seq("It works. Then we ship it", 0, 0.3, 0.25);
    expect(texts(run(words))).toEqual([["It works."], ["Then we ship it"]]);
    const seg = seq("we keep going and going", 0, 0.3, 0.25);
    expect(texts(run(seg, { segmentStarts: [3] }))).toEqual([["we keep going"], ["and going"]]);
  });

  it("starts a new cue after a pause in speech", () => {
    const words: CaptionWordInput[] = [
      { i: 0, start: 0, end: 0.3, text: "Hold" },
      { i: 1, start: 0.35, end: 0.6, text: "on" },
      { i: 2, start: 1.2, end: 1.5, text: "now" },
    ];
    expect(texts(run(words))).toEqual([["Hold on"], ["now"]]);
  });

  it("prefers a line break after a comma once the line is half full", () => {
    const words = seq("Honestly though, this works", 0, 0.2, 0.15);
    expect(texts(run(words))).toEqual([["Honestly though,", "this works"]]);
  });

  it("balances two lines by width", () => {
    const words = seq("this is a reasonably balanced line of text", 0, 0.2, 0.15);
    const [cue] = run(words).cues;
    expect(cue.lines).toHaveLength(2);
    expect(Math.abs(cue.lines[0].width - cue.lines[1].width)).toBeLessThan(200);
  });

  it("merges an orphaned short word back into the previous cue", () => {
    const words = seq("We tried this for years and it never ok Next", 0, 0.3, 0.25);
    const layout = run(words, { aspect: "1:1", segmentStarts: [0, 9], caps: { style: "high_contrast" } });
    expect(texts(layout)).toEqual([["We tried this for", "years and it never ok"], ["Next"]]);
  });

  it("shrinks the font for a word wider than the frame", () => {
    const layout = run([{ i: 0, start: 0, end: 0.5, text: "Pneumonoultramicroscopicsilicovolcanoconiosis" }], { caps: { size: "large" } });
    const [cue] = layout.cues;
    expect(cue.fontPx).toBeLessThan(88);
    expect(cue.lines[0].width).toBeLessThanOrEqual(Math.floor(1080 * 0.84) + 0.01);
  });

  it("keeps numbers and punctuation attached to their word", () => {
    const words: CaptionWordInput[] = [
      { i: 0, start: 0, end: 0.3, text: "Up" },
      { i: 1, start: 0.3, end: 0.6, text: "40" },
      { i: 2, start: 0.6, end: 0.7, text: "%" },
      { i: 3, start: 0.7, end: 0.8, text: "!" },
    ];
    expect(texts(run(words))).toEqual([["Up 40%!"]]);
    const tokens = captionTokens({ words, captions: cap(), timeline: buildClipTimeline({ start: 0, end: 2 }) });
    expect(tokens.map((t) => [t.i, t.text, t.end])).toEqual([[0, "Up", 0.3], [1, "40%!", 0.8]]);
  });

  it("attaches opening punctuation to the next word and leaves symbols like & alone", () => {
    const words: CaptionWordInput[] = [
      { i: 0, start: 0, end: 0.3, text: "said" },
      { i: 1, start: 0.3, end: 0.35, text: "(" },
      { i: 2, start: 0.35, end: 0.6, text: "quietly" },
      { i: 3, start: 0.6, end: 0.65, text: ")" },
      { i: 4, start: 0.7, end: 0.9, text: "rock" },
      { i: 5, start: 0.9, end: 1.0, text: "&" },
      { i: 6, start: 1.0, end: 1.2, text: "roll" },
    ];
    const tokens = captionTokens({ words, captions: cap(), timeline: buildClipTimeline({ start: 0, end: 2 }) });
    expect(tokens.map((t) => [t.i, t.text])).toEqual([[0, "said"], [1, "(quietly)"], [4, "rock"], [5, "&"], [6, "roll"]]);
  });

  it("splits on non-breaking and other Unicode spaces and uppercases with full case mapping", () => {
    const words: CaptionWordInput[] = [{ i: 0, start: 0, end: 0.5, text: "stra\u00dfe\u00a0caf\u00e9" }];
    const tokens = captionTokens({ words, captions: cap({ uppercase: true }), timeline: buildClipTimeline({ start: 0, end: 2 }) });
    expect(tokens.map((t) => t.text)).toEqual(["STRASSE CAF\u00c9"]);
  });

  it("keeps a comma break even when the cue would fit on one wide line", () => {
    const words = seq("Honestly though, this works", 0, 0.2, 0.15);
    expect(texts(run(words, { aspect: "16:9", caps: { size: "small" } }))).toEqual([["Honestly though, this works"]]);
    const long = seq("Honestly though friends, this works", 0, 0.2, 0.15);
    expect(texts(run(long))).toEqual([["Honestly though", "friends, this works"]]);
  });

  it("drops a cue that would have no time and never moves starts backwards", () => {
    const words: CaptionWordInput[] = [
      { i: 0, start: 1.0, end: 1.2, text: "First." },
      { i: 1, start: 1.0, end: 1.2, text: "Same." },
    ];
    const layout = run(words, { timeline: buildClipTimeline({ start: 0, end: 3 }) });
    for (let k = 1; k < layout.cues.length; k++) expect(layout.cues[k].start).toBeGreaterThanOrEqual(layout.cues[k - 1].end);
    for (const cue of layout.cues) expect(cue.end).toBeGreaterThan(cue.start);
  });

  it("rounds half pixels up like the Python mirror must", () => {
    expect(roundHalfUp(498.5)).toBe(499);
    expect(roundHalfUp(-0.5)).toBe(0);
  });

  it("uppercases when asked", () => {
    expect(texts(run(seq("make it loud"), { caps: { uppercase: true } }))).toEqual([["MAKE IT LOUD"]]);
  });
});

describe("timing", () => {
  it("keeps cues in order, never overlapping, within minimum and hold rules", () => {
    const words = seq("one two three four five six seven eight nine ten eleven twelve thirteen", 0, 0.45, 0.3);
    const layout = run(words);
    for (let k = 0; k < layout.cues.length; k++) {
      const cue = layout.cues[k];
      expect(cue.end).toBeGreaterThan(cue.start);
      if (k > 0) expect(cue.start).toBeGreaterThanOrEqual(layout.cues[k - 1].end);
    }
    const last = layout.cues[layout.cues.length - 1];
    expect(last.end).toBeCloseTo(words[words.length - 1].end + CAPTION_LAYOUT_RULES.holdSeconds, 6);
  });

  it("holds a lone short word for the minimum time but never past the next cue or clip end", () => {
    const one = run([{ i: 0, start: 0.2, end: 0.25, text: "Go." }], { timeline: buildClipTimeline({ start: 0, end: 5 }) });
    expect(one.cues[0]).toMatchObject({ start: 0.2, end: 0.8 });
    const clipped = run([{ i: 0, start: 0.2, end: 0.25, text: "Go." }], { timeline: buildClipTimeline({ start: 0, end: 0.5 }) });
    expect(clipped.cues[0].end).toBe(0.5);
  });

  it("splits a cue that would run past the maximum duration", () => {
    const words = seq("slow words one by one", 0, 1.0, 0.9);
    const layout = run(words);
    for (const cue of layout.cues) {
      const first = cue.lines[0].words[0].start;
      const lastWord = cue.lines[cue.lines.length - 1].words.at(-1)!;
      expect(lastWord.start - first).toBeLessThanOrEqual(CAPTION_LAYOUT_RULES.maxCueSeconds);
    }
  });

  it("handles very fast speech: every word gets a highlight window inside its cue", () => {
    const words = seq("a b c d e f g h i j k l m n o p q r s t u v w x y z", 0, 0.05, 0.04);
    const layout = run(words);
    for (const cue of layout.cues) {
      for (const w of cue.lines.flatMap((l) => l.words)) {
        expect(w.start).toBeGreaterThanOrEqual(cue.start);
        expect(w.end).toBeLessThanOrEqual(cue.end);
        expect(w.end).toBeGreaterThanOrEqual(w.start);
      }
    }
  });

  it("highlights each word from its start to the next word's start", () => {
    const [cue] = run(seq("one two three", 0, 0.4, 0.3)).cues;
    expect(cue.lines[0].words.map((w) => [w.start, w.end])).toEqual([[0, 0.4], [0.4, 0.8], [0.8, 1.5]]);
  });

  it("times words on the clip timeline after pause cuts, dropping words in removed gaps", () => {
    const words: CaptionWordInput[] = [
      { i: 0, start: 10.1, end: 10.4, text: "before" },
      { i: 1, start: 11.0, end: 11.3, text: "gone" },
      { i: 2, start: 11.8, end: 12.4, text: "across" },
      { i: 3, start: 13.1, end: 13.4, text: "after" },
    ];
    const timeline = buildClipTimeline({ start: 10, end: 15 }, [{ start: 10, end: 10.5 }, { start: 12.2, end: 15 }]);
    const tokens = captionTokens({ words, captions: cap(), timeline });
    expect(tokens.map((t) => [t.text, t.start, t.end])).toEqual([
      ["before", 0.1, 0.4],
      ["across", 0.5, 0.7],
      ["after", 1.4, 1.7],
    ]);
    // Words outside the trim are dropped too.
    expect(captionTokens({ words, captions: cap(), timeline: buildClipTimeline({ start: 13, end: 14 }) }).map((t) => t.text)).toEqual(["after"]);
  });
});

describe("corrections", () => {
  it("replaces display text, hides words with an empty correction, and keeps timing", () => {
    const words = seq("we use persona press daily", 0, 0.4, 0.35);
    const layout = run(words, { caps: { corrections: { "2": "PersonnaPress", "3": "" } } });
    expect(texts(layout)).toEqual([["we use", "PersonnaPress daily"]]);
    const box = layout.cues[0].lines[1].words.find((w) => w.i === 2)!;
    expect(box.start).toBe(0.8);
    expect(box.end).toBe(1.6); // the hidden word's slot goes to the previous word
  });

  it("collapses whitespace in a correction and keeps it one unit", () => {
    expect(texts(run(seq("gonna win"), { caps: { corrections: { "0": "  going   to " } } }))).toEqual([["going to win"]]);
  });

  it("produces nothing when every word is hidden", () => {
    expect(run(seq("all gone"), { caps: { corrections: { "0": "", "1": "" } } }).cues).toEqual([]);
  });
});

describe("geometry", () => {
  it("places the block in the top, middle or bottom of the frame", () => {
    const words = seq("short line");
    const top = run(words, { caps: { position: "top" } }).cues[0];
    const mid = run(words, { caps: { position: "middle" } }).cues[0];
    const bottom = run(words, { caps: { position: "bottom" } }).cues[0];
    expect(top.lines[0].y).toBeLessThan(mid.lines[0].y);
    expect(mid.lines[0].y).toBeCloseTo(960, 0);
    expect(bottom.lines[0].y).toBeGreaterThan(mid.lines[0].y);
    expect(bottom.lines[0].y + bottom.lineHeight / 2).toBeLessThanOrEqual(1920 * 0.8);
  });

  it("centres each line and spaces words by the measured space", () => {
    const [cue] = run(seq("ab cd")).cues;
    const [line] = cue.lines;
    expect(line.x + line.width / 2).toBeCloseTo(540, 1);
    const [a, b] = line.words;
    expect(b.x - (a.x + a.width)).toBeCloseTo(cue.fontPx * 0.55, 1);
  });

  it("scales font size with the size option", () => {
    const words = seq("size check");
    const px = (size: "small" | "medium" | "large") => run(words, { caps: { size } }).cues[0].fontPx;
    expect(px("small")).toBeLessThan(px("medium"));
    expect(px("medium")).toBeLessThan(px("large"));
  });

  it("is deterministic", () => {
    const words = seq("same input same output every single time", 0, 0.3, 0.25);
    expect(JSON.stringify(run(words))).toBe(JSON.stringify(run(words)));
  });
});

describe("cueIndexAt", () => {
  it("finds the cue for a clip time, half open", () => {
    const layout = run(seq("It works. Then we ship it", 0, 0.3, 0.25));
    expect(cueIndexAt(layout, 0)).toBe(0);
    expect(cueIndexAt(layout, layout.cues[1].start)).toBe(1);
    expect(cueIndexAt(layout, layout.cues[1].end)).toBe(-1);
    expect(cueIndexAt(layout, -1)).toBe(-1);
  });
});

interface Fixture {
  measure_ratio: number;
  style_ids: string[];
  cases: {
    name: string;
    aspect: ClipAspect;
    trim: { start: number; end: number };
    keep_segments: [number, number][] | null;
    words: CaptionWordInput[];
    segment_starts: number[];
    captions: ClipCaptions;
    output: { width: number; height: number };
    expected: CaptionLayout;
  }[];
}

const fixture = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "..", "..", "..", "shared", "fixtures", "clipping", "caption_layout_cases.json"), "utf8"),
) as Fixture;

describe("shared caption fixture", () => {
  it("lists the same style ids", () => {
    expect(fixture.style_ids).toEqual([...CAPTION_STYLE_IDS]);
  });

  it.each(fixture.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const timeline = buildClipTimeline(c.trim, c.keep_segments?.map(([start, end]) => ({ start, end })) ?? null);
    const spec = getClipOutputSpec(c.aspect, "1080p");
    expect(c.output).toEqual({ width: spec.width, height: spec.height });
    const layout = layoutCaptions({
      words: c.words,
      segmentStarts: c.segment_starts,
      captions: c.captions,
      timeline,
      output: c.output,
      aspect: c.aspect,
      measure: fixedRatioMeasurer(fixture.measure_ratio),
    });
    expect(layout).toEqual(c.expected);
  });
});
