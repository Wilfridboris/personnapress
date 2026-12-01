/**
 * Demux and decode streams (Epic 31, Story 31.1).
 *
 * Async iteration of decoded video frames and audio blocks over a source time
 * range, with cancellation by `AbortSignal` and progress reporting. Memory
 * stays bounded (CNFR-4): one sample is in flight at a time, pulled on demand.
 *
 * Ownership rule: every yielded sample belongs to the consumer, which must
 * call `close()` on it (also when it stops early). Samples the stream decoded
 * but did not hand over (after an abort) are closed by the stream. Breaking
 * out of a `for await` loop, an abort, or an error all end the underlying
 * decoder.
 *
 * Designed to run inside the media worker (CA-2); it has no DOM dependency.
 */

import {
  ClippingError,
  abortedError,
  throwIfAborted,
  type Closable,
  type EngineAudioSample,
  type EngineVideoSample,
  type MediaInputHandle,
} from "./engine";
import type { TimeRange } from "./timeline";

export interface StreamOptions {
  signal?: AbortSignal;
  /** Called after each sample with the fraction of the range covered, 0 to 1. */
  onProgress?: (fraction: number) => void;
}

interface TimedSample extends Closable {
  timestamp: number;
  duration: number;
}

function validateRange(range: TimeRange): void {
  if (
    !Number.isFinite(range.start) ||
    !Number.isFinite(range.end) ||
    range.start < 0 ||
    range.end <= range.start
  ) {
    throw new ClippingError("invalid_range");
  }
}

/** Resolves when the signal aborts (never resolves without a signal). */
function abortPromise(signal: AbortSignal | undefined): {
  promise: Promise<"aborted">;
  cleanup: () => void;
} {
  if (!signal) return { promise: new Promise(() => {}), cleanup: () => {} };
  let onAbort: (() => void) | undefined;
  const promise = new Promise<"aborted">((resolve) => {
    onAbort = () => resolve("aborted");
    signal.addEventListener("abort", onAbort, { once: true });
  });
  return {
    promise,
    cleanup: () => {
      if (onAbort) signal.removeEventListener("abort", onAbort);
    },
  };
}

/**
 * Wrap a sample source with abort, progress, and ownership handling.
 * Exported for the stream functions below and for later pipelines (31.2, 31.9).
 */
export async function* guardSampleStream<T extends TimedSample | null>(
  source: AsyncIterable<T>,
  options: StreamOptions & { range?: TimeRange } = {},
): AsyncGenerator<T, void, unknown> {
  const { signal, onProgress, range } = options;
  throwIfAborted(signal);
  const iterator = source[Symbol.asyncIterator]();
  const abort = abortPromise(signal);
  let finished = false;
  let nextPending = false;
  let lastFraction = 0;
  try {
    while (true) {
      const next = iterator.next();
      nextPending = true;
      const winner = await Promise.race([next, abort.promise]);
      if (winner === "aborted") {
        // The pending sample, if one arrives, is closed rather than leaked.
        next.then((r) => r.value?.close(), () => {});
        throw abortedError();
      }
      nextPending = false;
      if (winner.done) {
        finished = true;
        // A stream that ends early (range past the media end) still completes.
        if (onProgress && range && lastFraction < 1) onProgress(1);
        return;
      }
      const sample = winner.value;
      if (signal?.aborted) {
        sample?.close();
        throw abortedError();
      }
      if (onProgress && range && sample) {
        const covered = sample.timestamp + sample.duration - range.start;
        const fraction = covered / (range.end - range.start);
        lastFraction = Math.min(1, Math.max(0, fraction));
        onProgress(lastFraction);
      }
      yield sample;
    }
  } finally {
    abort.cleanup();
    if (!finished && iterator.return) {
      const ending = Promise.resolve(iterator.return()).catch(() => {});
      // After an early break the decoder is shut down before the caller goes
      // on (so it may dispose the input safely). With a decode still pending
      // (abort) it is not awaited, so cancellation is never blocked.
      if (!nextPending) await ending;
    }
  }
}

/** Decoded video frames for a source range, in presentation order. */
export async function* decodeVideoRange(
  handle: MediaInputHandle,
  range: TimeRange,
  options: StreamOptions = {},
): AsyncGenerator<EngineVideoSample, void, unknown> {
  validateRange(range);
  yield* guardSampleStream(handle.videoSamples(range.start, range.end), {
    ...options,
    range,
  });
}

/** Decoded audio blocks for a source range, in presentation order. */
export async function* decodeAudioRange(
  handle: MediaInputHandle,
  range: TimeRange,
  options: StreamOptions = {},
): AsyncGenerator<EngineAudioSample, void, unknown> {
  validateRange(range);
  yield* guardSampleStream(handle.audioSamples(range.start, range.end), {
    ...options,
    range,
  });
}

/**
 * One frame per timestamp (for example reframe analysis in Story 31.7).
 * Yields null where no frame is shown. Progress counts requested timestamps.
 */
export async function* sampleVideoFrames(
  handle: MediaInputHandle,
  timestamps: readonly number[],
  options: StreamOptions = {},
): AsyncGenerator<EngineVideoSample | null, void, unknown> {
  for (const t of timestamps) {
    if (!Number.isFinite(t) || t < 0) throw new ClippingError("invalid_range");
  }
  const total = timestamps.length;
  let seen = 0;
  const { onProgress, signal } = options;
  if (total === 0) {
    throwIfAborted(signal);
    onProgress?.(1);
    return;
  }
  for await (const sample of guardSampleStream(handle.videoSamplesAt(timestamps), { signal })) {
    seen += 1;
    onProgress?.(total === 0 ? 1 : seen / total);
    yield sample;
  }
}
