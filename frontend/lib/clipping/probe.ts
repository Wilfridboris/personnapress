/**
 * Probe a local recording (Epic 31, Story 31.1).
 *
 * Reads only the metadata the library needs (container header, track info,
 * the first packets for frame rate), through the adapter's ranged reads.
 */

import {
  ClippingError,
  type ContainerName,
  type MediaEngineAdapter,
  type MediaInputHandle,
} from "./engine";

export interface ProbeResult {
  fileName: string | null;
  /** Size of the local file in bytes. */
  byteSize: number;
  container: ContainerName;
  mimeType: string | null;
  /** Seconds. */
  duration: number;
  /** Display size in pixels, rotation applied. */
  width: number;
  height: number;
  /** Clockwise degrees the frames are rotated for display. */
  rotation: 0 | 90 | 180 | 270;
  /** Frames per second, rounded to 3 decimals; null if unknown. */
  frameRate: number | null;
  videoCodec: string | null;
  videoDecodable: boolean;
  hasAudio: boolean;
  audioCodec: string | null;
  audioDecodable: boolean;
  audioSampleRate: number | null;
  audioChannels: number | null;
}

/** Probe an already opened handle (the caller keeps ownership). */
export async function probeHandle(
  handle: MediaInputHandle,
  file: Blob,
): Promise<ProbeResult> {
  const raw = await handle.readProbe();
  if (!raw.video) throw new ClippingError("no_video_track");
  const duration = Number.isFinite(raw.duration) && raw.duration > 0 ? raw.duration : 0;
  const frameRate =
    raw.video.frameRate !== null && Number.isFinite(raw.video.frameRate) && raw.video.frameRate > 0
      ? Math.round(raw.video.frameRate * 1000) / 1000
      : null;
  const name = (file as Partial<File>).name;
  return {
    fileName: typeof name === "string" ? name : null,
    byteSize: file.size,
    container: raw.container,
    mimeType: raw.mimeType,
    duration,
    width: raw.video.displayWidth,
    height: raw.video.displayHeight,
    rotation: raw.video.rotation,
    frameRate,
    videoCodec: raw.video.codec,
    videoDecodable: raw.video.decodable,
    hasAudio: raw.audio !== null,
    audioCodec: raw.audio?.codec ?? null,
    audioDecodable: raw.audio?.decodable ?? false,
    audioSampleRate: raw.audio?.sampleRate ?? null,
    audioChannels: raw.audio?.numberOfChannels ?? null,
  };
}

/** Open, probe, and release a local file. */
export async function probeMediaFile(
  file: Blob,
  adapter: MediaEngineAdapter,
): Promise<ProbeResult> {
  const handle = await adapter.open(file);
  try {
    return await probeHandle(handle, file);
  } finally {
    handle.dispose();
  }
}
