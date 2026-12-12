/**
 * Remembered recording file handles (Story 34-42).
 *
 * Where the browser has the File System Access picker (`showOpenFilePicker`),
 * the file the user chooses for a recording is remembered as a
 * `FileSystemFileHandle` in IndexedDB (database `pp-clipping`, store
 * `handles`). Each key is scoped to the signed-in user: a SHA-256 of the
 * account email (the only user identity the browser can read, from
 * `/account/me`) plus the recording id, so another user of this browser is
 * never offered the file. Only the handle is stored, never the video bytes. After a reload, `reopen` asks for read permission on a user click and
 * returns the file again. Browsers without the picker (Firefox, Safari) use a
 * plain file input and nothing is remembered.
 *
 * Every function fails soft: a missing API, a blocked database or a stale
 * handle reads as "nothing remembered", so the caller falls back to the picker.
 */

import { accountApi } from "@/lib/api";

const DB_NAME = "pp-clipping";
const STORE = "handles";
const DB_VERSION = 1;

/** The permission calls Chromium adds to handles (not in the TypeScript DOM lib yet). */
interface PermissionHandle extends FileSystemFileHandle {
  queryPermission?: (descriptor: { mode: "read" | "readwrite" }) => Promise<PermissionState>;
  requestPermission?: (descriptor: { mode: "read" | "readwrite" }) => Promise<PermissionState>;
}

interface OpenFilePickerOptions {
  multiple?: boolean;
  excludeAcceptAllOption?: boolean;
  types?: { description?: string; accept: Record<string, string[]> }[];
}

type ShowOpenFilePicker = (options?: OpenFilePickerOptions) => Promise<FileSystemFileHandle[]>;

function picker(): ShowOpenFilePicker | null {
  if (typeof window === "undefined") return null;
  const fn = (window as unknown as { showOpenFilePicker?: ShowOpenFilePicker }).showOpenFilePicker;
  return typeof fn === "function" ? fn.bind(window) : null;
}

/** The browser can pick a file with a handle that can be remembered. */
export function canRememberFiles(): boolean {
  return picker() !== null && typeof indexedDB !== "undefined";
}

function openDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    let request: IDBOpenDBRequest;
    let settled = false;
    const settle = (db: IDBDatabase | null) => {
      settled = true;
      resolve(db);
    };
    try {
      request = indexedDB.open(DB_NAME, DB_VERSION);
    } catch {
      settle(null);
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    request.onsuccess = () => {
      // Opened after a block already answered "no database": close it, nobody uses it.
      if (settled) request.result.close();
      else settle(request.result);
    };
    request.onerror = () => {
      if (!settled) settle(null);
    };
    request.onblocked = () => {
      if (!settled) settle(null);
    };
  });
}

async function withStore<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest,
  fallback: T,
): Promise<T> {
  const db = await openDb();
  if (!db) return fallback;
  return new Promise<T>((resolve) => {
    try {
      const tx = db.transaction(STORE, mode);
      const request = run(tx.objectStore(STORE));
      let value: T = fallback;
      request.onsuccess = () => {
        value = (request.result as T) ?? fallback;
      };
      tx.oncomplete = () => {
        db.close();
        resolve(value);
      };
      tx.onerror = () => {
        db.close();
        resolve(fallback);
      };
      tx.onabort = () => {
        db.close();
        resolve(fallback);
      };
    } catch {
      db.close();
      resolve(fallback);
    }
  });
}

/** How long a resolved user key is reused, so a click never waits on the network before asking permission. */
const OWNER_TTL_MS = 60_000;
let ownerCache: { key: string; at: number } | null = null;

async function sha256Hex(text: string): Promise<string | null> {
  const subtle = typeof crypto !== "undefined" ? crypto.subtle : undefined;
  if (!subtle) return null;
  const digest = await subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * The signed-in user's key: a SHA-256 of the account email (never the email
 * itself). Null when it cannot be read; nothing is then remembered or offered.
 */
export async function currentOwnerKey(): Promise<string | null> {
  if (ownerCache && Date.now() - ownerCache.at < OWNER_TTL_MS) return ownerCache.key;
  try {
    const me = await accountApi.getMe();
    const email = me?.email?.trim().toLowerCase();
    if (!email) return null;
    const key = await sha256Hex(email);
    if (!key) return null;
    ownerCache = { key, at: Date.now() };
    return key;
  } catch {
    return null;
  }
}

