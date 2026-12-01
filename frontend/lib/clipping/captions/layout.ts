/**
 * Caption layout (Story 31.8): pure and deterministic, the ONE computation the
 * browser preview, the browser export (31.9) and the cloud renderer (31.13,
 * a Python mirror tested against `shared/fixtures/clipping/caption_layout_cases.json`)
 * use. Drawing is a thin step on top (`render.ts`). Font metrics come from an
 * injected measurer, so tests use a fake one and the browser uses the canvas.
 *
 * Algorithm (re-implement exactly; every rounding is named):
 *
 * Rounding: `roundHalfUp(v) = floor(v + 0.5)` for whole pixels, `round2(v) =
 * floor(v * 100 + 0.5) / 100` for positions, `roundTime` (whole microseconds,
 * half up) for times. Never Python `round()` (half to even).
 *
 * 1. Tokens. Words sorted by transcript index `i`. Display text = the
 *    correction for `String(i)` when present, else `text`; split on the
 *    whitespace set WHITESPACE (listed explicitly below so the Python mirror
 *    matches) and re-joined with one ASCII space; upper-cased with
 *    `toUpperCase()` (Python `str.upper()`, full case mapping, "ß" to "SS")
 *    when `uppercase` is on. Characters are counted as code points. An
 *    empty result hides the word. Timing: `mapSourceRangeToClip(timeline,
 *    {start, end})` (CA-3); no kept part drops the word (it lies in a removed
 *    pause or outside the trim); otherwise start = first part start, end = last
 *    part end (a word straddling a cut spans both sides; its timing never
 *    changes otherwise). Attachment, by Unicode general category of every
 *    code point (Python `unicodedata.category`): a token made only of opening
 *    punctuation (Ps, Pi) is held and prefixed to the NEXT token without a
 *    space (the token keeps the opener's index and the earlier start); a token
 *    made only of closing punctuation (Pe, Pf) or of the characters
 *    `. , ; : ! ?`, U+2026, `%`, U+2030, U+00B0, `'` and `"` is appended to
 *    the PREVIOUS token without a space (its end extends the previous end).
 *    Anything else (`&`, `@`, `+`, dashes) is its own token. A held opener
 *    with no next token is its own. A token starts a segment when its first
 *    word index is a segment `first_word`.
 * 2. Sizes. Base font px = roundHalfUp(min(W, H) * FONT_FRACTION[size] *
 *    style.sizeScale). Max line width = floor(W * MAX_LINE_WIDTH_FRACTION).
 *    Max characters per line = MAX_CHARS[aspect][size]. Characters are counted
 *    as code points of the joined line ("a b" is 3).
 * 3. Cues (greedy, in order). A new cue starts before token t when the current
 *    cue is not empty and (a) t starts a segment, or (b) t.start - previous end
 *    >= GAP_BREAK_SECONDS, or (c) the previous token ends with strong
 *    punctuation (`.`, `?`, `!`, the ellipsis, optionally followed by closing
 *    quotes or brackets), or (d) t.end - cue start > MAX_CUE_SECONDS. These are
 *    hard breaks. Otherwise t joins the last line when the line plus t fits
 *    (characters and measured width at the base size), except that after a
 *    previous token ending in `,` `;` or `:` with the line already holding at
 *    least half the character limit, t starts the second line (when there is
 *    only one) and the cue keeps that break (a "comma break", step 5). If t does not fit it starts a new line while the cue has fewer
 *    than MAX_LINES lines, else a new cue (a soft break). A single token always
 *    fits alone.
 * 4. Orphans. A cue opened by a soft break that holds one token of at most
 *    ORPHAN_MAX_CHARS characters merges into the previous cue when the joined
 *    tokens still fit in MAX_LINES lines (step 5 split) and the merged duration
 *    stays within MAX_CUE_SECONDS.
 * 5. Lines. A cue with a comma break keeps its greedy lines. Otherwise its
 *    tokens are split into one line when they fit, else into two
 *    at the index k (1..n-1) where both lines fit and |width(top) -
 *    width(bottom)| is smallest (the first such k on ties); if no split fits,
 *    the greedy lines are kept.
 * 6. Long words. When the widest line is wider than the max line width the
 *    cue's font px = floor(base * maxWidth / widest), at least MIN_FONT_PX,
 *    and every width is measured again at that size.
 * 7. Timing (clip seconds, `roundTime`). start = max(first token start,
 *    previous kept cue end); end = max(last token end + HOLD_SECONDS, start +
 *    MIN_CUE_SECONDS), then min(end, next cue's first token start, timeline
 *    duration). A cue whose end is not after its start is dropped. Cues never
 *    overlap and starts never go backwards. Each word is highlighted from its start (at least the cue
 *    start) to the next word's start in the cue, the last word to the cue end.
 * 8. Geometry (output pixels). Line height = roundHalfUp(fontPx *
 *    style.lineHeight). Block height = lines x line height. Block top: "top"
 *    roundHalfUp(H * TOP_FRACTION[aspect]); "middle" roundHalfUp((H - block) /
 *    2); "bottom" roundHalfUp(H * BOTTOM_FRACTION[aspect]) - block. Line centre y = top + (n + 0.5) x line height (text is drawn with
 *    a middle baseline). Space width = measure(" "). Line width = word widths
 *    plus spaces; line x = round2((W - width) / 2); word x accumulates.
 *    Captions are laid out over the whole output frame, also for a padded fit
 *    (bars are at the sides, so the vertical position is the same).
 *
 * Scripts: words are placed left to right with spaces. Right-to-left
 * scripts (Arabic, Hebrew) and scripts written without spaces (Chinese,
 * Japanese) are drawn but not shaped as a sentence (see deferred-work).
 */
