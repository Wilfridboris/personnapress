/**
 * The stored crop of a clip and its evaluation (Epic 31, Story 31.7).
 *
 * `clips.crop` is the reframe part of the clip edit description: preview
 * (31.7), the in-browser export (31.9) and the cloud renderer (31.13, mirrored
 * in Python and tested against `shared/fixtures/clipping/crop_path_cases.json`)
 * all read it through `cropCentreAt` and `cropRectAt`. Pure logic, no browser
 * dependency.
 *
 * Shape (version 1):
 *   {
 *     v: 1,
 *     aspect: "9:16" | "1:1" | "16:9",       target output aspect
 *     fit: "crop" | "pad" | "none",          see `fitFor`
 *     mode: "auto" | "manual",               manual wins at export
 *     source: { width, height },             DISPLAYED source size (rotation applied), pixels
 *     path: [[t, x], ...],                   auto keyframes; t = SOURCE seconds, x = crop centre
 *     manual_x: number | null,               fixed crop centre for manual mode
 *     analysis: { status, detector } | null  how the path was made (informational)
 *   }
 *
 * Units: `x` and `manual_x` are the horizontal centre of the crop window as a
 * fraction of the displayed source width (0 left edge, 1 right edge). Times
 * are SOURCE seconds (the same clock as `start_seconds`), rounded to whole
 * microseconds, strictly ascending; keying by source time keeps the path valid
 * when trim or pause cleanup change. Between keyframes the centre is linear in
 * time (eased moves are written as several keyframes); before the first
 * keyframe it is the first value, after the last the last value; an empty path
 * means the centre (0.5).
 */
import type { ClipAspect } from "../outputSpec";

export type CropFit = "crop" | "pad" | "none";
export type CropMode = "auto" | "manual";
/**
 * "faces": the path follows a detected face; "no_faces": none found, centre
 * crop; "detector_unavailable": the detector could not load, centre crop;
 * "not_needed": the fit is "none" or "pad", nothing to follow.
 */
export type ReframeAnalysisStatus = "faces" | "no_faces" | "detector_unavailable" | "not_needed";

export type CropKeyframe = [number, number];

export interface ClipCrop {
  v: 1;
  aspect: ClipAspect;
  fit: CropFit;
  mode: CropMode;
  source: { width: number; height: number };
  path: CropKeyframe[];
  manual_x: number | null;
  analysis: { status: ReframeAnalysisStatus; detector: string | null } | null;
}

export interface CropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Most keyframes a stored path may hold (the server enforces the same cap). */
export const CROP_PATH_MAX_KEYFRAMES = 2000;
/** Aspects within this relative difference count as equal (no crop). */
export const ASPECT_TOLERANCE = 0.01;

const ASPECT_RATIO: Record<ClipAspect, number> = { "9:16": 9 / 16, "1:1": 1, "16:9": 16 / 9 };

export function aspectRatio(aspect: ClipAspect): number {
  const ratio = ASPECT_RATIO[aspect];
  if (ratio === undefined) throw new RangeError(`Unknown aspect: ${aspect}`);
  return ratio;
}

/** Size as shown: a 90 or 270 degree rotation swaps width and height. */
export function displayedSize(
  codedWidth: number,
  codedHeight: number,
  rotation: number,
): { width: number; height: number } {
  const quarter = (((Math.round(rotation / 90) % 4) + 4) % 4) as 0 | 1 | 2 | 3;
  return quarter % 2 === 1
    ? { width: codedHeight, height: codedWidth }
    : { width: codedWidth, height: codedHeight };
}

/**
 * How a source of this displayed size reaches the target aspect:
 * - "none": already at the target aspect (within 1 percent); the whole frame is scaled.
 * - "crop": the target is narrower; a full-height window slides horizontally.
 * - "pad":  the target is wider (a vertical or square source to 16:9, a vertical
 *           source to 1:1); the whole frame is scaled to fit and centred with
 *           bars, never cropped (v1 keeps this simple; there is no vertical path).
 */
