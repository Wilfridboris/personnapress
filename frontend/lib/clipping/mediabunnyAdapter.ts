/**
 * The real media engine adapter, backed by Mediabunny (MPL-2.0, pinned in
 * package.json; see Story 31.1 for the library decision).
 *
 * Mediabunny is loaded with a dynamic import so it only lands in the chunk of
 * the code that opens a file (the media worker), never in a page bundle.
 * `BlobSource` reads the `File` by byte ranges with a bounded cache, so a
 * multi-gigabyte recording is never loaded whole.
 */

import {
  ClippingError,
  type AudioEncoderSupport,
  type ClipMp4Writer,
  type ClipWriterSpec,
  type ClipWriterSupport,
  type ContainerName,
  type VideoEncodeMode,
  type EngineAudioSample,
  type EngineVideoSample,
  type MediaEngineAdapter,
  type MediaInputHandle,
  type RawProbe,
} from "./engine";

type Mediabunny = typeof import("mediabunny");

let modulePromise: Promise<Mediabunny> | null = null;

function loadMediabunny(): Promise<Mediabunny> {
  if (!modulePromise) {
    modulePromise = import("mediabunny").catch((error: unknown) => {
      modulePromise = null;
      throw error;
    });
  }
  return modulePromise;
}

/** Frames read to estimate the frame rate without scanning the whole file. */
const FRAME_RATE_SAMPLE_PACKETS = 120;

function wrapVideoSample(sample: import("mediabunny").VideoSample): EngineVideoSample {
  return {
    timestamp: sample.timestamp,
    duration: sample.duration,
    displayWidth: sample.displayWidth,
    displayHeight: sample.displayHeight,
    toVideoFrame: () => sample.toVideoFrame(),
    draw: (context, dx, dy, dWidth, dHeight) => {
      if ((dWidth === undefined) !== (dHeight === undefined)) {
        throw new RangeError("dWidth and dHeight must be given together");
      }
      if (dWidth !== undefined && dHeight !== undefined) {
        sample.draw(context, dx, dy, dWidth, dHeight);
      } else {
        sample.draw(context, dx, dy);
      }
    },
    close: () => sample.close(),
  };
}

function wrapAudioSample(sample: import("mediabunny").AudioSample): EngineAudioSample {
  return {
    timestamp: sample.timestamp,
    duration: sample.duration,
    sampleRate: sample.sampleRate,
    numberOfChannels: sample.numberOfChannels,
    numberOfFrames: sample.numberOfFrames,
    toAudioData: () => sample.toAudioData(),
    readMono: () => readMonoFloat32(sample),
    readPlanar: () => readPlanarFloat32(sample),
    close: () => sample.close(),
  };
}

/** Average every channel into one Float32Array (planar float copy per channel). */
export function readMonoFloat32(sample: {
  numberOfFrames: number;
  numberOfChannels: number;
  copyTo(destination: Float32Array, options: { planeIndex: number; format: "f32-planar" }): void;
}): Float32Array {
  const frames = sample.numberOfFrames;
  const channels = Math.max(1, sample.numberOfChannels);
  const mono = new Float32Array(frames);
  if (channels === 1) {
    sample.copyTo(mono, { planeIndex: 0, format: "f32-planar" });
    return mono;
  }
  const plane = new Float32Array(frames);
  for (let c = 0; c < channels; c += 1) {
    sample.copyTo(plane, { planeIndex: c, format: "f32-planar" });
    for (let i = 0; i < frames; i += 1) mono[i] += plane[i];
  }
  const scale = 1 / channels;
  for (let i = 0; i < frames; i += 1) mono[i] *= scale;
  return mono;
}

/** Every channel as its own float plane (Story 31.9 export). */
export function readPlanarFloat32(sample: {
  numberOfFrames: number;
  numberOfChannels: number;
  copyTo(destination: Float32Array, options: { planeIndex: number; format: "f32-planar" }): void;
}): Float32Array[] {
  const planes: Float32Array[] = [];
  for (let c = 0; c < Math.max(1, sample.numberOfChannels); c += 1) {
    const plane = new Float32Array(sample.numberOfFrames);
    sample.copyTo(plane, { planeIndex: c, format: "f32-planar" });
    planes.push(plane);
  }
  return planes;
}

interface VideoEncoderGlobal {
  isConfigSupported(config: VideoEncoderConfig): Promise<{ supported?: boolean }>;
}

