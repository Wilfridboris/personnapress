/**
 * Shared clip output spec (Epic 31, Story 31.1).
 *
 * Defined ONCE and consumed by the local export worker (Story 31.9) and the
 * cloud renderer on Modal (Story 31.13, which mirrors these values in Python).
 * Pure data with no browser dependency, so it is safe to import anywhere.
 *
 * Platform limits (duration, size) are NOT here: they come from the Story 29.1
 * constraint-map (CA-5). This file fixes only how a clip is encoded.
 */

export type ClipAspect = "9:16" | "1:1" | "16:9";
export type ClipQuality = "1080p" | "720p";

export interface ClipOutputSpec {
  aspect: ClipAspect;
  quality: ClipQuality;
  width: number;
  height: number;
  frameRate: number;
  container: "mp4";
  /** MP4 "fast start": the moov box is written before the media data. */
  fastStart: true;
  video: {
    codec: "avc";
    /** WebCodecs codec string: H.264 High profile, level 4.0 (1080p30). */
    codecString: string;
    bitrate: number;
    /** Seconds between key frames. */
    keyFrameIntervalSeconds: number;
  };
  audio: {
    codec: "aac";
    /** WebCodecs codec string: AAC-LC. */
    codecString: string;
    sampleRate: number;
    numberOfChannels: number;
    bitrate: number;
  };
}

export const H264_HIGH_CODEC_STRING = "avc1.640028";
export const AAC_LC_CODEC_STRING = "mp4a.40.2";
export const OUTPUT_FRAME_RATE = 30;
export const OUTPUT_AUDIO_SAMPLE_RATE = 48_000;
export const OUTPUT_AUDIO_CHANNELS = 2;
export const OUTPUT_AUDIO_BITRATE = 128_000;
export const OUTPUT_KEY_FRAME_INTERVAL_SECONDS = 2;

const DIMENSIONS: Record<ClipQuality, Record<ClipAspect, [number, number]>> = {
  "1080p": { "9:16": [1080, 1920], "1:1": [1080, 1080], "16:9": [1920, 1080] },
  "720p": { "9:16": [720, 1280], "1:1": [720, 720], "16:9": [1280, 720] },
};

const VIDEO_BITRATE: Record<ClipQuality, number> = {
  "1080p": 8_000_000,
  "720p": 4_000_000,
};

export const CLIP_ASPECTS: readonly ClipAspect[] = ["9:16", "1:1", "16:9"];
export const CLIP_QUALITIES: readonly ClipQuality[] = ["1080p", "720p"];

/** The one output spec for an aspect and quality (default 9:16 at 1080p). */
export function getClipOutputSpec(
  aspect: ClipAspect = "9:16",
  quality: ClipQuality = "1080p",
): ClipOutputSpec {
  const dims = DIMENSIONS[quality]?.[aspect];
  if (!dims) {
    throw new RangeError(`Unknown clip output: ${aspect} at ${quality}`);
  }
  const [width, height] = dims;
  return {
    aspect,
    quality,
    width,
    height,
    frameRate: OUTPUT_FRAME_RATE,
    container: "mp4",
    fastStart: true,
    video: {
      codec: "avc",
      codecString: H264_HIGH_CODEC_STRING,
      bitrate: VIDEO_BITRATE[quality],
      keyFrameIntervalSeconds: OUTPUT_KEY_FRAME_INTERVAL_SECONDS,
    },
    audio: {
      codec: "aac",
      codecString: AAC_LC_CODEC_STRING,
      sampleRate: OUTPUT_AUDIO_SAMPLE_RATE,
      numberOfChannels: OUTPUT_AUDIO_CHANNELS,
      bitrate: OUTPUT_AUDIO_BITRATE,
    },
  };
}