import type { ClipAspect } from "../outputSpec";
import { mapSourceRangeToClip, roundTime, type ClipTimeline } from "../timeline";
import type { CaptionPosition, CaptionSize, ClipCaptions } from "./model";
import { CAPTION_STYLES, type CaptionStyle } from "./styles";

export const CAPTION_LAYOUT_RULES = {
  maxLines: 2,
  maxChars: {
    "9:16": { small: 24, medium: 20, large: 16 },
    "1:1": { small: 28, medium: 24, large: 19 },
    "16:9": { small: 42, medium: 36, large: 30 },
  } as Record<ClipAspect, Record<CaptionSize, number>>,
  fontFraction: { small: 0.052, medium: 0.064, large: 0.078 } as Record<CaptionSize, number>,
  maxLineWidthFraction: 0.84,
  minFontPx: 12,
  topFraction: { "9:16": 0.14, "1:1": 0.08, "16:9": 0.08 } as Record<ClipAspect, number>,
  bottomFraction: { "9:16": 0.8, "1:1": 0.9, "16:9": 0.9 } as Record<ClipAspect, number>,
  gapBreakSeconds: 0.5,
  maxCueSeconds: 3.5,
  minCueSeconds: 0.6,
  holdSeconds: 0.4,
  orphanMaxChars: 3,
} as const;

/** Width in pixels of `text` drawn with the caption font at this weight and size. */
export type MeasureText = (text: string, weight: number, px: number) => number;

export interface CaptionWordInput {
  i: number;
  start: number;
  end: number;
  text: string;
}

export interface CaptionLayoutInput {
  /** The clip's transcript words (source seconds); words outside the timeline are dropped. */
  words: readonly CaptionWordInput[];
  /** Word indexes that start a transcript segment (natural line breaks). */
  segmentStarts?: readonly number[];
  captions: Pick<ClipCaptions, "style" | "position" | "size" | "uppercase" | "corrections">;
  timeline: ClipTimeline;
  output: { width: number; height: number };
  aspect: ClipAspect;
  measure: MeasureText;
}

export interface CaptionWordBox {
  /** First transcript index in this token (punctuation tokens joined to it are not listed). */
  i: number;
  text: string;
  x: number;
  width: number;
  /** Highlight window, clip seconds. */
  start: number;
  end: number;
}

export interface CaptionLine {
  text: string;
  x: number;
  /** Centre of the line (middle baseline). */
  y: number;
  width: number;
  words: CaptionWordBox[];
}

export interface CaptionCue {
  start: number;
  end: number;
  fontPx: number;
  lineHeight: number;
  lines: CaptionLine[];
}

export interface CaptionLayout {
  v: 1;
  style: CaptionStyle["id"];
  weight: number;
  position: CaptionPosition;
  output: { width: number; height: number };
  cues: CaptionCue[];
}

interface Token {
  i: number;
  text: string;
  start: number;
  end: number;
  segmentStart: boolean;
}

interface DraftCue {
  tokens: Token[];
  lines: Token[][];
  openedBy: "first" | "hard" | "soft";
  commaBreak: boolean;
}

/** Whole pixels, half up (`floor(v + 0.5)`); the Python mirror must not use `round()`. */
export function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}

export function round2(value: number): number {
  return Math.floor(value * 100 + 0.5) / 100;
}

