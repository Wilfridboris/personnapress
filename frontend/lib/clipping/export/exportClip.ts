/**
 * Local clip export pipeline (Story 31.9), run inside the media worker.
 *
 * For each kept piece of the clip timeline (CA-3) it decodes the source video
 * and audio together, interleaved by clip time so neither track runs far
 * ahead of the other, and:
 * - picks the source frame for every output frame (`schedule.ts`), draws it
 *   cropped or padded (`cropRectAt`, `placementInOutput`) onto an
 *   OffscreenCanvas at the output size, draws the captions
 *   (`drawCaptions(ctx, layout, clipTime)`), and hands the canvas to the H.264
 *   encoder; each `addVideoFrame` resolves only when the encoder can take more
 *   (backpressure);
 * - resamples the audio to 48 kHz stereo with 5 ms fades at every cut
 *   (`audioMapping.ts`) and hands it to the AAC encoder.
 *
 * Memory: at most one held source frame, one incoming frame, one audio block
 * and the resampler's small window are alive at a time; every sample is closed
 * as soon as it is no longer needed (also on cancel and error). The muxed MP4
 * is buffered in memory by the writer (fast start needs the whole index first;
 * a clip is at most 90 seconds, about 92 MB at 1080p).
 */
import { decodeAudioRange, decodeVideoRange } from "../decodeStream";
import {
  ClippingError,
  throwIfAborted,
  type ClipMp4Writer,
  type ClipWriterSpec,
  type ClipWriterSupport,
  type EngineAudioSample,
  type EngineVideoSample,
  type MediaInputHandle,
} from "../engine";
import { getClipOutputSpec, type ClipAspect, type ClipOutputSpec, type ClipQuality } from "../outputSpec";
import { centreCrop, cropRectAt, placementInOutput, type ClipCrop } from "../reframe/cropPath";
import type { ClipTimeline } from "../timeline";
import { drawCaptions, type CaptionContext } from "../captions/render";
import type { CaptionLayout } from "../captions/layout";
import { createFramePicker, planOutputFrames, type PieceFrames } from "./schedule";
import { createPieceResampler, pieceSampleRanges, type PieceSamples } from "./audioMapping";
import { videoMaxBytes } from "@/lib/videoLimit";

export type ExportCanvasContext = CaptionContext & {
  fillRect(x: number, y: number, w: number, h: number): void;
};

export interface ExportCanvas {
  width: number;
  height: number;
  getContext(kind: "2d"): unknown;
}

export interface ExportClipOptions {
  timeline: ClipTimeline;
  crop: ClipCrop | null;
  quality: ClipQuality;
  /** Called once with the canvas context to lay the captions out (null when off). */
  layoutCaptions?: (ctx: ExportCanvasContext, aspect: ClipAspect) => Promise<CaptionLayout | null> | CaptionLayout | null;
  writer: ClipWriterSupport;
  createCanvas: (width: number, height: number) => ExportCanvas;
  signal: AbortSignal;
  progress: (fraction: number) => void;
  now?: () => number;
}

export interface ExportClipResult {
  blob: Blob;
  mimeType: "video/mp4";
  byteSize: number;
  aspect: ClipAspect;
  quality: ClipQuality;
  width: number;
  height: number;
  frameRate: number;
  frames: number;
  audioSamples: number;
  /** Seconds of output video. */
  durationSeconds: number;
  hasSourceAudio: boolean;
  encoder: "hardware" | "software";
  elapsedSeconds: number;
  /** Clip seconds encoded per wall-clock second (above 1 is faster than real time). */
  realtimeFactor: number;
}

/** An encoder may go over its target, and the file has more in it than pictures and sound. */
const SIZE_MARGIN = 0.85;

/** The picture quality of the spec, lowered only as far as a long clip needs to stay under the upload limit. */
export function fittingVideoBitrate(spec: ClipOutputSpec, seconds: number, maxBytes = videoMaxBytes()): number {
  const fits = Math.floor((maxBytes * 8 * SIZE_MARGIN) / seconds) - spec.audio.bitrate;
  return Math.min(spec.video.bitrate, Math.max(fits, 500_000));
}

export function writerSpecFor(spec: ClipOutputSpec, seconds: number): ClipWriterSpec {
  return {
    width: spec.width,
    height: spec.height,
    frameRate: spec.frameRate,
    videoCodecString: spec.video.codecString,
    videoBitrate: fittingVideoBitrate(spec, seconds),
    keyFrameIntervalSeconds: spec.video.keyFrameIntervalSeconds,
    audioSampleRate: spec.audio.sampleRate,
    audioChannels: spec.audio.numberOfChannels,
    audioBitrate: spec.audio.bitrate,
  };
}

