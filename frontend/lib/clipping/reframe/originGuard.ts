/**
 * Same-origin guard for the media worker (Epic 31, Story 31.7, CA-6).
 *
 * MediaPipe Tasks Vision 1.2.3 contains a usage logger that POSTs to a Google
 * endpoint once a minute. The worker therefore replaces its `fetch` with a
 * guarded one before the detector loads: any request to another origin is
 * refused (checked in Chromium: the logger's POST is refused when the detector
 * closes), same-origin requests (the WASM binary and the model) pass.
 * `importScripts`, `XMLHttpRequest.open` and `navigator.sendBeacon` are guarded
 * the same way and `WebSocket` is removed. The guard stays on for the life of
 * the worker: every media worker operation reads local files only, and uploads
 * (31.9 export) must run on the main thread, as the audio upload does (31.2).
 * Pure: tests pass a fake scope.
 */

export function isSameOrigin(input: unknown, origin: string): boolean {
  try {
    const url =
      typeof input === "string" || input instanceof URL
        ? new URL(String(input), origin)
        : new URL((input as { url: string }).url, origin);
    return url.origin === origin || url.protocol === "blob:" || url.protocol === "data:";
  } catch {
    return false;
  }
}

export function guardedFetch(fetchImpl: typeof fetch, origin: string): typeof fetch {
  const guarded = (input: Parameters<typeof fetch>[0], init?: RequestInit) => {
    if (!isSameOrigin(input, origin)) {
      return Promise.reject(new TypeError("Blocked a request to another origin."));
    }
    return fetchImpl(input, init);
  };
  return guarded as typeof fetch;
}

interface GuardScope {
  fetch: typeof fetch;
  import?: (url: string) => Promise<unknown>;
  importScripts?: (...urls: string[]) => void;
  XMLHttpRequest?: { prototype: { open: unknown } };
  WebSocket?: unknown;
  navigator?: { sendBeacon?: (url: string, data?: unknown) => boolean };
  __personnapressOriginGuard?: boolean;
}

/**
 * Installs the guard on a worker scope once, and the `self.import` hook
 * MediaPipe uses in module workers (where `importScripts` is unavailable) to
 * load its same-origin WASM loader. `importModule` must be a real dynamic
 * import the bundler leaves alone.
 */
export function installOriginGuard(
  scope: GuardScope,
  origin: string,
  importModule: (url: string) => Promise<unknown>,
): void {
  if (scope.__personnapressOriginGuard) return;
  scope.fetch = guardedFetch(scope.fetch.bind(scope), origin);
  scope.import = (url: string) =>
    isSameOrigin(url, origin)
      ? importModule(new URL(url, origin).href)
      : Promise.reject(new TypeError("Blocked a module from another origin."));
  const importScripts = scope.importScripts;
  if (typeof importScripts === "function") {
    scope.importScripts = (...urls: string[]) => {
      if (!urls.every((u) => isSameOrigin(u, origin))) {
        throw new TypeError("Blocked a script from another origin.");
      }
      importScripts.apply(scope, urls);
    };
  }
  const xhr = scope.XMLHttpRequest?.prototype;
  if (xhr && typeof xhr.open === "function") {
    const open = xhr.open as (this: unknown, method: string, url: string | URL, ...rest: unknown[]) => unknown;
    xhr.open = function guardedOpen(this: unknown, method: string, url: string | URL, ...rest: unknown[]) {
      if (!isSameOrigin(url, origin)) throw new TypeError("Blocked a request to another origin.");
      return open.call(this, method, url, ...rest);
    };
  }
  const nav = scope.navigator;
  const beacon = nav?.sendBeacon;
  if (nav && typeof beacon === "function") {
    nav.sendBeacon = (url: string, data?: unknown) => (isSameOrigin(url, origin) ? beacon.call(nav, url, data) : false);
  }
  if ("WebSocket" in scope) scope.WebSocket = undefined;
  scope.__personnapressOriginGuard = true;
}
