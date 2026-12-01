/**
 * Clipping capability detection (Epic 31, Story 31.1).
 *
 * `detectClippingCapabilities` runs WebCodecs `isConfigSupported` probes
 * through an injectable `CodecProbeEnvironment`, so it is testable without
 * WebCodecs. `decideClippingSupport` is pure and turns the report into one of
 * three outcomes the UI acts on (D-1, D-5):
 * - `full`: edit and export locally (the default export target is local only
 *   when a hardware H.264 encoder is reported, cloud otherwise; Story 31.9).
 * - `local_export_unavailable`: edit, but export in the cloud only.
 * - `unsupported`: no editor; show a plain message naming what is needed.
 */

import {
  AAC_LC_CODEC_STRING,
  H264_HIGH_CODEC_STRING,
  OUTPUT_AUDIO_BITRATE,
  OUTPUT_AUDIO_CHANNELS,
  OUTPUT_AUDIO_SAMPLE_RATE,
  OUTPUT_FRAME_RATE,
  getClipOutputSpec,
  type ClipQuality,
} from "./outputSpec";

export interface CodecProbeEnvironment {
  /** VideoDecoder, VideoEncoder, AudioDecoder and AudioEncoder all exist. */
  hasWebCodecs: boolean;
  hasWorker: boolean;
  hasOffscreenCanvas: boolean;
  /** Phone or tablet: the editor is desktop only (D-5). */
  isMobile: boolean;
  isVideoDecoderConfigSupported(config: VideoDecoderConfig): Promise<boolean>;
  isVideoEncoderConfigSupported(config: VideoEncoderConfig): Promise<boolean>;
  isAudioDecoderConfigSupported(config: AudioDecoderConfig): Promise<boolean>;
  isAudioEncoderConfigSupported(config: AudioEncoderConfig): Promise<boolean>;
}

export interface EncoderSupport {
  supported: boolean;
  /** A hardware encoder was reported for this configuration. */
  hardware: boolean;
}

export interface ClippingCapabilities {
  webCodecs: boolean;
  worker: boolean;
  offscreenCanvas: boolean;
  mobile: boolean;
  /** H.264 decode at 1920x1080. */
  videoDecode: boolean;
  /** AAC-LC decode at 48 kHz stereo. */
  audioDecode: boolean;
  /** H.264 encode at the 9:16 output sizes (1080x1920 and 720x1280). */
  videoEncode: Record<ClipQuality, EncoderSupport>;
  /** AAC-LC encode at the output audio settings. */
  audioEncode: boolean;
  /** Any hardware H.264 encoder was reported. */
  hardwareEncoder: boolean;
}

export type UnsupportedReason =
  | "mobile_device"
  | "no_webcodecs"
  | "no_worker"
  | "no_video_decode"
  | "no_audio_decode"
  | "check_failed";

export type LocalExportUnavailableReason =
  | "no_video_encode"
  | "no_audio_encode"
  | "no_offscreen_canvas";

export type ClippingSupport =
  | {
      status: "full";
      /** Default export target for Story 31.9 (D-1). */
      preferredExport: "local" | "cloud";
      /** Highest local output quality this browser can encode. */
      localQuality: ClipQuality;
      capabilities: ClippingCapabilities;
    }
  | {
      status: "local_export_unavailable";
      reason: LocalExportUnavailableReason;
      message: string;
      capabilities: ClippingCapabilities;
    }
  | {
      status: "unsupported";
      reason: UnsupportedReason;
      message: string;
      capabilities: ClippingCapabilities;
    };

/** What the unsupported message asks for. Shared by every unsupported reason. */
export const CLIPPING_REQUIREMENT =
  "a current desktop version of Chrome or Edge";

