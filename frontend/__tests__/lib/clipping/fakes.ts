/**
 * Test fakes for the clipping engine (jsdom has no WebCodecs). Not a test file.
 */
import type {
  CodecProbeEnvironment,
} from "@/lib/clipping/capabilities";
import type {
  EngineAudioSample,
  EngineVideoSample,
  MediaEngineAdapter,
  MediaInputHandle,
  RawProbe,
} from "@/lib/clipping/engine";

export function fakeEnvironment(
  overrides: Partial<CodecProbeEnvironment> = {},
): CodecProbeEnvironment {
  return {
    hasWebCodecs: true,
    hasWorker: true,
    hasOffscreenCanvas: true,
    isMobile: false,
    isVideoDecoderConfigSupported: async () => true,
    isVideoEncoderConfigSupported: async () => true,
    isAudioDecoderConfigSupported: async () => true,
    isAudioEncoderConfigSupported: async () => true,
    ...overrides,
  };
}

export interface FakeSampleLog {
  created: number;
  closed: number;
}

export function fakeVideoSample(
  timestamp: number,
  duration: number,
  log: FakeSampleLog,
): EngineVideoSample {
  log.created += 1;
  let closed = false;
  return {
    timestamp,
    duration,
    displayWidth: 1920,
    displayHeight: 1080,
    toVideoFrame: () => {
      throw new Error("not in jsdom");
    },
    draw: () => {},
    close: () => {
      if (!closed) {
        closed = true;
        log.closed += 1;
      }
    },
  };
}

export function fakeAudioSample(
  timestamp: number,
  duration: number,
  log: FakeSampleLog,
): EngineAudioSample {
  log.created += 1;
  let closed = false;
  return {
    timestamp,
    duration,
    sampleRate: 48000,
    numberOfChannels: 2,
    numberOfFrames: Math.round(duration * 48000),
    toAudioData: () => {
      throw new Error("not in jsdom");
    },
    readMono: () => new Float32Array(Math.round(duration * 48000)),
    readPlanar: () => [new Float32Array(Math.round(duration * 48000)), new Float32Array(Math.round(duration * 48000))],
    close: () => {
      if (!closed) {
        closed = true;
        log.closed += 1;
      }
    },
  };
}

export const DEFAULT_RAW_PROBE: RawProbe = {
  container: "mp4",
  mimeType: 'video/mp4; codecs="avc1.640028, mp4a.40.2"',
  duration: 3600.5,
  video: {
    codec: "avc",
    displayWidth: 1920,
    displayHeight: 1080,
    rotation: 0,
    frameRate: 29.97002997,
    decodable: true,
  },
  audio: { codec: "aac", sampleRate: 48000, numberOfChannels: 2, decodable: true },
};

export interface FakeHandleOptions {
  probe?: RawProbe;
  /** Frame duration in seconds for the generated video samples. */
  frameDuration?: number;
  /** Optional delay (ms) before each sample is produced. */
  delayMs?: number;
  log?: FakeSampleLog;
}

export interface FakeHandle extends MediaInputHandle {
  log: FakeSampleLog;
  disposed: number;
  generatorsFinished: number;
}

export function fakeHandle(options: FakeHandleOptions = {}): FakeHandle {
  const log = options.log ?? { created: 0, closed: 0 };
  const frame = options.frameDuration ?? 1 / 30;
  const delay = options.delayMs ?? 0;
  const handle: FakeHandle = {
    log,
    disposed: 0,
    generatorsFinished: 0,
    readProbe: async () => options.probe ?? DEFAULT_RAW_PROBE,
    async *videoSamples(start, end) {
      try {
        for (let t = start; t < end - 1e-9; t += frame) {
          if (delay) await new Promise((r) => setTimeout(r, delay));
          yield fakeVideoSample(t, frame, log);
        }
      } finally {
        handle.generatorsFinished += 1;
      }
    },
    async *videoSamplesAt(timestamps) {
      try {
        for (const t of timestamps) {
          yield t > 100 ? null : fakeVideoSample(t, frame, log);
        }
      } finally {
        handle.generatorsFinished += 1;
      }
    },
    async *audioSamples(start, end) {
      try {
        for (let t = start; t < end - 1e-9; t += 0.5) {
          yield fakeAudioSample(t, Math.min(0.5, end - t), log);
        }
      } finally {
        handle.generatorsFinished += 1;
      }
    },
    dispose() {
      handle.disposed += 1;
    },
  };
  return handle;
}

export function fakeAdapter(handle: MediaInputHandle | (() => MediaInputHandle)): MediaEngineAdapter {
  return {
    open: async () => (typeof handle === "function" ? handle() : handle),
  };
}
