/**
 * Stored captions of a clip, version 1 (Story 31.8): `clips.captions`.
 *
 * `{v: 1, enabled, style, position, size, uppercase, corrections}`
 * - `style`: a built-in preset id (`styles.ts`; the server checks the same list).
 * - `position`: "top" | "middle" | "bottom" (third of the output frame).
 * - `size`: "small" | "medium" | "large".
 * - `uppercase`: draw the words in capitals (picking a style sets its default).
 * - `corrections`: transcript word index (`TranscriptWord.i`, a decimal string
 *   key) to replacement display text. "" hides the word. Timing never changes
 *   and the source transcript is never modified. Every index lies inside the
 *   clip's trim range when saved (the server refuses others).
 *
 * Null (nothing stored) means captions off. Manual line breaks are not part of
 * v1 (see deferred-work).
 */

export const CAPTION_STYLE_IDS = ["clean", "bold_outline", "boxed", "karaoke", "pop_pill", "high_contrast"] as const;
export type CaptionStyleId = (typeof CAPTION_STYLE_IDS)[number];
export type CaptionPosition = "top" | "middle" | "bottom";
export type CaptionSize = "small" | "medium" | "large";

export const CAPTION_POSITIONS: readonly CaptionPosition[] = ["top", "middle", "bottom"];
export const CAPTION_SIZES: readonly CaptionSize[] = ["small", "medium", "large"];
/** Same limits as `app/schemas/clip.py`. */
export const CAPTION_MAX_CORRECTIONS = 1000;
export const CAPTION_MAX_CORRECTION_CHARS = 40;

export interface ClipCaptions {
  v: 1;
  enabled: boolean;
  style: CaptionStyleId;
  position: CaptionPosition;
  size: CaptionSize;
  uppercase: boolean;
  corrections: Record<string, string>;
}

export function isCaptionStyleId(value: unknown): value is CaptionStyleId {
  return typeof value === "string" && (CAPTION_STYLE_IDS as readonly string[]).includes(value);
}

/** Captions as a new clip starts: off, bold outline, bottom, medium. */
export function defaultCaptions(): ClipCaptions {
  return {
    v: 1,
    enabled: false,
    style: "bold_outline",
    position: "bottom",
    size: "medium",
    // The default style is described as capitals.
    uppercase: true,
    corrections: {},
  };
}

/** Read `clips.captions`; null for nothing stored or an unknown shape. */
export function parseClipCaptions(value: unknown): ClipCaptions | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  if (v.v !== 1 || typeof v.enabled !== "boolean" || !isCaptionStyleId(v.style)) return null;
  const position = CAPTION_POSITIONS.includes(v.position as CaptionPosition) ? (v.position as CaptionPosition) : "bottom";
  const size = CAPTION_SIZES.includes(v.size as CaptionSize) ? (v.size as CaptionSize) : "medium";
  const corrections: Record<string, string> = {};
  if (v.corrections && typeof v.corrections === "object") {
    for (const [key, text] of Object.entries(v.corrections as Record<string, unknown>)) {
      if (/^\d+$/.test(key) && typeof text === "string") corrections[key] = text;
    }
  }
  return { v: 1, enabled: v.enabled, style: v.style, position, size, uppercase: v.uppercase === true, corrections };
}

/**
 * Client mirror of the server's `clean_caption_text`: drop control and bidi
 * override characters, collapse whitespace, trim. The server's answer wins.
 */
export function cleanCaptionText(text: string): string {
  let out = "";
  for (const ch of text) {
    const code = ch.codePointAt(0)!;
    if (ch === "\t" || ch === "\n" || ch === "\r" || ch === "\v" || ch === "\f") {
      out += " ";
      continue;
    }
    if (code < 0x20 || (code >= 0x7f && code <= 0x9f)) continue;
    if (code >= 0xd800 && code <= 0xdfff) continue;
    if ((code >= 0x202a && code <= 0x202e) || (code >= 0x2066 && code <= 0x2069) || code === 0x200e || code === 0x200f || code === 0x061c) continue;
    if (code === 0xfeff) continue;
    if (code === 0x2028 || code === 0x2029) {
      out += " ";
      continue;
    }
    out += ch;
  }
  return out.split(/\s+/).filter(Boolean).join(" ");
}

/** Cut to at most `max` code points (never splits a surrogate pair). */
export function truncateCodePoints(text: string, max: number): string {
  return Array.from(text).slice(0, max).join("");
}

/** Keep only corrections for the given word indexes (after a trim). */
export function correctionsWithin(corrections: Record<string, string>, indexes: Iterable<number>): Record<string, string> {
  const keep = new Set(Array.from(indexes, String));
  const out: Record<string, string> = {};
  for (const key of Object.keys(corrections).sort((a, b) => Number(a) - Number(b))) {
    if (keep.has(key)) out[key] = corrections[key];
  }
  return out;
}