export function fitFor(sourceWidth: number, sourceHeight: number, aspect: ClipAspect): CropFit {
  assertSize(sourceWidth, sourceHeight);
  const source = sourceWidth / sourceHeight;
  const target = aspectRatio(aspect);
  if (Math.abs(source - target) / target <= ASPECT_TOLERANCE) return "none";
  return target < source ? "crop" : "pad";
}

/** Crop window width as a fraction of the source width (1 when not cropping). */
export function cropWidthFraction(sourceWidth: number, sourceHeight: number, aspect: ClipAspect): number {
  if (fitFor(sourceWidth, sourceHeight, aspect) !== "crop") return 1;
  return cropWindowSize(sourceWidth, sourceHeight, aspect).width / sourceWidth;
}

/** Keeps a crop centre inside the frame for a window of the given width fraction. */
export function clampCentre(x: number, widthFraction: number): number {
  const half = Math.min(0.5, Math.max(0, widthFraction / 2));
  if (!Number.isFinite(x)) return 0.5;
  return Math.min(1 - half, Math.max(half, x));
}

function evenFloor(n: number): number {
  return Math.max(2, Math.floor(n / 2) * 2);
}

function assertSize(width: number, height: number): void {
  if (!(Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0)) {
    throw new RangeError("Source size must be positive.");
  }
}

function cropWindowSize(sourceWidth: number, sourceHeight: number, aspect: ClipAspect) {
  const height = evenFloor(sourceHeight);
  const width = Math.min(evenFloor(sourceWidth), evenFloor(sourceHeight * aspectRatio(aspect)));
  return { width, height };
}

/**
 * Crop rectangle in displayed source pixels for a centre fraction. Width and
 * height are even (H.264 4:2:0), x is even and the window lies inside the
 * frame. For "none" and "pad" it is the whole (even) frame.
 */
export function cropRectForCentre(
  sourceWidth: number,
  sourceHeight: number,
  aspect: ClipAspect,
  centreX: number,
): CropRect {
  if (fitFor(sourceWidth, sourceHeight, aspect) !== "crop") {
    return { x: 0, y: 0, width: evenFloor(sourceWidth), height: evenFloor(sourceHeight) };
  }
  const { width, height } = cropWindowSize(sourceWidth, sourceHeight, aspect);
  const centre = clampCentre(centreX, width / sourceWidth) * sourceWidth;
  const maxX = evenFloor(sourceWidth) - width;
  const x = Math.min(maxX, Math.max(0, Math.round((centre - width / 2) / 2) * 2));
  return { x, y: 0, width, height };
}

/** Half-up rounding to six decimals: floor(x * 1e6 + 0.5) / 1e6. */
export function roundCentre(x: number): number {
  return Math.floor(x * 1e6 + 0.5) / 1e6;
}

/** The auto path's centre at a source time (linear between keyframes). */
export function evaluateCropPath(path: readonly CropKeyframe[], sourceTime: number): number {
  if (path.length === 0) return 0.5;
  if (sourceTime <= path[0][0]) return path[0][1];
  const last = path[path.length - 1];
  if (sourceTime >= last[0]) return last[1];
  let lo = 0;
  let hi = path.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (path[mid][0] <= sourceTime) lo = mid;
    else hi = mid;
  }
  const [t0, x0] = path[lo];
  const [t1, x1] = path[hi];
  const span = t1 - t0;
  return span <= 0 ? x1 : x0 + ((x1 - x0) * (sourceTime - t0)) / span;
}

/**
 * The crop centre the export uses at a source time: the manual position when
 * mode is manual, otherwise the auto path; 0.5 when the fit is not "crop".
 * Clamped so the window stays inside the frame.
 */
export function cropCentreAt(crop: ClipCrop, sourceTime: number): number {
  if (crop.fit !== "crop") return 0.5;
  const fraction = cropWidthFraction(crop.source.width, crop.source.height, crop.aspect);
  const raw =
    crop.mode === "manual" && crop.manual_x !== null ? crop.manual_x : evaluateCropPath(crop.path, sourceTime);
  // Six decimals first, so renderers in other languages land on the same pixel.
  return roundCentre(clampCentre(roundCentre(raw), fraction));
}

