/**
 * Can this local file be opened for clipping? (Epic 31, Story 31.2)
 *
 * Decided per file from the probe's decodable flags (which ask the browser
 * about this file's actual codecs), not from the global H.264 and AAC
 * capability check, so a WebM with Opus audio opens in a browser that lacks
 * AAC decode, and an HEVC file is refused clearly in a browser that cannot
 * decode HEVC. Pure: tested directly.
 */

import { plainClippingMessage, type ClippingErrorCode } from "./engine";
import type { ProbeResult } from "./probe";

export interface RecordingLimits {
  maxRecordingSeconds: number;
  maxAudioPartBytes: number;
}

export type OpenDecision =
  | { ok: true }
  | { ok: false; code: ClippingErrorCode; message: string };

/** "4 hours", "1 hour", or "90 minutes". */
export function formatDurationLimit(seconds: number): string {
  const hours = seconds / 3600;
  if (hours >= 1 && Number.isInteger(hours)) return `${hours} hour${hours === 1 ? "" : "s"}`;
  return `${Math.floor(seconds / 60)} minutes`;
}

export function decideRecordingOpen(probe: ProbeResult, limits: RecordingLimits): OpenDecision {
  if (!probe.hasAudio) {
    return { ok: false, code: "no_audio_track", message: plainClippingMessage("no_audio_track") };
  }
  if (!probe.audioDecodable) {
    return {
      ok: false,
      code: "cannot_decode",
      message: "This browser cannot read the sound in this file. Try an MP4 recording with AAC audio.",
    };
  }
  if (!probe.videoDecodable) {
    return { ok: false, code: "cannot_decode", message: plainClippingMessage("cannot_decode") };
  }
  if (!(probe.duration > 0)) {
    return {
      ok: false,
      code: "cannot_decode",
      message: "The length of this recording could not be read. Try another copy of the file.",
    };
  }
  if (probe.duration > limits.maxRecordingSeconds) {
    return {
      ok: false,
      code: "too_long",
      message: `This recording is longer than the ${formatDurationLimit(limits.maxRecordingSeconds)} limit. Choose a shorter recording.`,
    };
  }
  return { ok: true };
}
