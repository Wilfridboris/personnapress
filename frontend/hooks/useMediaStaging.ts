"use client";

import { useEffect, useRef, useState } from "react";
import { APIError } from "@/lib/api";
import { CANCELLED_CODE, mediaStagingApi } from "@/lib/mediaStagingApi";
import {
  EXPIRED_MESSAGE,
  MAX_STAGED_IMAGES,
  MAX_STAGED_VIDEOS,
  isStagedExpired,
  readStagedItems,
  writeStagedItems,
  type StoredStagedItem,
} from "@/lib/mediaStagingSession";
import { uploadVideoResumable, VideoUploadError } from "@/lib/videoUpload";
import { MEDIA_UPLOAD_EXTENSIONS, MEDIA_UPLOAD_MAX_BYTES } from "@/hooks/useCampaignMedia";
import type { StagedMediaKind } from "@/lib/types";

export const IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
export const VIDEO_TYPES = ["video/mp4", "video/quicktime"];
export const VIDEO_EXTENSIONS = [".mp4", ".mov"];
/** `accept` for the file input: JPEG, PNG, WebP, MP4 and MOV. */
export const MEDIA_ACCEPT = [...IMAGE_TYPES, ...MEDIA_UPLOAD_EXTENSIONS, ...VIDEO_TYPES, ...VIDEO_EXTENSIONS].join(",");

export const TOO_MANY_IMAGES = `You can post at most ${MAX_STAGED_IMAGES} images at once. Remove one to add another.`;
export const TOO_MANY_VIDEOS = `You can post at most ${MAX_STAGED_VIDEOS} videos at once. Remove one to add another.`;
export const UNSUPPORTED_FILE = "Add a JPEG, PNG or WebP image, or an MP4 or MOV video.";
export const IMAGE_TOO_LARGE = "Images can be at most 5 MB.";
export const EMPTY_FILE = "This file is empty. Choose another file.";
const GENERIC_FAILURE = "The upload did not finish. Try again.";

export type StagedItemState = "uploading" | "processing" | "ready" | "failed";

/**
 * One file in the "Post my media" batch, in upload order. Step 2 (s30) reads
 * `token` of the ready items (`readyTokens`), `name`, `kind`, `previewUrl` and
 * the video facts.
 */
export interface StagedMediaItem {
  key: string;
  kind: StagedMediaKind;
  name: string;
  state: StagedItemState;
  /** Upload percent while uploading (null when unknown). */
  progress: number | null;
  /** Plain reason when failed. */
  error: string | null;
  /** Retry makes sense (network, server); false for a refused or unsupported file. */
  retryable: boolean;
  /** Ready token: send to plan and create. */
  token: string | null;
  /** A video's pending upload token (after sign, until confirm). */
  uploadToken: string | null;
  stagedId: string | null;
  previewUrl: string | null;
  expiresAt: string | null;
  durationSeconds: number | null;
  width: number | null;
  height: number | null;
  /** The picked file, while it may still need an upload or a Retry (not kept across reloads). */
  file: File | null;
}

export interface UseMediaStagingOptions {
  /** One polite announcement per upload start, finish and failure. */
  announce?: (message: string) => void;
}

let seq = 0;
const nextKey = () => {
  seq += 1;
  return `staged-${Date.now().toString(36)}-${seq}`;
};

const lower = (name: string) => name.toLowerCase();

/** Image or video from the file type or, failing that, the extension; null when neither. */
export function stagedKindOf(file: File): StagedMediaKind | null {
  const name = lower(file.name);
  if (IMAGE_TYPES.includes(file.type) || MEDIA_UPLOAD_EXTENSIONS.some((e) => name.endsWith(e))) return "image";
  if (VIDEO_TYPES.includes(file.type) || VIDEO_EXTENSIONS.some((e) => name.endsWith(e))) return "video";
  return null;
}

