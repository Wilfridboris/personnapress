/**
 * Captions for one stored clip (Story 31.8): the inputs the preview and the
 * export (31.9) both feed to `layoutCaptions`, and where the output frame sits
 * over the on-screen video for the preview.
 */
import type { Clip } from "../clipsApi";
import { timelineForClip } from "../clipTimeline";
import { getClipOutputSpec, type ClipAspect, type ClipQuality } from "../outputSpec";
import { cropRectAt, placementInOutput, type ClipCrop } from "../reframe/cropPath";
import type { TranscriptSegment, TranscriptWord } from "../transcriptionApi";
import { layoutCaptions, type CaptionLayout, type CaptionWordInput, type MeasureText } from "./layout";
import type { ClipCaptions } from "./model";

/**
 * Transcript words overlapping the clip's trim range, in index order: the
 * server's `word_range` rule (end after the start, or a zero-length word
 * exactly at the start; start before the end).
 */
export function clipCaptionWords(clip: Pick<Clip, "start_seconds" | "end_seconds">, words: readonly TranscriptWord[]): CaptionWordInput[] {
  const { start_seconds: start, end_seconds: end } = clip;
  if (!(end > start)) return [];
  return words
    .filter((w) => (w.end > start || (w.end === start && w.start === start)) && w.start < end)
    .map((w) => ({ i: w.i, start: w.start, end: w.end, text: w.text }))
    .sort((a, b) => a.i - b.i);
}

/**
 * The caption layout for a clip at an output aspect and quality, or null when
 * captions are off. The aspect is the crop's (9:16 when no crop is stored,
 * the export default).
 */
export function layoutForClip(args: {
  clip: Pick<Clip, "start_seconds" | "end_seconds" | "keep_segments">;
  captions: ClipCaptions | null;
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  aspect: ClipAspect;
  quality?: ClipQuality;
  measure: MeasureText;
}): CaptionLayout | null {
  const { captions } = args;
  if (!captions || !captions.enabled) return null;
  const spec = getClipOutputSpec(args.aspect, args.quality ?? "1080p");
  return layoutCaptions({
    words: clipCaptionWords(args.clip, args.words),
    segmentStarts: args.segments.map((s) => s.first_word),
    captions,
    timeline: timelineForClip(args.clip),
    output: { width: spec.width, height: spec.height },
    aspect: args.aspect,
    measure: args.measure,
  });
}

export interface ScreenRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Where the exported picture (output frame) appears over the player box at a
 * source time, in CSS pixels: the crop window for a crop fit, the whole video
 * for none, and the video plus its bars for pad (the bars extend past the
 * video box). The video is drawn "contain" in the box, as the player does.
 */
export function outputFrameOnScreen(
  crop: ClipCrop,
  sourceTime: number,
  box: { width: number; height: number },
  output: { width: number; height: number },
): ScreenRect {
  const scale = Math.min(box.width / crop.source.width, box.height / crop.source.height) || 0;
  const ox = (box.width - crop.source.width * scale) / 2;
  const oy = (box.height - crop.source.height * scale) / 2;
  if (crop.fit === "pad") {
    const p = placementInOutput(crop, output.width, output.height);
    const s = (crop.source.width * scale) / p.width;
    return { left: ox - p.x * s, top: oy - p.y * s, width: output.width * s, height: output.height * s };
  }
  const r = cropRectAt(crop, sourceTime);
  return { left: ox + r.x * scale, top: oy + r.y * scale, width: r.width * scale, height: r.height * scale };
}