/** Whitespace that separates words (explicit, for the Python mirror). */
export const WHITESPACE = /[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+/u;
const OPENERS_ONLY = /^[\p{Ps}\p{Pi}]+$/u;
const CLOSERS_ONLY = /^[\p{Pe}\p{Pf}.,;:!?\u2026%\u2030\u00b0'"]+$/u;
const STRONG_END = /[.?!…]["'’”)\]]*$/u;
const SOFT_END = /[,;:]["'’”)\]]*$/u;

function charCount(text: string): number {
  return Array.from(text).length;
}

/** Step 1: display tokens on the clip timeline. */
export function captionTokens(input: Pick<CaptionLayoutInput, "words" | "segmentStarts" | "captions" | "timeline">): Token[] {
  const segStarts = new Set(input.segmentStarts ?? []);
  const words = [...input.words].sort((a, b) => a.i - b.i);
  const out: Token[] = [];
  let held: Token | null = null;
  for (const w of words) {
    const key = String(w.i);
    const raw = Object.prototype.hasOwnProperty.call(input.captions.corrections, key) ? input.captions.corrections[key] : w.text;
    let text = raw.split(WHITESPACE).filter(Boolean).join(" ");
    if (input.captions.uppercase) text = text.toUpperCase();
    if (!text) continue;
    if (!(Number.isFinite(w.start) && Number.isFinite(w.end)) || w.end < w.start || w.start < 0) continue;
    const parts = mapSourceRangeToClip(input.timeline, { start: w.start, end: w.end });
    if (parts.length === 0) continue;
    const start = parts[0].start;
    const end = parts[parts.length - 1].end;
    const prev = out[out.length - 1];
    if (OPENERS_ONLY.test(text)) {
      if (held) {
        held.text += text;
        held.end = Math.max(held.end, end);
      } else {
        held = { i: w.i, text, start, end, segmentStart: segStarts.has(w.i) };
      }
      continue;
    }
    if (prev && !held && CLOSERS_ONLY.test(text)) {
      prev.text += text;
      prev.end = Math.max(prev.end, end);
      continue;
    }
    const token: Token = { i: w.i, text, start, end, segmentStart: segStarts.has(w.i) };
    if (held) {
      token.i = held.i;
      token.text = held.text + token.text;
      token.start = Math.min(held.start, token.start);
      token.segmentStart = held.segmentStart || token.segmentStart;
      held = null;
    }
    out.push(token);
  }
  if (held) out.push(held);
  return out;
}

export function captionFontPx(output: { width: number; height: number }, size: CaptionSize, style: CaptionStyle): number {
  return roundHalfUp(Math.min(output.width, output.height) * CAPTION_LAYOUT_RULES.fontFraction[size] * style.sizeScale);
}

/** Build the cue list for a clip. Deterministic for equal inputs and an equal measurer. */
export function layoutCaptions(input: CaptionLayoutInput): CaptionLayout {
  const R = CAPTION_LAYOUT_RULES;
  const style = CAPTION_STYLES[input.captions.style];
  const { width: W, height: H } = input.output;
  const baseFont = Math.max(R.minFontPx, captionFontPx(input.output, input.captions.size, style));
  const maxWidth = Math.floor(W * R.maxLineWidthFraction);
  const maxChars = R.maxChars[input.aspect][input.captions.size];
  const measure = (text: string, px: number) => input.measure(text, style.weight, px);
  const lineText = (tokens: Token[]) => tokens.map((t) => t.text).join(" ");
  const fits = (tokens: Token[]) =>
    tokens.length <= 1 || (charCount(lineText(tokens)) <= maxChars && measure(lineText(tokens), baseFont) <= maxWidth);

  const tokens = captionTokens(input);

  // Step 3: greedy cues.
  const drafts: DraftCue[] = [];
  let cur: DraftCue | null = null;
  let opening: DraftCue["openedBy"] = "first";
  for (const t of tokens) {
    if (cur) {
      const prev = cur.tokens[cur.tokens.length - 1];
      const hard =
        t.segmentStart ||
        roundTime(t.start - prev.end) >= R.gapBreakSeconds ||
        STRONG_END.test(prev.text) ||
        roundTime(t.end - cur.tokens[0].start) > R.maxCueSeconds;
      if (hard) {
        drafts.push(cur);
        cur = null;
        opening = "hard";
      }
    }
    if (!cur) {
      cur = { tokens: [t], lines: [[t]], openedBy: opening, commaBreak: false };
      continue;
    }
    const line = cur.lines[cur.lines.length - 1];
    const prev = line[line.length - 1];
    const softPrefer =
      cur.lines.length < R.maxLines && SOFT_END.test(prev.text) && charCount(lineText(line)) >= maxChars / 2;
    if (!softPrefer && fits([...line, t])) {
      line.push(t);
      cur.tokens.push(t);
    } else if (cur.lines.length < R.maxLines) {
      if (softPrefer) cur.commaBreak = true;
      cur.lines.push([t]);
      cur.tokens.push(t);
    } else {
      drafts.push(cur);
      cur = { tokens: [t], lines: [[t]], openedBy: "soft", commaBreak: false };
    }
  }
  if (cur) drafts.push(cur);

  // Step 5 helper: best split of a token run into at most two lines.
  const split = (run: Token[]): Token[][] | null => {
    if (fits(run)) return [run];
    let best: Token[][] | null = null;
    let bestCost = Infinity;
    for (let k = 1; k < run.length; k++) {
      const top = run.slice(0, k);
      const bottom = run.slice(k);
      if (!fits(top) || !fits(bottom)) continue;
      const cost = Math.abs(measure(lineText(top), baseFont) - measure(lineText(bottom), baseFont));
      if (cost < bestCost) {
        bestCost = cost;
        best = [top, bottom];
      }
    }
    return best;
  };

  // Step 4: orphans.
  const merged: DraftCue[] = [];
  for (const d of drafts) {
    const prev = merged[merged.length - 1];
    if (
      prev &&
      d.openedBy === "soft" &&
      d.tokens.length === 1 &&
      charCount(d.tokens[0].text) <= R.orphanMaxChars &&
      roundTime(d.tokens[0].end - prev.tokens[0].start) <= R.maxCueSeconds
    ) {
      const run = [...prev.tokens, d.tokens[0]];
      const lines = split(run);
      if (lines) {
        prev.tokens = run;
        prev.lines = lines;
        prev.commaBreak = false;
        continue;
      }
    }
    merged.push(d);
  }

  // Steps 5 to 8.
  const blockTopFor = (blockHeight: number) => {
    if (input.captions.position === "top") return roundHalfUp(H * R.topFraction[input.aspect]);
    if (input.captions.position === "middle") return roundHalfUp((H - blockHeight) / 2);
    return roundHalfUp(H * R.bottomFraction[input.aspect]) - blockHeight;
  };
  const cues: CaptionCue[] = [];
  let previousEnd = -Infinity;
  for (let c = 0; c < merged.length; c++) {
    const d = merged[c];
    const lines = d.commaBreak ? d.lines : (split(d.tokens) ?? d.lines);
    let fontPx = baseFont;
    const widest = Math.max(...lines.map((l) => measure(lineText(l), baseFont)));
    if (widest > maxWidth) fontPx = Math.max(R.minFontPx, Math.floor((baseFont * maxWidth) / widest));

    const first = d.tokens[0];
    const last = d.tokens[d.tokens.length - 1];
    const nextStart = c + 1 < merged.length ? merged[c + 1].tokens[0].start : Infinity;
    const start = roundTime(Math.max(first.start, previousEnd));
    let end = Math.max(last.end + R.holdSeconds, start + R.minCueSeconds);
    end = roundTime(Math.min(end, nextStart, input.timeline.duration));
    if (end <= start) continue;
    previousEnd = end;

    const lineHeight = roundHalfUp(fontPx * style.lineHeight);
    const top = blockTopFor(lines.length * lineHeight);
    const space = measure(" ", fontPx);
    const flat = lines.flat();
    const outLines: CaptionLine[] = lines.map((line, n) => {
      const widths = line.map((t) => measure(t.text, fontPx));
      const width = round2(widths.reduce((a, b) => a + b, 0) + space * (line.length - 1));
      const x0 = round2((W - width) / 2);
      let x = x0;
      const words: CaptionWordBox[] = line.map((t, k) => {
        const pos = flat.indexOf(t);
        const next = flat[pos + 1];
        const hs = roundTime(Math.max(start, t.start));
        const he = roundTime(Math.max(hs, next ? Math.min(end, next.start) : end));
        const box = { i: t.i, text: t.text, x: round2(x), width: round2(widths[k]), start: hs, end: he };
        x += widths[k] + space;
        return box;
      });
      return { text: lineText(line), x: x0, y: round2(top + (n + 0.5) * lineHeight), width, words };
    });
    cues.push({ start, end, fontPx, lineHeight, lines: outLines });
  }

  return {
    v: 1,
    style: style.id,
    weight: style.weight,
    position: input.captions.position,
    output: { width: W, height: H },
    cues,
  };
}

/** Index of the cue showing at clip time `t`, or -1 (binary search; cues are sorted and never overlap). */
export function cueIndexAt(layout: Pick<CaptionLayout, "cues">, t: number): number {
  let lo = 0;
  let hi = layout.cues.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const cue = layout.cues[mid];
    if (t < cue.start) hi = mid - 1;
    else if (t >= cue.end) lo = mid + 1;
    else return mid;
  }
  return -1;
}

/** A fixed-width fake measurer: every code point is `ratio` x px wide (tests and the shared fixture). */
export function fixedRatioMeasurer(ratio = 0.55): MeasureText {
  return (text, _weight, px) => round2(Array.from(text).length * px * ratio);
}