/** Browser check before any upload; the server stays the authority (video size included). */
export function stagedFileProblem(file: File, kind: StagedMediaKind | null): string | null {
  if (!kind) return UNSUPPORTED_FILE;
  const name = lower(file.name);
  if (kind === "image") {
    if (!MEDIA_UPLOAD_EXTENSIONS.some((e) => name.endsWith(e))) return UNSUPPORTED_FILE;
    if (file.type && !IMAGE_TYPES.includes(file.type)) return UNSUPPORTED_FILE;
    if (file.size <= 0) return EMPTY_FILE;
    if (file.size > MEDIA_UPLOAD_MAX_BYTES) return IMAGE_TOO_LARGE;
    return null;
  }
  if (!VIDEO_EXTENSIONS.some((e) => name.endsWith(e))) return UNSUPPORTED_FILE;
  if (file.type && !VIDEO_TYPES.includes(file.type)) return UNSUPPORTED_FILE;
  if (file.size <= 0) return EMPTY_FILE;
  return null;
}

/** Some browsers leave File.type empty for .mov. */
function videoContentType(file: File): string {
  if (file.type) return file.type;
  return lower(file.name).endsWith(".mov") ? "video/quicktime" : "video/mp4";
}

function fromStored(s: StoredStagedItem): StagedMediaItem {
  return {
    key: s.key,
    kind: s.kind,
    name: s.name,
    state: s.status,
    progress: null,
    error: null,
    retryable: false,
    token: s.token,
    uploadToken: s.uploadToken,
    stagedId: s.stagedId,
    previewUrl: s.previewUrl,
    expiresAt: s.expiresAt,
    durationSeconds: s.durationSeconds,
    width: s.width,
    height: s.height,
    file: null,
  };
}

/** The entries worth keeping across a reload. */
export function toStored(items: StagedMediaItem[]): StoredStagedItem[] {
  const out: StoredStagedItem[] = [];
  for (const i of items) {
    if (!i.stagedId || !i.expiresAt) continue;
    if (i.state === "ready" && i.token) {
      out.push({
        key: i.key,
        kind: i.kind,
        name: i.name,
        status: "ready",
        token: i.token,
        uploadToken: null,
        stagedId: i.stagedId,
        previewUrl: i.previewUrl,
        expiresAt: i.expiresAt,
        durationSeconds: i.durationSeconds,
        width: i.width,
        height: i.height,
      });
    } else if (i.state === "processing" && i.kind === "video" && i.uploadToken) {
      out.push({
        key: i.key,
        kind: "video",
        name: i.name,
        status: "processing",
        token: null,
        uploadToken: i.uploadToken,
        stagedId: i.stagedId,
        previewUrl: null,
        expiresAt: i.expiresAt,
        durationSeconds: null,
        width: null,
        height: null,
      });
    }
  }
  return out;
}

function messageOf(err: unknown, fallback = GENERIC_FAILURE): string {
  return err instanceof APIError || err instanceof VideoUploadError ? err.message || fallback : fallback;
}

/**
 * The "Post my media" batch for one Client (kit 5.3 step 1): uploads with
 * per-file progress, Retry and Remove, kept in sessionStorage so a reload or
 * the OAuth trip of step 2 finds the same files. Mount it once per Client
 * (key the owner by Client id).
 */
