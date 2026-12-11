/**
 * "Post my media" staged files kept in sessionStorage per Client (batch 10,
 * s29), so the flow survives a reload and the OAuth round trip of step 2.
 *
 * Only files the server already holds are kept: ready images and videos, and
 * videos whose upload finished but whose check (confirm) had not answered yet.
 * A file still uploading cannot be restored (the browser drops the File), so
 * it is not stored. Tokens expire after 24 hours; an expired entry is split
 * out on read so the owner can say EXPIRED_MESSAGE.
 */

import type { StagedMediaKind } from "@/lib/types";

export const EXPIRED_MESSAGE = "This file expired. Add it again.";

/** Caps per batch, as the server enforces them (`BATCH_IMAGE_CAP`, `BATCH_VIDEO_CAP`). */
export const MAX_STAGED_IMAGES = 20;
export const MAX_STAGED_VIDEOS = 5;

export interface StoredStagedItem {
  /** Stable local key (also the React key). */
  key: string;
  kind: StagedMediaKind;
  name: string;
  /** "ready": `token` is set. "processing": the upload finished, `uploadToken` waits for confirm. */
  status: "ready" | "processing";
  token: string | null;
  uploadToken: string | null;
  stagedId: string;
  /** Public preview URL (images only). */
  previewUrl: string | null;
  /** ISO time the token and the staged file expire. */
  expiresAt: string;
  durationSeconds: number | null;
  width: number | null;
  height: number | null;
}

interface StoredBatch {
  v: 1;
  items: StoredStagedItem[];
}

export const stagingStorageKey = (clientId: string) => `personnapress:media-staging:${clientId}`;

function storage(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

export function isStagedExpired(item: Pick<StoredStagedItem, "expiresAt">, now: number = Date.now()): boolean {
  const at = Date.parse(item.expiresAt);
  return Number.isNaN(at) || at <= now;
}

const str = (v: unknown): v is string => typeof v === "string" && v.length > 0;
const numOrNull = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

function parseItem(raw: unknown): StoredStagedItem | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (!str(r.key) || !str(r.name) || !str(r.stagedId) || !str(r.expiresAt)) return null;
  if (r.kind !== "image" && r.kind !== "video") return null;
  if (r.status !== "ready" && r.status !== "processing") return null;
  const token = str(r.token) ? r.token : null;
  const uploadToken = str(r.uploadToken) ? r.uploadToken : null;
  if (r.status === "ready" && !token) return null;
  if (r.status === "processing" && (!uploadToken || r.kind !== "video")) return null;
  return {
    key: r.key,
    kind: r.kind,
    name: r.name,
    status: r.status,
    token,
    uploadToken,
    stagedId: r.stagedId,
    previewUrl: str(r.previewUrl) ? r.previewUrl : null,
    expiresAt: r.expiresAt,
    durationSeconds: numOrNull(r.durationSeconds),
    width: numOrNull(r.width),
    height: numOrNull(r.height),
  };
}

export interface ReadStagedResult {
  items: StoredStagedItem[];
  /** Entries dropped because their token expired (names in upload order). */
  expired: StoredStagedItem[];
}

/** The Client's staged files in upload order; expired ones are split out. */
export function readStagedItems(clientId: string, now: number = Date.now()): ReadStagedResult {
  const store = storage();
  if (!store) return { items: [], expired: [] };
  let parsed: unknown;
  try {
    const raw = store.getItem(stagingStorageKey(clientId));
    if (!raw) return { items: [], expired: [] };
    parsed = JSON.parse(raw);
  } catch {
    return { items: [], expired: [] };
  }
  const list = parsed && typeof parsed === "object" && Array.isArray((parsed as StoredBatch).items)
    ? (parsed as StoredBatch).items
    : [];
  const valid = list.map(parseItem).filter((i): i is StoredStagedItem => !!i);
  const items = valid.filter((i) => !isStagedExpired(i, now));
  const expired = valid.filter((i) => isStagedExpired(i, now));
  // A pure read (React may call an initializer twice); the owner writes the kept list back.
  return { items, expired };
}

export function writeStagedItems(clientId: string, items: StoredStagedItem[]): void {
  const store = storage();
  if (!store) return;
  try {
    if (items.length === 0) store.removeItem(stagingStorageKey(clientId));
    else store.setItem(stagingStorageKey(clientId), JSON.stringify({ v: 1, items } satisfies StoredBatch));
  } catch {
    // Quota or privacy mode: the flow still works until a reload.
  }
}

export function clearStagedItems(clientId: string): void {
  writeStagedItems(clientId, []);
}