/** Forget the cached user key (tests, or after signing out without a reload). */
export function resetOwnerKey(): void {
  ownerCache = null;
}

async function storeKey(recordingId: string): Promise<string | null> {
  const owner = await currentOwnerKey();
  return owner ? `${owner}:${recordingId}` : null;
}

/** The remembered handle for a recording of the signed-in user, or null. */
export async function getFileHandle(recordingId: string): Promise<FileSystemFileHandle | null> {
  const key = await storeKey(recordingId);
  if (!key) return null;
  const value = await withStore<unknown>("readonly", (s) => s.get(key), null);
  return value && typeof (value as FileSystemFileHandle).getFile === "function"
    ? (value as FileSystemFileHandle)
    : null;
}

/** Remember the handle for a recording (replaces an earlier one). Only the handle, never the bytes. */
export async function rememberFileHandle(recordingId: string, handle: FileSystemFileHandle): Promise<void> {
  const key = await storeKey(recordingId);
  if (!key) return;
  await withStore<unknown>("readwrite", (s) => s.put(handle, key), null);
}

/** Forget a recording's handle (after the recording is deleted, or when it no longer opens). */
export async function forgetFileHandle(recordingId: string): Promise<void> {
  const key = await storeKey(recordingId);
  if (!key) return;
  await withStore<unknown>("readwrite", (s) => s.delete(key), null);
}

export type ReopenResult =
  | { status: "opened"; file: File; handle: FileSystemFileHandle }
  /** Nothing remembered for this recording, or the browser cannot remember files. */
  | { status: "none" }
  /** The user did not allow reading the file. */
  | { status: "denied" }
  /** The remembered file moved, was deleted or cannot be read; the handle is forgotten. */
  | { status: "gone" };

/**
 * Open the remembered file again. Call it from a click: the browser may ask
 * the user to allow reading the file (`requestPermission`).
 */
export async function reopenFile(recordingId: string): Promise<ReopenResult> {
  const handle = (await getFileHandle(recordingId)) as PermissionHandle | null;
  if (!handle) return { status: "none" };
  try {
    let permission: PermissionState = "granted";
    if (handle.queryPermission) permission = await handle.queryPermission({ mode: "read" });
    if (permission !== "granted" && handle.requestPermission) {
      permission = await handle.requestPermission({ mode: "read" });
    }
    if (permission !== "granted") return { status: "denied" };
  } catch {
    return { status: "denied" };
  }
  try {
    const file = await handle.getFile();
    return { status: "opened", file, handle };
  } catch {
    await forgetFileHandle(recordingId);
    return { status: "gone" };
  }
}

/** Video types offered by the picker; the same list as the file inputs. */
const VIDEO_TYPES: OpenFilePickerOptions["types"] = [
  {
    description: "Video",
    accept: { "video/*": [".mp4", ".mov", ".webm", ".mkv", ".m4v"] },
  },
];

export type PickResult =
  | { status: "picked"; file: File; handle: FileSystemFileHandle }
  | { status: "cancelled" }
  /** No picker with handles here: use a plain file input. */
  | { status: "unsupported" };

/** Ask for a video with the handle picker. Call it from a click. */
export async function pickFileWithHandle(): Promise<PickResult> {
  const show = picker();
  if (!show) return { status: "unsupported" };
  try {
    const [handle] = await show({ multiple: false, types: VIDEO_TYPES });
    if (!handle) return { status: "cancelled" };
    return { status: "picked", file: await handle.getFile(), handle };
  } catch (e) {
    // AbortError when the user closes the picker; SecurityError without a click.
    if (e instanceof DOMException && e.name === "SecurityError") return { status: "unsupported" };
    return { status: "cancelled" };
  }
}

/** The store as one object, so components can take a fake in tests. */
export interface FileHandleStore {
  canRemember(): boolean;
  get(recordingId: string): Promise<FileSystemFileHandle | null>;
  remember(recordingId: string, handle: FileSystemFileHandle): Promise<void>;
  forget(recordingId: string): Promise<void>;
  reopen(recordingId: string): Promise<ReopenResult>;
  pick(): Promise<PickResult>;
}

export const fileHandleStore: FileHandleStore = {
  canRemember: canRememberFiles,
  get: getFileHandle,
  remember: rememberFileHandle,
  forget: forgetFileHandle,
  reopen: reopenFile,
  pick: pickFileWithHandle,
};
