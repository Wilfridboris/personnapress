/**
 * Main-thread client for the media worker (Epic 31, Story 31.1).
 *
 * `run(op, params, { signal, onProgress })` posts one request and resolves
 * with its typed result. Aborting the signal sends `cancel` and rejects with a
 * `ClippingError` coded `aborted`. A worker crash rejects every pending
 * request with `worker_failed`.
 *
 * Load this module lazily from the Clips area only, for example
 * `const { createMediaWorkerClient } = await import("@/lib/clipping/client")`
 * inside an effect or event handler of a client component, so neither the
 * worker nor Mediabunny is part of any other route.
 */

import "client-only";
import { ClippingError, abortedError, type ClippingErrorCode } from "./engine";
import {
  isWorkerToMainMessage,
  type MainToWorkerMessage,
  type MediaWorkerOp,
  type MediaWorkerOperations,
  type MediaWorkerRequest,
} from "./worker/protocol";

/** The slice of `Worker` the client uses, so tests can pass a fake. */
export interface WorkerLike {
  postMessage(message: MainToWorkerMessage): void;
  addEventListener(type: "message", listener: (event: MessageEvent<unknown>) => void): void;
  addEventListener(type: "error" | "messageerror", listener: (event: Event) => void): void;
  terminate(): void;
}

export interface RunOptions {
  signal?: AbortSignal;
  onProgress?: (fraction: number) => void;
}

export interface MediaWorkerClient {
  run<K extends MediaWorkerOp>(
    op: K,
    params: MediaWorkerOperations[K]["params"],
    options?: RunOptions,
  ): Promise<MediaWorkerOperations[K]["result"]>;
  /** Stop the worker and reject anything pending. */
  terminate(): void;
}

/**
 * Creates the real module worker. The `new Worker(new URL(...), { type:
 * "module" })` expression must stay literal so the bundler can see it.
 */
export function createDefaultMediaWorker(): WorkerLike {
  return new Worker(new URL("./worker/media.worker.ts", import.meta.url), {
    type: "module",
    name: "personnapress-media",
  }) as unknown as WorkerLike;
}

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: ClippingError) => void;
  onProgress?: (fraction: number) => void;
  cleanup: () => void;
}

let requestCounter = 0;

function nextRequestId(): string {
  requestCounter += 1;
  const random =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : Math.random().toString(36).slice(2);
  return `${requestCounter}-${random}`;
}

export function createMediaWorkerClient(
  createWorker: () => WorkerLike = createDefaultMediaWorker,
): MediaWorkerClient {
  let worker: WorkerLike | null = null;
  const pending = new Map<string, Pending>();

  const rejectAll = (error: ClippingError) => {
    for (const [id, entry] of pending) {
      pending.delete(id);
      entry.cleanup();
      entry.reject(error);
    }
  };

  const ensureWorker = (): WorkerLike => {
    if (worker) return worker;
    const created = createWorker();
    created.addEventListener("message", (event) => {
      const message = event.data;
      if (!isWorkerToMainMessage(message)) return;
      const entry = pending.get(message.requestId);
      if (!entry) return;
      if (message.type === "progress") {
        entry.onProgress?.(message.fraction);
        return;
      }
      pending.delete(message.requestId);
      entry.cleanup();
      if (message.type === "result") entry.resolve(message.result);
      else if (message.type === "cancelled") entry.reject(abortedError());
      else
        entry.reject(new ClippingError(message.code as ClippingErrorCode, message.message));
    });
    const fail = () => {
      if (worker !== created) return; // already terminated or replaced
      worker = null;
      rejectAll(new ClippingError("worker_failed"));
      created.terminate();
    };
    created.addEventListener("error", fail);
    // A reply that cannot be deserialised would otherwise leave its request hanging.
    created.addEventListener("messageerror", fail);
    worker = created;
    return created;
  };

  return {
    run(op, params, options = {}) {
      const { signal, onProgress } = options;
      if (signal?.aborted) return Promise.reject(abortedError());
      // A crashed worker was dropped; ensureWorker starts a fresh one.
      let target: WorkerLike;
      try {
        target = ensureWorker();
      } catch {
        return Promise.reject(new ClippingError("worker_failed"));
      }
      const requestId = nextRequestId();
      return new Promise((resolve, reject) => {
        const onAbort = () => {
          if (!pending.has(requestId)) return;
          target.postMessage({ type: "cancel", requestId });
          // Reject right away; a late "cancelled" for this id is ignored.
          const entry = pending.get(requestId);
          pending.delete(requestId);
          entry?.cleanup();
          reject(abortedError());
        };
        signal?.addEventListener("abort", onAbort, { once: true });
        pending.set(requestId, {
          resolve: resolve as (value: unknown) => void,
          reject,
          onProgress,
          cleanup: () => signal?.removeEventListener("abort", onAbort),
        });
        const request = { type: "request", requestId, op, params } as MediaWorkerRequest;
        try {
          target.postMessage(request);
        } catch {
          pending.delete(requestId);
          signal?.removeEventListener("abort", onAbort);
          reject(new ClippingError("worker_failed"));
        }
      });
    },
    terminate() {
      const current = worker;
      worker = null;
      rejectAll(abortedError());
      current?.terminate();
    },
  };
}