/** H.264 encode probe through WebCodecs: hardware first, then any encoder. */
export async function probeVideoEncodeMode(
  spec: ClipWriterSpec,
  encoder: VideoEncoderGlobal | undefined = (globalThis as { VideoEncoder?: VideoEncoderGlobal }).VideoEncoder,
): Promise<VideoEncodeMode> {
  if (!encoder) return "unsupported";
  const base: VideoEncoderConfig = {
    codec: spec.videoCodecString,
    width: spec.width,
    height: spec.height,
    bitrate: spec.videoBitrate,
    framerate: spec.frameRate,
  };
  const check = async (hardwareAcceleration: HardwareAcceleration) => {
    try {
      return (await encoder.isConfigSupported({ ...base, hardwareAcceleration })).supported === true;
    } catch {
      return false;
    }
  };
  if (await check("prefer-hardware")) return "hardware";
  if (await check("no-preference")) return "software";
  return "unsupported";
}

/** Fast-start MP4 with H.264 from a canvas and AAC from float planes (Story 31.9). */
function createMediabunnyClipWriter(): ClipWriterSupport {
  return {
    videoEncodeMode: (spec) => probeVideoEncodeMode(spec),
    async createMp4Writer(canvas, spec, { hardware, withAudio }): Promise<ClipMp4Writer> {
      const mb = await loadMediabunny();
      const target = new mb.BufferTarget();
      const output = new mb.Output({ format: new mb.Mp4OutputFormat({ fastStart: "in-memory" }), target });
      const video = new mb.CanvasSource(canvas, {
        codec: "avc",
        bitrate: spec.videoBitrate,
        keyFrameInterval: spec.keyFrameIntervalSeconds,
        fullCodecString: spec.videoCodecString,
        hardwareAcceleration: hardware ? "prefer-hardware" : "no-preference",
        latencyMode: "quality",
      });
      output.addVideoTrack(video, { frameRate: spec.frameRate });
      const audio = withAudio
        ? new mb.AudioSampleSource({ codec: "aac", bitrate: spec.audioBitrate })
        : null;
      if (audio) output.addAudioTrack(audio);
      await output.start();
      let done = false;
      return {
        addVideoFrame: (timestamp, duration) => video.add(timestamp, duration),
        async addAudio(planes, timestamp) {
          if (!audio || planes.length === 0 || planes[0].length === 0) return;
          const frames = planes[0].length;
          const data = new Float32Array(frames * planes.length);
          planes.forEach((p, c) => data.set(p, c * frames));
          const sample = new mb.AudioSample({
            data,
            format: "f32-planar",
            numberOfChannels: planes.length,
            sampleRate: spec.audioSampleRate,
            timestamp,
          });
          try {
            await audio.add(sample);
          } finally {
            sample.close();
          }
        },
        async finish() {
          done = true;
          try {
            video.close();
            audio?.close();
            await output.finalize();
          } catch (error) {
            await output.cancel().catch(() => {});
            throw error;
          }
          if (!target.buffer) throw new ClippingError("unknown");
          return new Blob([target.buffer], { type: "video/mp4" });
        },
        async abort() {
          if (done) return;
          done = true;
          await output.cancel().catch(() => {});
        },
      };
    },
  };
}

/** Opus in WebM through Mediabunny's encoder and muxer (Story 31.2). */
function createMediabunnyAudioEncoder(): AudioEncoderSupport {
  return {
    async canEncodeOpus(sampleRate, bitrate) {
      try {
        const mb = await loadMediabunny();
        return await mb.canEncodeAudio("opus", {
          numberOfChannels: 1,
          sampleRate,
          quality: new mb.Quality({ bitrate }),
        });
      } catch {
        return false;
      }
    },
    async createOpusWebmWriter(sampleRate, bitrate) {
      const mb = await loadMediabunny();
      const target = new mb.BufferTarget();
      const output = new mb.Output({ format: new mb.WebMOutputFormat(), target });
      const source = new mb.AudioSampleSource({ codec: "opus", quality: new mb.Quality({ bitrate }) });
      output.addAudioTrack(source);
      await output.start();
      let written = 0;
      let done = false;
      return {
        async write(samples) {
          if (samples.length === 0) return;
          const sample = new mb.AudioSample({
            data: samples,
            format: "f32",
            numberOfChannels: 1,
            sampleRate,
            timestamp: written / sampleRate,
          });
          try {
            await source.add(sample);
          } finally {
            sample.close();
          }
          written += samples.length;
        },
        async finish() {
          done = true;
          try {
            source.close();
            await output.finalize();
          } catch (error) {
            await output.cancel().catch(() => {});
            throw error;
          }
          if (!target.buffer) throw new ClippingError("unknown");
          return new Blob([target.buffer], { type: "audio/webm" });
        },
        async abort() {
          if (done) return;
          done = true;
          await output.cancel().catch(() => {});
        },
      };
    },
  };
}

async function* mapSamples<S, T>(
  source: AsyncGenerator<S, void, unknown>,
  wrap: (sample: S) => T,
): AsyncGenerator<T, void, unknown> {
  try {
    for await (const sample of source) {
      yield wrap(sample);
    }
  } finally {
    // Ends the library generator early so its decoder is closed.
    await source.return(undefined);
  }
}