/** Map an encoder or muxer failure to a stable export error code. */
export function toExportError(error: unknown): ClippingError {
  if (error instanceof ClippingError) return error;
  const name = (error as { name?: unknown })?.name;
  const message = String((error as { message?: unknown })?.message ?? "");
  if (name === "AbortError") return new ClippingError("aborted");
  if (name === "QuotaExceededError" || /out of memory|allocation failed|array buffer allocation/i.test(message)) {
    return new ClippingError("out_of_memory");
  }
  if (error instanceof RangeError && /memory|allocat/i.test(message)) return new ClippingError("out_of_memory");
  if (name === "NotSupportedError") return new ClippingError("cannot_encode");
  if (name === "EncodingError" || name === "OperationError" || name === "InvalidStateError") {
    return new ClippingError("encoder_lost");
  }
  return new ClippingError("unknown");
}

interface ExportState {
  framesDone: number;
  audioSamples: number;
}

export async function exportClip(handle: MediaInputHandle, options: ExportClipOptions): Promise<ExportClipResult> {
  const { timeline, quality, writer: support, signal, progress } = options;
  const now = options.now ?? (() => performance.now());
  throwIfAborted(signal);
  if (!(timeline.duration > 0)) throw new ClippingError("invalid_range");

  const probe = await handle.readProbe();
  if (!probe.video) throw new ClippingError("no_video_track");
  if (!probe.video.decodable) throw new ClippingError("cannot_decode");
  const hasSourceAudio = Boolean(probe.audio && probe.audio.decodable);
  const source = { width: probe.video.displayWidth, height: probe.video.displayHeight };
  const crop = options.crop ?? centreCrop(source.width, source.height, "9:16");
  const spec = getClipOutputSpec(crop.aspect, quality);
  const writerSpec = writerSpecFor(spec, timeline.duration);

  const mode = await support.videoEncodeMode(writerSpec);
  if (mode === "unsupported") throw new ClippingError("cannot_encode");
  throwIfAborted(signal);

  const canvas = options.createCanvas(spec.width, spec.height);
  const ctx = canvas.getContext("2d") as ExportCanvasContext | null;
  if (!ctx) throw new ClippingError("cannot_encode");
  const layout = options.layoutCaptions ? await options.layoutCaptions(ctx, crop.aspect) : null;
  throwIfAborted(signal);

  const plan = planOutputFrames(timeline, spec.frameRate);
  const audioPieces = hasSourceAudio ? pieceSampleRanges(timeline, spec.audio.sampleRate) : [];
  const started = now();
  let writer: ClipMp4Writer | null = null;
  try {
    writer = await support.createMp4Writer(canvas as unknown as OffscreenCanvas, writerSpec, {
      hardware: mode === "hardware",
      withAudio: hasSourceAudio,
    });
    const state: ExportState = { framesDone: 0, audioSamples: 0 };
    const report = () => progress(Math.min(0.97, (state.framesDone / Math.max(1, plan.frameCount)) * 0.97));
    for (const pieceFrames of plan.pieces) {
      const audioPiece = audioPieces.find((a) => a.piece === pieceFrames.piece) ?? null;
      await exportPiece({
        handle,
        pieceFrames,
        audioPiece,
        frameDuration: 1 / spec.frameRate,
        draw: (sample, sourceTime, clipTime) => drawFrame(ctx, sample, crop, sourceTime, spec, layout, clipTime),
        writer,
        signal,
        sampleRate: spec.audio.sampleRate,
        state,
        report,
      });
    }
    // Audio pieces without video frames (rounding at the very end) are silent: nothing to add.
    throwIfAborted(signal);
    const blob = await writer.finish();
    throwIfAborted(signal);
    progress(1);
    const elapsedSeconds = Math.max(0.001, (now() - started) / 1000);
    return {
      blob,
      mimeType: "video/mp4",
      byteSize: blob.size,
      aspect: crop.aspect,
      quality,
      width: spec.width,
      height: spec.height,
      frameRate: spec.frameRate,
      frames: state.framesDone,
      // What was actually written, not the planned total (a dropped piece would be over-reported).
      audioSamples: hasSourceAudio ? state.audioSamples : 0,
      durationSeconds: plan.duration,
      hasSourceAudio,
      encoder: mode,
      elapsedSeconds,
      realtimeFactor: plan.duration / elapsedSeconds,
    };
  } catch (error) {
    await writer?.abort().catch(() => {});
    if (signal.aborted) throw new ClippingError("aborted");
    throw toExportError(error);
  }
}