const UNSUPPORTED_MESSAGES: Record<UnsupportedReason, string> = {
  mobile_device: `The clip editor works on a computer, not on a phone or tablet. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
  no_webcodecs: `This browser cannot process video on your computer. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
  no_worker: `This browser cannot run video work in the background. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
  no_video_decode: `This browser cannot read H.264 video. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
  no_audio_decode: `This browser cannot read AAC audio, which is needed to transcribe a recording. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
  check_failed: `This browser could not be checked for video editing. Open PersonnaPress in ${CLIPPING_REQUIREMENT} to edit clips.`,
};

const LOCAL_EXPORT_MESSAGES: Record<LocalExportUnavailableReason, string> = {
  no_video_encode:
    "This computer cannot create H.264 video in the browser, so clips will be exported in the cloud.",
  no_audio_encode:
    "This computer cannot create AAC audio in the browser, so clips will be exported in the cloud.",
  no_offscreen_canvas:
    "This browser cannot draw video frames in the background, so clips will be exported in the cloud.",
};

/** A probe that never settles counts as unsupported after this long. */
export const PROBE_TIMEOUT_MS = 5_000;

async function safeProbe(
  probe: () => Promise<boolean>,
  timeoutMs: number,
): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    return (await Promise.race([probe(), timeout])) === true;
  } catch {
    return false;
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

function videoEncoderConfig(
  quality: ClipQuality,
  hardwareAcceleration: HardwareAcceleration,
): VideoEncoderConfig {
  const spec = getClipOutputSpec("9:16", quality);
  return {
    codec: H264_HIGH_CODEC_STRING,
    width: spec.width,
    height: spec.height,
    bitrate: spec.video.bitrate,
    framerate: OUTPUT_FRAME_RATE,
    hardwareAcceleration,
    avc: { format: "avc" },
  };
}

const AUDIO_CONFIG = {
  codec: AAC_LC_CODEC_STRING,
  sampleRate: OUTPUT_AUDIO_SAMPLE_RATE,
  numberOfChannels: OUTPUT_AUDIO_CHANNELS,
};

/** Probe every capability the clipping feature needs. Never throws. */
export async function detectClippingCapabilities(
  env: CodecProbeEnvironment,
  timeoutMs: number = PROBE_TIMEOUT_MS,
): Promise<ClippingCapabilities> {
  const none: EncoderSupport = { supported: false, hardware: false };
  if (!env.hasWebCodecs) {
    return {
      webCodecs: false,
      worker: env.hasWorker,
      offscreenCanvas: env.hasOffscreenCanvas,
      mobile: env.isMobile,
      videoDecode: false,
      audioDecode: false,
      videoEncode: { "1080p": none, "720p": none },
      audioEncode: false,
      hardwareEncoder: false,
    };
  }

  const probe = (fn: () => Promise<boolean>) => safeProbe(fn, timeoutMs);
  const encoder = async (quality: ClipQuality): Promise<EncoderSupport> => {
    const [supported, hardware] = await Promise.all([
      probe(() =>
        env.isVideoEncoderConfigSupported(videoEncoderConfig(quality, "no-preference")),
      ),
      probe(() =>
        env.isVideoEncoderConfigSupported(videoEncoderConfig(quality, "prefer-hardware")),
      ),
    ]);
    // A hardware report only counts when the configuration is supported at all.
    return { supported: supported || hardware, hardware };
  };

  const [videoDecode, audioDecode, enc1080, enc720, audioEncode] = await Promise.all([
    probe(() =>
      env.isVideoDecoderConfigSupported({
        codec: H264_HIGH_CODEC_STRING,
        codedWidth: 1920,
        codedHeight: 1080,
      }),
    ),
    probe(() => env.isAudioDecoderConfigSupported(AUDIO_CONFIG)),
    encoder("1080p"),
    encoder("720p"),
    probe(() =>
      env.isAudioEncoderConfigSupported({ ...AUDIO_CONFIG, bitrate: OUTPUT_AUDIO_BITRATE }),
    ),
  ]);

  return {
    webCodecs: true,
    worker: env.hasWorker,
    offscreenCanvas: env.hasOffscreenCanvas,
    mobile: env.isMobile,
    videoDecode,
    audioDecode,
    videoEncode: { "1080p": enc1080, "720p": enc720 },
    audioEncode,
    hardwareEncoder: enc1080.hardware || enc720.hardware,
  };
}

/** Pure decision from a capability report. Checks run in a fixed order. */
export function decideClippingSupport(caps: ClippingCapabilities): ClippingSupport {
  const unsupported = (reason: UnsupportedReason): ClippingSupport => ({
    status: "unsupported",
    reason,
    message: UNSUPPORTED_MESSAGES[reason],
    capabilities: caps,
  });
  if (caps.mobile) return unsupported("mobile_device");
  if (!caps.webCodecs) return unsupported("no_webcodecs");
  if (!caps.worker) return unsupported("no_worker");
  if (!caps.videoDecode) return unsupported("no_video_decode");
  if (!caps.audioDecode) return unsupported("no_audio_decode");

  const cloudOnly = (reason: LocalExportUnavailableReason): ClippingSupport => ({
    status: "local_export_unavailable",
    reason,
    message: LOCAL_EXPORT_MESSAGES[reason],
    capabilities: caps,
  });
  const enc1080 = caps.videoEncode["1080p"];
  const enc720 = caps.videoEncode["720p"];
  if (!enc1080.supported && !enc720.supported) return cloudOnly("no_video_encode");
  if (!caps.audioEncode) return cloudOnly("no_audio_encode");
  if (!caps.offscreenCanvas) return cloudOnly("no_offscreen_canvas");

  // Local is the default only at a quality a hardware encoder covers (D-1).
  const hardwareQuality: ClipQuality | null = enc1080.hardware
    ? "1080p"
    : enc720.hardware
      ? "720p"
      : null;
  return {
    status: "full",
    preferredExport: hardwareQuality ? "local" : "cloud",
    localQuality: hardwareQuality ?? (enc1080.supported ? "1080p" : "720p"),
    capabilities: caps,
  };
}

/** The decision used when the capability check itself fails. */
export function checkFailedSupport(): ClippingSupport {
  const none: EncoderSupport = { supported: false, hardware: false };
  return {
    status: "unsupported",
    reason: "check_failed",
    message: UNSUPPORTED_MESSAGES.check_failed,
    capabilities: {
      webCodecs: false,
      worker: false,
      offscreenCanvas: false,
      mobile: false,
      videoDecode: false,
      audioDecode: false,
      videoEncode: { "1080p": none, "720p": none },
      audioEncode: false,
      hardwareEncoder: false,
    },
  };
}

interface NavigatorLike {
  userAgent?: string;
  maxTouchPoints?: number;
  userAgentData?: { mobile?: boolean };
}

/** Phone or tablet detection from a navigator-like object. Pure. */
export function isMobileNavigator(nav: NavigatorLike | undefined): boolean {
  if (!nav) return false;
  if (nav.userAgentData && typeof nav.userAgentData.mobile === "boolean") {
    if (nav.userAgentData.mobile) return true;
  }
  const ua = nav.userAgent ?? "";
  if (/Android|iPhone|iPad|iPod|Mobile|Silk|Kindle/i.test(ua)) return true;
  // iPadOS reports a desktop Safari user agent; touch points give it away.
  if (/Macintosh/i.test(ua) && (nav.maxTouchPoints ?? 0) > 1) return true;
  // Android tablets in desktop-site mode report a Linux user agent with touch.
  if (/Linux/i.test(ua) && !/X11|CrOS/i.test(ua) && (nav.maxTouchPoints ?? 0) > 1) return true;
  return false;
}

/**
 * Whether module workers (`{ type: "module" }`) are supported: browsers that
 * support them read the `type` option. The probe worker is terminated at once.
 */
export function supportsModuleWorker(scope: typeof globalThis = globalThis): boolean {
  const WorkerCtor = (scope as { Worker?: typeof Worker }).Worker;
  if (typeof WorkerCtor !== "function") return false;
  let read = false;
  try {
    const options = {
      get type(): WorkerType {
        read = true;
        return "module";
      },
    };
    new WorkerCtor("data:application/javascript,", options as WorkerOptions).terminate();
  } catch {
    // Construction may fail (for example a CSP); only the option read matters.
  }
  return read;
}

async function supportedOf(
  result: Promise<{ supported?: boolean }> | undefined,
): Promise<boolean> {
  if (!result) return false;
  const value = await result;
  return value?.supported === true;
}

/** The real environment, read from browser globals. Call only in the browser. */
export function createBrowserCodecEnvironment(
  scope: typeof globalThis = globalThis,
): CodecProbeEnvironment {
  const g = scope as typeof globalThis & Record<string, unknown>;
  const hasWebCodecs =
    typeof g.VideoDecoder === "function" &&
    typeof g.VideoEncoder === "function" &&
    typeof g.AudioDecoder === "function" &&
    typeof g.AudioEncoder === "function";
  return {
    hasWebCodecs,
    hasWorker: supportsModuleWorker(scope),
    hasOffscreenCanvas: typeof g.OffscreenCanvas === "function",
    isMobile: isMobileNavigator(g.navigator as NavigatorLike | undefined),
    isVideoDecoderConfigSupported: (config) =>
      supportedOf(g.VideoDecoder?.isConfigSupported(config)),
    isVideoEncoderConfigSupported: (config) =>
      supportedOf(g.VideoEncoder?.isConfigSupported(config)),
    isAudioDecoderConfigSupported: (config) =>
      supportedOf(g.AudioDecoder?.isConfigSupported(config)),
    isAudioEncoderConfigSupported: (config) =>
      supportedOf(g.AudioEncoder?.isConfigSupported(config)),
  };
}
