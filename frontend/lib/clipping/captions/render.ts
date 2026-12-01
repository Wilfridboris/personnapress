/**
 * The ONE caption renderer (Story 31.8): draws the cue showing at a clip time
 * onto a 2D context in OUTPUT pixels. The live preview calls it on a visible
 * canvas with a scale (output to screen), the browser export (31.9) calls it
 * per frame on the worker's OffscreenCanvas after drawing the video frame, so
 * preview and export match by construction. The caption fonts must be loaded
 * in that scope first (`loadCaptionFonts(self)`); the layout must have been
 * computed with a measurer for the same font (`createCanvasMeasurer`).
 *
 * Drawing order per cue: line boxes (style.box), the highlight box of the
 * spoken word (highlight "box"), every outline (style.stroke), then every fill
 * (the spoken word in the highlight colour for highlight "color", then its
 * underline bar with an outline edge). The context state is saved and
 * restored around every cue. Shadows
 * apply to boxes when there are boxes, else to the text fill.
 */
import { captionFont } from "./fonts";
import { cueIndexAt, type CaptionCue, type CaptionLayout, type MeasureText } from "./layout";
import { CAPTION_STYLES, type CaptionStyle } from "./styles";

/** The 2D context calls the renderer uses (CanvasRenderingContext2D and OffscreenCanvasRenderingContext2D both fit). */
export interface CaptionContext {
  save(): void;
  restore(): void;
  scale(x: number, y: number): void;
  beginPath(): void;
  roundRect(x: number, y: number, w: number, h: number, radii: number): void;
  fill(): void;
  fillText(text: string, x: number, y: number): void;
  strokeText(text: string, x: number, y: number): void;
  measureText(text: string): { width: number };
  font: string;
  fillStyle: unknown;
  strokeStyle: unknown;
  lineWidth: number;
  lineJoin: string;
  textBaseline: string;
  textAlign: string;
  shadowColor: string;
  shadowBlur: number;
  shadowOffsetX: number;
  shadowOffsetY: number;
}

/** Index of the word being spoken in a cue at clip time `t` (its highlight window), or -1. */
export function activeWord(cue: CaptionCue, t: number): { line: number; word: number } | null {
  for (let l = 0; l < cue.lines.length; l++) {
    const words = cue.lines[l].words;
    for (let w = 0; w < words.length; w++) {
      if (t >= words[w].start && t < words[w].end) return { line: l, word: w };
    }
  }
  return null;
}

function setShadow(ctx: CaptionContext, style: CaptionStyle, px: number, on: boolean) {
  if (on && style.shadow) {
    ctx.shadowColor = style.shadow.color;
    ctx.shadowBlur = style.shadow.blur * px;
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = style.shadow.offsetY * px;
  } else {
    ctx.shadowColor = "transparent";
    ctx.shadowBlur = 0;
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = 0;
  }
}

/** Draw one cue (output pixels). `highlightAt` is the clip time used for the spoken word. */
export function drawCue(ctx: CaptionContext, layout: CaptionLayout, cue: CaptionCue, highlightAt: number): void {
  const style = CAPTION_STYLES[layout.style];
  const px = cue.fontPx;
  const active = style.highlight ? activeWord(cue, highlightAt) : null;
  ctx.save();
  ctx.font = captionFont(layout.weight, px);
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.lineJoin = "round";

  if (style.box) {
    const b = style.box;
    setShadow(ctx, style, px, true);
    ctx.fillStyle = b.color;
    for (const line of cue.lines) {
      const h = px + 2 * b.padY * px;
      const radius = b.radius === "pill" ? h / 2 : b.radius * px;
      ctx.beginPath();
      ctx.roundRect(line.x - b.padX * px, line.y - h / 2, line.width + 2 * b.padX * px, h, radius);
      ctx.fill();
    }
  }
  setShadow(ctx, style, px, false);

  if (active && style.highlight?.kind === "box") {
    const hl = style.highlight;
    const word = cue.lines[active.line].words[active.word];
    const y = cue.lines[active.line].y;
    const h = px + 2 * hl.padY * px;
    ctx.fillStyle = hl.color;
    ctx.beginPath();
    ctx.roundRect(word.x - hl.padX * px, y - h / 2, word.width + 2 * hl.padX * px, h, hl.radius * px);
    ctx.fill();
  }

  if (style.stroke) {
    ctx.strokeStyle = style.stroke.color;
    ctx.lineWidth = style.stroke.width * px;
    for (const line of cue.lines) for (const word of line.words) ctx.strokeText(word.text, word.x, line.y);
  }

  setShadow(ctx, style, px, !style.box);
  cue.lines.forEach((line, l) => {
    line.words.forEach((word, w) => {
      const isActive = active !== null && active.line === l && active.word === w;
      ctx.fillStyle = isActive && style.highlight ? style.highlight.fill : style.fill;
      ctx.fillText(word.text, word.x, line.y);
    });
  });
  setShadow(ctx, style, px, false);

  if (active && style.highlight?.kind === "color" && style.highlight.underline) {
    const word = cue.lines[active.line].words[active.word];
    const thickness = style.highlight.underline * px;
    const y = cue.lines[active.line].y + px * 0.56;
    const edge = style.stroke ? (style.stroke.width * px) / 2 : 0;
    if (style.stroke) {
      ctx.fillStyle = style.stroke.color;
      ctx.beginPath();
      ctx.roundRect(word.x - edge, y - edge, word.width + 2 * edge, thickness + 2 * edge, edge);
      ctx.fill();
    }
    ctx.fillStyle = style.highlight.fill;
    ctx.beginPath();
    ctx.roundRect(word.x, y, word.width, thickness, 0);
    ctx.fill();
  }
  ctx.restore();
}

/**
 * Draw the captions showing at clip time `t`. `scale` maps output pixels to
 * the context's pixels (1 for export). Returns the cue index drawn, or -1.
 * The caller clears or draws the frame underneath first.
 */
export function drawCaptions(ctx: CaptionContext, layout: CaptionLayout, t: number, scale = 1): number {
  const index = cueIndexAt(layout, t);
  if (index < 0) return -1;
  ctx.save();
  if (scale !== 1) ctx.scale(scale, scale);
  drawCue(ctx, layout, layout.cues[index], t);
  ctx.restore();
  return index;
}

/** A measurer that uses the real font through a 2D context (main thread or worker); cached per text and size. */
export function createCanvasMeasurer(ctx: Pick<CaptionContext, "font" | "measureText">): MeasureText {
  const cache = new Map<string, number>();
  return (text, weight, px) => {
    const key = `${weight}|${px}|${text}`;
    const hit = cache.get(key);
    if (hit !== undefined) return hit;
    ctx.font = captionFont(weight, px);
    const width = ctx.measureText(text).width;
    if (cache.size > 20_000) cache.clear();
    cache.set(key, width);
    return width;
  };
}