async function* mapNullableSamples<S, T>(
  source: AsyncGenerator<S | null, void, unknown>,
  wrap: (sample: S) => T,
): AsyncGenerator<T | null, void, unknown> {
  try {
    for await (const sample of source) {
      yield sample === null ? null : wrap(sample);
    }
  } finally {
    await source.return(undefined);
  }
}

/** Clockwise rotation in degrees, snapped to a quarter turn in 0 to 270. */
export function normaliseRotation(value: number): 0 | 90 | 180 | 270 {
  if (!Number.isFinite(value)) return 0;
  const r = ((Math.round(value / 90) * 90) % 360 + 360) % 360;
  return r as 0 | 90 | 180 | 270;
}

export function createMediabunnyAdapter(): MediaEngineAdapter {
  return {
    audioEncoder: createMediabunnyAudioEncoder(),
    clipWriter: createMediabunnyClipWriter(),
    async open(file: Blob): Promise<MediaInputHandle> {
      const mb = await loadMediabunny();
      const input = new mb.Input({
        source: new mb.BlobSource(file),
        formats: [mb.MP4, mb.QTFF, mb.MATROSKA, mb.WEBM],
      });

      let format: import("mediabunny").InputFormat;
      try {
        format = await input.getFormat();
      } catch (error) {
        input.dispose();
        if (error instanceof mb.UnsupportedInputFormatError) {
          throw new ClippingError("unsupported_file");
        }
        throw error;
      }

      const container: ContainerName =
        format === mb.MP4
          ? "mp4"
          : format === mb.QTFF
            ? "mov"
            : format === mb.WEBM
              ? "webm"
              : format === mb.MATROSKA
                ? "mkv"
                : "other";

      let disposed = false;
      const assertOpen = () => {
        if (disposed) throw new ClippingError("unknown", "This recording was closed. Select the file again.");
      };
      const videoTrack = () => {
        assertOpen();
        return input.getPrimaryVideoTrack();
      };
      const audioTrack = () => {
        assertOpen();
        return input.getPrimaryAudioTrack();
      };

      return {
        async readProbe(): Promise<RawProbe> {
          const [video, audio, mimeType] = await Promise.all([
            videoTrack(),
            audioTrack(),
            input.getMimeType().catch(() => null),
          ]);
          const duration = await input.computeDuration();
          let videoInfo: RawProbe["video"] = null;
          if (video) {
            const [codec, displayWidth, displayHeight, rotation, decodable, stats] =
              await Promise.all([
                video.getCodec(),
                video.getDisplayWidth(),
                video.getDisplayHeight(),
                video.getRotation(),
                video.canDecode(),
                video.computePacketStats(FRAME_RATE_SAMPLE_PACKETS).catch(() => null),
              ]);
            videoInfo = {
              codec,
              displayWidth,
              displayHeight,
              rotation: normaliseRotation(rotation),
              frameRate: stats ? stats.averagePacketRate : null,
              decodable,
            };
          }
          let audioInfo: RawProbe["audio"] = null;
          if (audio) {
            const [codec, sampleRate, numberOfChannels, decodable] = await Promise.all([
              audio.getCodec(),
              audio.getSampleRate(),
              audio.getNumberOfChannels(),
              audio.canDecode(),
            ]);
            audioInfo = { codec, sampleRate, numberOfChannels, decodable };
          }
          return { container, mimeType, duration, video: videoInfo, audio: audioInfo };
        },

        async *videoSamples(start, end) {
          const track = await videoTrack();
          if (!track) throw new ClippingError("no_video_track");
          if (!(await track.canDecode())) throw new ClippingError("cannot_decode");
          const sink = new mb.VideoSampleSink(track);
          yield* mapSamples(sink.samples(start, end), wrapVideoSample);
        },

        async *videoSamplesAt(timestamps) {
          const track = await videoTrack();
          if (!track) throw new ClippingError("no_video_track");
          if (!(await track.canDecode())) throw new ClippingError("cannot_decode");
          const sink = new mb.VideoSampleSink(track);
          yield* mapNullableSamples(sink.samplesAtTimestamps(timestamps), wrapVideoSample);
        },

        async *audioSamples(start, end) {
          const track = await audioTrack();
          if (!track) throw new ClippingError("no_audio_track");
          if (!(await track.canDecode())) throw new ClippingError("cannot_decode");
          const sink = new mb.AudioSampleSink(track);
          yield* mapSamples(sink.samples(start, end), wrapAudioSample);
        },

        dispose() {
          if (disposed) return;
          disposed = true;
          input.dispose();
        },
      };
    },
  };
}
