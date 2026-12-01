/**
 * The `analyze-reframe` worker operation (Epic 31, Story 31.7).
 *
 * Samples frames at the given source times, scales each to about 320 px wide
 * on an OffscreenCanvas, runs the face detector, closes every frame (also on
 * error and cancel), then picks the primary subject and smooths the camera
 * path. A detector that cannot load gives a centre crop with
 * `analysis.status = "detector_unavailable"`; a frame the detector fails on
 * counts as a gap. Pure of worker globals: canvas and detector are injected.
 */
import { sampleVideoFrames } from "../decodeStream";
import { ClippingError, throwIfAborted, type MediaInputHandle } from "../engine";
import type { ClipAspect } from "../outputSpec";
import { centreCrop, cropWidthFraction, fitFor, type ClipCrop } from "./cropPath";
import type { DetectorImage, FaceDetectorLike, FaceDetectorLoader } from "./detector";
import { choosePrimarySubjects, smoothCropPath, type FaceSample, type PrimarySubjects } from "./smoothing";

export interface AnalyzeReframeParams {
  file: Blob;
  /** Ascending source times to sample (`planReframeSamples`). */
  timestamps: number[];
  aspect: ClipAspect;
}

export interface AnalyzeReframeResult {
  crop: ClipCrop;
  samples: number;
  framesRead: number;
  framesWithFaces: number;
  people: PrimarySubjects["people"];
}

/** A 2D context `EngineVideoSample.draw` can draw into. */
export type CanvasDrawTarget = OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D;

export interface AnalysisCanvas {
  image: DetectorImage;
  context: CanvasDrawTarget;
}

export type CreateAnalysisCanvas = (width: number, height: number) => AnalysisCanvas;

export const ANALYSIS_WIDTH = 320;

export const defaultAnalysisCanvas: CreateAnalysisCanvas = (width, height) => {
  const canvas = new OffscreenCanvas(width, height);
  const context = canvas.getContext("2d");
  if (!context) throw new Error("No 2D context");
  return { image: canvas, context };
};

export interface AnalyzeReframeContext {
  signal: AbortSignal;
  progress: (fraction: number) => void;
  loadDetector?: FaceDetectorLoader;
  createCanvas?: CreateAnalysisCanvas;
}

export async function analyzeReframe(
  handle: MediaInputHandle,
  { timestamps, aspect }: Omit<AnalyzeReframeParams, "file">,
  { signal, progress, loadDetector, createCanvas = defaultAnalysisCanvas }: AnalyzeReframeContext,
): Promise<AnalyzeReframeResult> {
  throwIfAborted(signal);
  const raw = await handle.readProbe();
  // Display size: rotation is already applied, so all crop maths work in the shown orientation.
  const width = raw.video?.displayWidth ?? 0;
  const height = raw.video?.displayHeight ?? 0;
  if (!(width > 0 && height > 0)) throw new ClippingError("no_video_track");
  const empty = { samples: timestamps.length, framesRead: 0, framesWithFaces: 0, people: "none" as const };
  if (fitFor(width, height, aspect) !== "crop") {
    progress(1);
    return { ...empty, crop: centreCrop(width, height, aspect, { status: "not_needed", detector: null }) };
  }

  let detector: FaceDetectorLike | null = null;
  try {
    if (loadDetector) detector = await loadDetector();
  } catch (error) {
    console.warn("[clipping worker] face detector unavailable", error);
    detector = null;
  }
  if (signal.aborted) {
    detector?.close();
    throwIfAborted(signal);
  }
  if (!detector) {
    progress(1);
    return {
      ...empty,
      crop: centreCrop(width, height, aspect, { status: "detector_unavailable", detector: null }),
    };
  }

  try {
    progress(0.05);
    const scale = Math.min(1, ANALYSIS_WIDTH / width);
    const w = Math.max(2, Math.round(width * scale));
    const h = Math.max(2, Math.round(height * scale));
    const canvas = createCanvas(w, h);
    const samples: FaceSample[] = [];
    let framesRead = 0;
    let framesWithFaces = 0;
    let index = 0;
    const stream = sampleVideoFrames(handle, timestamps, {
      signal,
      onProgress: (f) => progress(0.05 + 0.9 * f),
    });
    for await (const sample of stream) {
      if (index >= timestamps.length) {
        sample?.close();
        break;
      }
      const t = timestamps[index];
      index += 1;
      if (sample === null) {
        samples.push({ t, faces: null });
        continue;
      }
      try {
        framesRead += 1;
        sample.draw(canvas.context, 0, 0, w, h);
        const faces = await detector.detect(canvas.image, w, h);
        if (faces.length > 0) framesWithFaces += 1;
        samples.push({ t, faces });
      } catch (error) {
        console.warn("[clipping worker] face detection failed on a frame", error);
        samples.push({ t, faces: null });
      } finally {
        sample.close();
      }
      throwIfAborted(signal);
    }
    const subjects = choosePrimarySubjects(samples);
    const path = smoothCropPath(
      samples.map((s) => s.t),
      subjects.centres,
      cropWidthFraction(width, height, aspect),
    );
    const crop = centreCrop(width, height, aspect, {
      status: subjects.people === "none" ? "no_faces" : "faces",
      detector: detector.id,
    });
    crop.path = path;
    progress(1);
    return { crop, samples: timestamps.length, framesRead, framesWithFaces, people: subjects.people };
  } finally {
    detector.close();
  }
}
