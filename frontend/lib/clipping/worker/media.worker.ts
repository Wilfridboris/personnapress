/**
 * Media worker entry (Epic 31, Story 31.1). A module worker: the main thread
 * creates it with
 *   new Worker(new URL("./worker/media.worker.ts", import.meta.url), { type: "module" })
 * (see `client.ts`), which Turbopack and webpack both detect and bundle as a
 * separate chunk served from the app's own origin (CA-6). Mediabunny is pulled
 * in only here, through the adapter's dynamic import.
 */

import { createMediabunnyAdapter } from "../mediabunnyAdapter";
import { createDefaultOperations, createMediaWorkerHandler } from "./handler";
import type { WorkerToMainMessage } from "./protocol";

/** The slice of DedicatedWorkerGlobalScope used here (the project lib is "dom"). */
interface WorkerScope {
  postMessage(message: WorkerToMainMessage): void;
  addEventListener(type: "message", listener: (event: MessageEvent<unknown>) => void): void;
}

const scope = self as unknown as WorkerScope;

const handleMessage = createMediaWorkerHandler({
  operations: createDefaultOperations(createMediabunnyAdapter()),
  post: (message) => scope.postMessage(message),
});

scope.addEventListener("message", (event) => {
  handleMessage(event.data);
});
