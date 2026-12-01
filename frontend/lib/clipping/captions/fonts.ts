/**
 * The caption font (Story 31.8): Inter (variable, weights 100 to 900, SIL OFL
 * 1.1) from `@fontsource-variable/inter` 5.3.0, seven unicode subsets
 * committed under `frontend/public/fonts/captions/` and served from the app's
 * own origin (CA-6; never a CDN). The same files serve the main thread and the
 * media worker: `loadCaptionFonts(scope)` adds FontFace objects to
 * `scope.fonts` (`document.fonts` or the worker's `self.fonts`) and resolves
 * when every face is ready, so nothing is drawn with a fallback first.
 *
 * Coverage: Latin, Latin Extended, Vietnamese, Greek (and extended), Cyrillic
 * (and extended). Characters outside those ranges (CJK, Arabic, Hebrew,
 * Devanagari, emoji) are drawn by the canvas with the platform's fallback
 * font for that character (the family list ends in `sans-serif`); in a worker
 * this is the same system fallback. They render, but their shape depends on
 * the machine, and 31.13's ffmpeg renderer will use its own fallback, so
 * preview and cloud export can differ for those characters only.
 */

export const CAPTION_FONT_FAMILY = "PersonnaPress Captions";
/** Canvas font family list: the bundled face, then the platform fallback. */
export const CAPTION_FONT_STACK = `"${CAPTION_FONT_FAMILY}", sans-serif`;
export const CAPTION_FONT_BASE_PATH = "/fonts/captions/";

export interface CaptionFontFile {
  file: string;
  unicodeRange: string;
  /** Latin subsets must load; the others are best effort (a missing one falls back like any uncovered script). */
  required?: boolean;
}

/** Same subsets and ranges as the package's `wght.css`. */
export const CAPTION_FONT_FILES: readonly CaptionFontFile[] = [
  { file: "inter-cyrillic-ext-wght-normal.woff2", unicodeRange: "U+0460-052F,U+1C80-1C8A,U+20B4,U+2DE0-2DFF,U+A640-A69F,U+FE2E-FE2F" },
  { file: "inter-cyrillic-wght-normal.woff2", unicodeRange: "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116" },
  { file: "inter-greek-ext-wght-normal.woff2", unicodeRange: "U+1F00-1FFF" },
  { file: "inter-greek-wght-normal.woff2", unicodeRange: "U+0370-0377,U+037A-037F,U+0384-038A,U+038C,U+038E-03A1,U+03A3-03FF" },
  {
    file: "inter-vietnamese-wght-normal.woff2",
    unicodeRange: "U+0102-0103,U+0110-0111,U+0128-0129,U+0168-0169,U+01A0-01A1,U+01AF-01B0,U+0300-0301,U+0303-0304,U+0308-0309,U+0323,U+0329,U+1EA0-1EF9,U+20AB",
  },
  {
    file: "inter-latin-ext-wght-normal.woff2",
    required: true,
    unicodeRange: "U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF",
  },
  {
    file: "inter-latin-wght-normal.woff2",
    required: true,
    unicodeRange: "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD",
  },
];

/** The canvas `font` shorthand for a weight and pixel size. */
export function captionFont(weight: number, px: number): string {
  return `${weight} ${px}px ${CAPTION_FONT_STACK}`;
}

interface FontFaceLike {
  load(): Promise<unknown>;
}
interface FontFaceSetLike {
  add(face: never): unknown;
}
export interface FontScope {
  FontFace?: new (family: string, source: string, descriptors?: Record<string, string>) => FontFaceLike;
  /** A worker's font set (`self.fonts`). */
  fonts?: FontFaceSetLike;
  /** The main thread keeps its font set on the document (`window.fonts` does not exist). */
  document?: { fonts?: FontFaceSetLike };
}

const loaded = new WeakMap<object, Promise<void>>();

/**
 * Load the caption font faces into the scope's font set (main thread or
 * worker), once per scope. Rejects when the scope has no FontFace support or a
 * required (Latin) file fails to load; the caller shows a plain message and
 * must not draw. Other subsets are best effort. A rejected load is forgotten,
 * so calling again retries.
 */
export function loadCaptionFonts(scope: FontScope = globalThis as unknown as FontScope): Promise<void> {
  const cached = loaded.get(scope);
  if (cached) return cached;
  const run = (async () => {
    const Face = scope.FontFace;
    const set = scope.fonts ?? scope.document?.fonts;
    if (!Face || !set) throw new Error("Fonts cannot be loaded here.");
    const faces = CAPTION_FONT_FILES.map(
      (f) =>
        new Face(CAPTION_FONT_FAMILY, `url(${CAPTION_FONT_BASE_PATH}${f.file}) format("woff2")`, {
          weight: "100 900",
          style: "normal",
          unicodeRange: f.unicodeRange,
          display: "block",
        }),
    );
    const results = await Promise.allSettled(faces.map((face) => face.load()));
    results.forEach((r, k) => {
      if (r.status === "rejected" && CAPTION_FONT_FILES[k].required) throw r.reason;
    });
    results.forEach((r, k) => {
      if (r.status === "fulfilled") set.add(faces[k] as never);
    });
  })();
  loaded.set(scope, run);
  run.catch(() => loaded.delete(scope));
  return run;
}