/** Draw one source frame into the output canvas, then the captions. */
export function drawFrame(
  ctx: ExportCanvasContext,
  sample: EngineVideoSample | null,
  crop: ClipCrop,
  sourceTime: number,
  output: { width: number; height: number },
  layout: CaptionLayout | null,
  clipTime: number,
): void {
  ctx.fillStyle = "#000000";
  ctx.fillRect(0, 0, output.width, output.height);
  if (sample) {
    const ctx2d = ctx as unknown as OffscreenCanvasRenderingContext2D;
    // The stored crop is in the displayed size it was made on; scale to this frame.
    const sx = sample.displayWidth / crop.source.width;
    const sy = sample.displayHeight / crop.source.height;
    if (crop.fit === "crop") {
      const r = cropRectAt(crop, sourceTime);
      const scale = output.width / (r.width * sx);
      sample.draw(ctx2d, -r.x * sx * scale, -r.y * sy * scale, sample.displayWidth * scale, sample.displayHeight * scale);
    } else {
      const p = placementInOutput(crop, output.width, output.height);
      sample.draw(ctx2d, p.x, p.y, p.width, p.height);
    }
  }
  if (layout) drawCaptions(ctx, layout, clipTime);
}

interface PieceArgs {
  handle: MediaInputHandle;
  pieceFrames: PieceFrames;
  audioPiece: PieceSamples | null;
  frameDuration: number;
  draw: (sample: EngineVideoSample | null, sourceTime: number, clipTime: number) => void;
  writer: ClipMp4Writer;
  signal: AbortSignal;
  sampleRate: number;
  state: ExportState;
  report: () => void;
}

/** One piece: video and audio interleaved by clip time. */
async function exportPiece(args: PieceArgs): Promise<void> {
  const { handle, pieceFrames, audioPiece, frameDuration, draw, writer, signal, sampleRate, state, report } = args;
  const range = { start: pieceFrames.sourceStart, end: pieceFrames.sourceEnd };
  const picker = createFramePicker(pieceFrames.sourceTimes);
  const video = decodeVideoRange(handle, range, { signal });
  const audio = audioPiece ? decodeAudioRange(handle, range, { signal }) : null;
  const resampler = audioPiece ? createPieceResampler(audioPiece, { outRate: sampleRate }) : null;
  let held: EngineVideoSample | null = null;
  let videoDone = false;
  let audioDone = !audio;
  let videoClock = pieceFrames.clipTimes[0] ?? 0;
  let audioClock = audioPiece ? audioPiece.outStart / sampleRate : Infinity;

  const emit = async (indexes: number[], sample: EngineVideoSample | null) => {
    for (const i of indexes) {
      throwIfAborted(signal);
      const c = pieceFrames.clipTimes[i];
      draw(sample, pieceFrames.sourceTimes[i], c);
      await writer.addVideoFrame(c, frameDuration);
      state.framesDone += 1;
      videoClock = c;
      report();
    }
  };
  const writeChunk = async (chunk: { start: number; planes: Float32Array[] } | null) => {
    if (!chunk) return;
    await writer.addAudio(chunk.planes, chunk.start / sampleRate);
    state.audioSamples += chunk.planes[0].length;
  };

  try {
    while (!videoDone || !audioDone) {
      throwIfAborted(signal);
      if (!videoDone && (audioDone || videoClock <= audioClock)) {
        const next = await video.next();
        if (next.done) {
          videoDone = true;
          await emit(picker.rest(), held);
          continue;
        }
        const sample = next.value;
        try {
          await emit(picker.before(sample.timestamp), held ?? sample);
        } catch (error) {
          sample.close();
          throw error;
        }
        held?.close();
        held = sample;
        if (picker.done()) {
          videoDone = true;
          await video.return(undefined);
        }
      } else if (audio && resampler) {
        const next = await audio.next();
        if (next.done) {
          audioDone = true;
          await writeChunk(resampler.finish());
          continue;
        }
        const block: EngineAudioSample = next.value;
        let planes: Float32Array[];
        try {
          planes = block.readPlanar();
        } finally {
          block.close();
        }
        await writeChunk(resampler.push({ timestamp: block.timestamp, sampleRate: block.sampleRate, planes }));
        audioClock = resampler.position / sampleRate;
        if (resampler.done) {
          audioDone = true;
          await audio.return(undefined);
        }
      } else {
        audioDone = true;
      }
    }
  } finally {
    held?.close();
    held = null;
    // Ends the decoders (closes undelivered samples) on error and cancel.
    await Promise.allSettled([video.return(undefined), audio?.return(undefined)]);
  }
}