export function useMediaStaging(clientId: string, options: UseMediaStagingOptions = {}) {
  const [initial] = useState(() => readStagedItems(clientId));
  const [items, setItems] = useState<StagedMediaItem[]>(() => initial.items.map(fromStored));
  /** Files dropped because they expired, shown until dismissed or the next add. */
  const [expired, setExpired] = useState<string[]>(() => initial.expired.map((i) => i.name));
  const itemsRef = useRef(items);
  const announceRef = useRef(options.announce);
  const controllers = useRef(new Map<string, AbortController>());
  const removed = useRef(new Set<string>());

  useEffect(() => {
    announceRef.current = options.announce;
  });

  const announce = (message: string) => announceRef.current?.(message);

  // Persist what the server holds, in upload order.
  useEffect(() => {
    itemsRef.current = items;
    writeStagedItems(clientId, toStored(items));
  }, [clientId, items]);

  useEffect(() => {
    const map = controllers.current;
    return () => map.forEach((c) => c.abort());
  }, []);

  const update = (key: string, patch: Partial<StagedMediaItem>) => {
    if (removed.current.has(key)) return;
    setItems((list) => list.map((i) => (i.key === key ? { ...i, ...patch } : i)));
  };

  const fail = (key: string, error: string, retryable: boolean) =>
    update(key, { state: "failed", error, retryable, progress: null });

  const isLive = (key: string) => !removed.current.has(key);

  async function confirm(key: string, name: string, stagedId: string, uploadToken: string) {
    update(key, { state: "processing", progress: null, error: null });
    try {
      const video = await mediaStagingApi.confirmVideo(clientId, stagedId, uploadToken);
      if (!isLive(key)) {
        mediaStagingApi.remove(clientId, video.token).catch(() => undefined);
        return;
      }
      update(key, {
        state: "ready",
        token: video.token,
        uploadToken: null,
        stagedId: video.staged_id ?? stagedId,
        expiresAt: video.expires_at,
        durationSeconds: video.duration_seconds,
        width: video.width,
        height: video.height,
        file: null,
      });
      announce(`${name} is ready.`);
    } catch (err) {
      if (!isLive(key)) return;
      if (err instanceof APIError && err.status === 410) {
        dropExpiredKeys([key]);
        return;
      }
      // 503: storage was busy, the upload is kept; Retry asks again.
      // 422: the file was refused and deleted; only the reason remains.
      const retryable = !(err instanceof APIError) || err.status === 503 || err.status === 0 || err.status >= 500;
      fail(key, messageOf(err, "This video could not be checked. Try again."), retryable);
      announce(`${name} did not upload. ${messageOf(err, "This video could not be checked. Try again.")}`);
    }
  }

  async function runVideo(key: string, file: File) {
    const controller = new AbortController();
    controllers.current.set(key, controller);
    let uploadToken: string | null = null;
    try {
      const res = await mediaStagingApi.startVideoUpload(clientId, {
        name: file.name,
        type: videoContentType(file),
        size: file.size,
      });
      uploadToken = res.upload_token;
      if (!isLive(key) || controller.signal.aborted) throw new VideoUploadError("Upload cancelled.", true);
      update(key, { stagedId: res.staged_id, uploadToken: res.upload_token, expiresAt: res.expires_at, progress: 0 });
      await uploadVideoResumable(file, res.upload, {
        signal: controller.signal,
        onProgress: (p) => update(key, { progress: p.total ? Math.floor((p.sent / p.total) * 100) : 0 }),
      });
      controllers.current.delete(key);
      await confirm(key, file.name, res.staged_id, res.upload_token);
    } catch (err) {
      controllers.current.delete(key);
      const cancelled = err instanceof VideoUploadError && err.cancelled;
      // Best effort: drop the unfinished upload (the hourly sweep catches the rest).
      if (uploadToken) mediaStagingApi.remove(clientId, uploadToken).catch(() => undefined);
      if (cancelled || !isLive(key)) return;
      // A sign refusal (type, size) is final; network and storage trouble is not.
      const retryable = !(err instanceof APIError) || err.status === 0 || err.status >= 500 || err.status === 429;
      update(key, { uploadToken: null, stagedId: null });
      fail(key, messageOf(err), retryable);
      announce(`${file.name} did not upload. ${messageOf(err)}`);
    }
  }

  async function runImage(key: string, file: File) {
    const controller = new AbortController();
    controllers.current.set(key, controller);
    try {
      const image = await mediaStagingApi.uploadImage(clientId, file, {
        signal: controller.signal,
        onProgress: (sent, total) => update(key, { progress: total ? Math.floor((sent / total) * 100) : 0 }),
      });
      if (!isLive(key)) {
        mediaStagingApi.remove(clientId, image.token).catch(() => undefined);
        return;
      }
      update(key, {
        state: "ready",
        progress: null,
        token: image.token,
        stagedId: image.staged_id,
        previewUrl: image.url,
        expiresAt: image.expires_at,
        file: null,
      });
      announce(`${file.name} uploaded.`);
    } catch (err) {
      if (err instanceof APIError && err.code === CANCELLED_CODE) return;
      if (!isLive(key)) return;
      const retryable = !(err instanceof APIError) || err.status === 0 || err.status >= 500 || err.status === 429;
      fail(key, messageOf(err, "This image could not be uploaded. Try again."), retryable);
      announce(`${file.name} did not upload. ${messageOf(err, "This image could not be uploaded. Try again.")}`);
    } finally {
      controllers.current.delete(key);
    }
  }

  /** Counts that hold a slot: anything not failed. */
  function slotsUsed(list: StagedMediaItem[], kind: StagedMediaKind): number {
    return list.filter((i) => i.kind === kind && i.state !== "failed").length;
  }

  function dropExpiredKeys(keys: string[]) {
    const gone = itemsRef.current.filter((i) => keys.includes(i.key));
    if (!gone.length) return;
    gone.forEach((i) => {
      removed.current.add(i.key);
      // The sweep removes it anyway; the delete route accepts expired tokens.
      const token = i.token ?? i.uploadToken;
      if (token) mediaStagingApi.remove(clientId, token).catch(() => undefined);
    });
    setItems((list) => list.filter((i) => !keys.includes(i.key)));
    setExpired((names) => [...names, ...gone.map((i) => i.name)]);
    announce(gone.length === 1 ? `${gone[0].name}: ${EXPIRED_MESSAGE}` : `${gone.length} files expired. Add them again.`);
  }

  // Restored videos whose check had not answered: ask again once.
  const resumed = useRef(false);
  useEffect(() => {
    if (resumed.current) return;
    resumed.current = true;
    for (const i of initial.expired) {
      const token = i.token ?? i.uploadToken;
      if (token) mediaStagingApi.remove(clientId, token).catch(() => undefined);
    }
    for (const i of itemsRef.current) {
      if (i.state === "processing" && i.stagedId && i.uploadToken) {
        void confirm(i.key, i.name, i.stagedId, i.uploadToken);
      }
    }
    // Run once on mount, from the restored list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Drop files whose token ran out while the page stayed open.
  useEffect(() => {
    const check = () => {
      const now = Date.now();
      const stale = itemsRef.current
        .filter((i) => i.state !== "uploading" && i.expiresAt && isStagedExpired({ expiresAt: i.expiresAt }, now))
        .map((i) => i.key);
      if (stale.length) dropExpiredKeys(stale);
    };
    const timer = setInterval(check, 60_000);
    document.addEventListener("visibilitychange", check);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
    // dropExpiredKeys reads refs only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function start(key: string, kind: StagedMediaKind, file: File) {
    announce(`Uploading ${file.name}.`);
    if (kind === "video") void runVideo(key, file);
    else void runImage(key, file);
  }

  const busy = items.some((i) => i.state === "uploading" || i.state === "processing");

  // Warn before leaving the page while something is uploading or being checked.
  useEffect(() => {
    if (!busy) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [busy]);

  const readyItems = items.filter((i) => i.state === "ready" && !!i.token);

  return {
    clientId,
    items,
    /** Ready tokens in upload order: what plan and create take. */
    readyTokens: readyItems.map((i) => i.token as string),
    readyItems,
    /** Files with a ready token: how many files step 2 posts. */
    readyCount: readyItems.length,
    /** Videos uploaded and still being checked (they hold a place, not yet a token). */
    processingCount: items.filter((i) => i.state === "processing").length,
    uploadingCount: items.filter((i) => i.state === "uploading").length,
    /** At least one file is uploaded (ready, or a video being checked): Continue may go on. */
    canContinue: items.some((i) => i.state === "ready" || i.state === "processing"),
    busy,
    /** Names of files dropped because they expired. */
    expired,
    dismissExpired: () => setExpired([]),
    addFiles(files: File[]) {
      if (!files.length) return;
      setExpired([]);
      const list = itemsRef.current;
      let images = slotsUsed(list, "image");
      let videos = slotsUsed(list, "video");
      const made: StagedMediaItem[] = [];
      const toStart: Array<[string, StagedMediaKind, File]> = [];
      for (const file of files) {
        const kind = stagedKindOf(file);
        let problem = stagedFileProblem(file, kind);
        if (!problem && kind === "image" && images >= MAX_STAGED_IMAGES) problem = TOO_MANY_IMAGES;
        if (!problem && kind === "video" && videos >= MAX_STAGED_VIDEOS) problem = TOO_MANY_VIDEOS;
        const key = nextKey();
        made.push({
          key,
          kind: kind ?? "image",
          name: file.name,
          state: problem ? "failed" : "uploading",
          progress: problem ? null : 0,
          error: problem,
          retryable: false,
          token: null,
          uploadToken: null,
          stagedId: null,
          previewUrl: null,
          expiresAt: null,
          durationSeconds: null,
          width: null,
          height: null,
          file,
        });
        if (problem) {
          announce(`${file.name} was not added. ${problem}`);
          continue;
        }
        if (kind === "image") images += 1;
        else videos += 1;
        toStart.push([key, kind as StagedMediaKind, file]);
      }
      const next = [...list, ...made];
      itemsRef.current = next;
      setItems(next);
      for (const [key, kind, file] of toStart) start(key, kind, file);
    },
    retry(key: string) {
      const item = itemsRef.current.find((i) => i.key === key);
      if (!item || item.state !== "failed" || !item.retryable) return;
      // A video whose upload finished only needs the check again.
      if (item.kind === "video" && item.stagedId && item.uploadToken) {
        void confirm(key, item.name, item.stagedId, item.uploadToken);
        return;
      }
      if (!item.file) return;
      if (slotsUsed(itemsRef.current, item.kind) >= (item.kind === "image" ? MAX_STAGED_IMAGES : MAX_STAGED_VIDEOS)) {
        fail(key, item.kind === "image" ? TOO_MANY_IMAGES : TOO_MANY_VIDEOS, true);
        return;
      }
      update(key, { state: "uploading", progress: 0, error: null, retryable: false });
      start(key, item.kind, item.file);
    },
    /** Takes the file out of the batch; cancels its upload and deletes the staged copy (best effort). */
    remove(key: string) {
      const item = itemsRef.current.find((i) => i.key === key);
      if (!item) return;
      removed.current.add(key);
      controllers.current.get(key)?.abort();
      const token = item.token ?? item.uploadToken;
      if (token && item.state !== "uploading") mediaStagingApi.remove(clientId, token).catch(() => undefined);
      setItems((list) => list.filter((i) => i.key !== key));
      announce(`${item.name} removed.`);
    },
    /**
     * Drops files the server called expired (410 STAGED_FILE_EXPIRED,
     * `detail.error.tokens`): exactly the given tokens (ready or upload tokens),
     * or with no argument every file whose expiry time has passed. Tokens that
     * match nothing change nothing.
     */
    markExpired(tokens?: string[]) {
      const now = Date.now();
      const keys = itemsRef.current
        .filter((i) =>
          tokens
            ? (!!i.token && tokens.includes(i.token)) || (!!i.uploadToken && tokens.includes(i.uploadToken))
            : !!i.expiresAt && isStagedExpired({ expiresAt: i.expiresAt }, now),
        )
        .map((i) => i.key);
      dropExpiredKeys(keys);
    },
    /** Forget the batch (after "Write posts" moved the files into the Campaign). */
    clear() {
      itemsRef.current.forEach((i) => removed.current.add(i.key));
      controllers.current.forEach((c) => c.abort());
      itemsRef.current = [];
      setItems([]);
      setExpired([]);
      writeStagedItems(clientId, []);
    },
  };
}

export type MediaStaging = ReturnType<typeof useMediaStaging>;
