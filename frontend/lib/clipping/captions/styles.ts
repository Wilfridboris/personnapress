/**
 * Built-in caption styles (Story 31.8), defined as data so the browser
 * preview, the browser export (31.9) and the cloud renderer (31.13) read the
 * same values. Lengths are fractions of the font size in pixels, so a style
 * scales with the output. Every style is legible on bright and dark footage:
 * each has an outline or a background box. Colours are plain sRGB hex (alpha
 * as the 4th byte where used). The order is the order shown to the user and
 * the server's `CAPTION_STYLE_IDS`.
 */
import type { CaptionStyleId } from "./model";
import { CAPTION_STYLE_IDS } from "./model";

export interface CaptionStroke {
  color: string;
  /** Outline width as a fraction of the font size (drawn centred on the glyph edge, so half shows). */
  width: number;
}

export interface CaptionShadow {
  color: string;
  blur: number;
  offsetY: number;
}

export interface CaptionBox {
  color: string;
  /** Padding around the line text, fractions of the font size. */
  padX: number;
  padY: number;
  /** Corner radius, fraction of the font size; a pill uses half the box height. */
  radius: number | "pill";
}

export type CaptionHighlight =
  /** The spoken word changes colour; `underline` (fraction of the font size) adds a bar under it, so the cue is not colour alone. */
  | { kind: "color"; fill: string; underline?: number }
  | { kind: "box"; color: string; fill: string; padX: number; padY: number; radius: number };

export interface CaptionStyle {
  id: CaptionStyleId;
  label: string;
  description: string;
  /** Font weight drawn with the bundled variable font (100 to 900). */
  weight: number;
  /** Multiplies the size option's base font size. */
  sizeScale: number;
  /** Line advance as a multiple of the font size. */
  lineHeight: number;
  fill: string;
  stroke: CaptionStroke | null;
  shadow: CaptionShadow | null;
  /** A box behind each line, or null. */
  box: CaptionBox | null;
  /** Default for the uppercase option when the style is picked. */
  uppercase: boolean;
  /** How the word being spoken is marked, or null for none. */
  highlight: CaptionHighlight | null;
}

export const CAPTION_STYLES: Record<CaptionStyleId, CaptionStyle> = {
  clean: {
    id: "clean",
    label: "Clean",
    description: "White text with a thin outline and soft shadow.",
    weight: 700,
    sizeScale: 1,
    lineHeight: 1.22,
    fill: "#FFFFFF",
    stroke: { color: "#000000", width: 0.1 },
    shadow: { color: "#000000B3", blur: 0.12, offsetY: 0.04 },
    box: null,
    uppercase: false,
    highlight: null,
  },
  bold_outline: {
    id: "bold_outline",
    label: "Bold outline",
    description: "Heavy capitals with a thick black outline.",
    weight: 900,
    sizeScale: 1.05,
    lineHeight: 1.18,
    fill: "#FFFFFF",
    stroke: { color: "#000000", width: 0.15 },
    shadow: null,
    box: null,
    uppercase: true,
    highlight: null,
  },
  boxed: {
    id: "boxed",
    label: "Boxed",
    description: "White text on a dark box behind each line.",
    weight: 700,
    sizeScale: 0.95,
    lineHeight: 1.45,
    fill: "#FFFFFF",
    stroke: null,
    shadow: null,
    box: { color: "#000000C7", padX: 0.3, padY: 0.12, radius: 0.12 },
    uppercase: false,
    highlight: null,
  },
  karaoke: {
    id: "karaoke",
    label: "Word highlight",
    description: "Outlined capitals; the word being spoken turns yellow and is underlined.",
    weight: 900,
    sizeScale: 1.05,
    lineHeight: 1.18,
    fill: "#FFFFFF",
    stroke: { color: "#000000", width: 0.15 },
    shadow: null,
    box: null,
    uppercase: true,
    highlight: { kind: "color", fill: "#FFE14D", underline: 0.09 },
  },
  pop_pill: {
    id: "pop_pill",
    label: "Pop pill",
    description: "Dark text on a white pill; the word being spoken gets a yellow box.",
    weight: 800,
    sizeScale: 0.95,
    lineHeight: 1.55,
    fill: "#111111",
    stroke: null,
    shadow: { color: "#00000059", blur: 0.2, offsetY: 0.06 },
    box: { color: "#FFFFFF", padX: 0.45, padY: 0.14, radius: "pill" },
    uppercase: false,
    highlight: { kind: "box", color: "#FFD60A", fill: "#111111", padX: 0.12, padY: 0.06, radius: 0.14 },
  },
  high_contrast: {
    id: "high_contrast",
    label: "High contrast",
    description: "Large white text on a solid black box, for the easiest reading.",
    weight: 800,
    sizeScale: 1.12,
    lineHeight: 1.4,
    fill: "#FFFFFF",
    stroke: null,
    shadow: null,
    box: { color: "#000000", padX: 0.3, padY: 0.1, radius: 0 },
    uppercase: false,
    highlight: null,
  },
};

export const CAPTION_STYLE_LIST: readonly CaptionStyle[] = CAPTION_STYLE_IDS.map((id) => CAPTION_STYLES[id]);