/** The crop rectangle in displayed source pixels at a source time. */
export function cropRectAt(crop: ClipCrop, sourceTime: number): CropRect {
  return cropRectForCentre(crop.source.width, crop.source.height, crop.aspect, cropCentreAt(crop, sourceTime));
}

/**
 * Where the (cropped or whole) frame is drawn in an output of the given size:
 * "crop" and "none" fill it; "pad" scales the whole frame to fit and centres it
 * (bars above and below or left and right). Even sizes and offsets.
 */
export function placementInOutput(
  crop: Pick<ClipCrop, "fit" | "source">,
  outputWidth: number,
  outputHeight: number,
): CropRect {
  if (crop.fit !== "pad") return { x: 0, y: 0, width: outputWidth, height: outputHeight };
  const scale = Math.min(outputWidth / crop.source.width, outputHeight / crop.source.height);
  const width = Math.min(outputWidth, evenFloor(crop.source.width * scale));
  const height = Math.min(outputHeight, evenFloor(crop.source.height * scale));
  const x = Math.floor((outputWidth - width) / 4) * 2;
  const y = Math.floor((outputHeight - height) / 4) * 2;
  return { x, y, width, height };
}

/** A crop with no analysis yet: centred, auto mode. */
export function centreCrop(
  sourceWidth: number,
  sourceHeight: number,
  aspect: ClipAspect,
  analysis: ClipCrop["analysis"] = null,
): ClipCrop {
  return {
    v: 1,
    aspect,
    fit: fitFor(sourceWidth, sourceHeight, aspect),
    mode: "auto",
    source: { width: Math.round(sourceWidth), height: Math.round(sourceHeight) },
    path: [],
    manual_x: null,
    analysis,
  };
}

/** Reads a stored crop; anything that is not a version 1 crop gives null. */
export function parseClipCrop(value: unknown): ClipCrop | null {
  if (typeof value !== "object" || value === null) return null;
  const c = value as Record<string, unknown>;
  if (c.v !== 1) return null;
  if (c.aspect !== "9:16" && c.aspect !== "1:1" && c.aspect !== "16:9") return null;
  if (c.fit !== "crop" && c.fit !== "pad" && c.fit !== "none") return null;
  if (c.mode !== "auto" && c.mode !== "manual") return null;
  const source = c.source as Record<string, unknown> | undefined;
  if (!source || typeof source.width !== "number" || typeof source.height !== "number") return null;
  if (!(source.width > 0 && source.height > 0)) return null;
  if (!Array.isArray(c.path) || c.path.length > CROP_PATH_MAX_KEYFRAMES) return null;
  const path: CropKeyframe[] = [];
  for (const k of c.path as unknown[]) {
    if (!Array.isArray(k) || typeof k[0] !== "number" || typeof k[1] !== "number") return null;
    const [t, x] = k as [number, number];
    if (!Number.isFinite(t) || !Number.isFinite(x) || x < 0 || x > 1) return null;
    if (path.length > 0 && t <= path[path.length - 1][0]) return null; // evaluation needs ascending times
    path.push([t, x]);
  }
  const manual = c.manual_x;
  if (manual !== null && manual !== undefined) {
    if (typeof manual !== "number" || !Number.isFinite(manual) || manual < 0 || manual > 1) return null;
  }
  if (c.mode === "manual" && typeof manual !== "number") return null;
  const a = c.analysis as Record<string, unknown> | null | undefined;
  const statuses = ["faces", "no_faces", "detector_unavailable", "not_needed"];
  const analysis: ClipCrop["analysis"] =
    a && typeof a === "object" && statuses.includes(a.status as string)
      ? { status: a.status as ReframeAnalysisStatus, detector: typeof a.detector === "string" ? a.detector : null }
      : null;
  return {
    v: 1,
    aspect: c.aspect,
    fit: c.fit,
    mode: c.mode,
    source: { width: source.width, height: source.height },
    path,
    manual_x: typeof manual === "number" ? manual : null,
    analysis,
  };
}
