"use client";

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { APIError, campaignMediaApi, campaignsApi, campaignVideosApi } from "@/lib/api";
import { MEDIA_UPLOAD_EXTENSIONS, MEDIA_UPLOAD_MAX_BYTES, campaignMediaKey } from "@/hooks/useCampaignMedia";
import { campaignVideosKey } from "@/hooks/useCampaignVideos";
import { postFormatsKey, readPostFormats } from "@/hooks/useCampaignPostFormats";
import { readVideoFacts, uploadVideoResumable, VideoUploadError } from "@/lib/videoUpload";
import {
  isExpired,
  isRemovedVideo,
  lengthWarning,
  REPLACE_DELETED_NOTICE,
  REPLACE_DONE_NOTICE,
  REPLACE_KEPT_NOTICE,
  uploadProblem as videoUploadProblem,
  uploadTypeFor,
} from "@/lib/videoAssets";
import { COVER_REMOVED, CoverError, coverSource, imageToCover, lostCover, publicAlt, replacedCoverName } from "@/lib/videoCover";
import {
  legsToSwap,
  openUses,
  swappedSelection,
  type LocalUpload,
  type TrayItem,
  type TrayKind,
} from "@/lib/mediaTray";
import type { CampaignPostFormatState, CampaignStatus, VideoAsset, VideoTargetFormat, VideoUploadLimits } from "@/lib/types";

export const IMAGE_ACCEPT = ["image/png", "image/jpeg", "image/webp", ...MEDIA_UPLOAD_EXTENSIONS];
export const MAX_VIDEOS_MESSAGE = "This Campaign holds the most videos it can. Replace one, or remove one to add another.";
const IMAGE_KEPT_NOTICE = "The earlier image is part of a published post, so it was kept. Other posts now use this one.";

/** What a Replace left undone, shown in the tray until the next Replace. */
export const REPLACE_FEATURED_NOT_CHANGED =
  "The new image is in your posts, but the featured image did not change. Try again.";
export const REPLACE_SOME_POSTS_KEPT =
  "The new image is in some posts, but not all of them, so the earlier image was kept. Replace it again to finish.";
export const REPLACE_NO_POSTS =
  "The new image is in Media, but no post switched to it, so the earlier image was kept. Replace it again to finish.";
export const REPLACE_OLD_KEPT =
  "The new image is in your posts, but the earlier image is still in Media. Remove it to finish.";
export const REPLACE_ALT_NOT_COPIED =
  "The new image is in your posts, but its alt text was not copied. Add it with Edit alt text.";

/** Client-side image pre-check; the server stays the authority. */
export function imageUploadProblem(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!MEDIA_UPLOAD_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    return "Only .png, .jpg, .jpeg, and .webp files are supported.";
  }
  if (file.size > MEDIA_UPLOAD_MAX_BYTES) return "Image must be under 5 MB.";
  return null;
}

/** Image or video, from the file type or, failing that, its extension. */
export function kindOfFile(file: File, limits: VideoUploadLimits | undefined): TrayKind {
  if (file.type.startsWith("video/")) return "video";
  if (file.type.startsWith("image/")) return "image";
  const name = file.name.toLowerCase();
  const videoExts = limits?.extensions ?? [".mp4", ".mov"];
  return videoExts.some((ext) => name.endsWith(ext)) ? "video" : "image";
}

export interface TrayUploadOptions {
  campaignId: string;
  hasArticle: boolean;
  featuredUrl: string | null;
  /** The featured image is still being generated: an upload never takes its place. */
  featuredPending: boolean;
  videoLimits: VideoUploadLimits | undefined;
  videoFormats: VideoTargetFormat[];
  /** The Campaign's videos as the server lists them, to count against `max_items`. */
  videos: VideoAsset[];
  onFeaturedChange: (url: string, alt: string | null) => void;
  /** One polite announcement per upload start, completion and failure (one per batch). */
  announce: (message: string) => void;
  /** Told the server id of each new item once its upload finished (a video once confirmed). */
  onUploaded?: (id: string, kind: TrayKind) => void;
  /** An upload changed something the posts use (s24); the answers have no Campaign status, so it gets null. */
  onCampaignChanged?: (campaignStatus: CampaignStatus | null) => void;
}

/** A multi-file drop or pick: one start message and one summary. */
interface Batch {
  total: number;
  ok: number;
  failed: number;
  notes: string[];
}

let uploadSeq = 0;
const SETTLE_ATTEMPTS = 4;
const SETTLE_WAIT_MS = 1500;

const plural = (n: number) => `${n} file${n === 1 ? "" : "s"}`;

/** "3 files uploaded.", "2 files uploaded, 1 failed." or "2 files did not upload." */
export function batchSummary({ ok, failed }: Pick<Batch, "ok" | "failed">): string {
  if (ok === 0) return `${plural(failed)} did not upload.`;
  return failed ? `${plural(ok)} uploaded, ${failed} failed.` : `${plural(ok)} uploaded.`;
}

/** Uploads and replacements started from the Media tray (kit 6.2, Story 34-19). */
export function useMediaTrayUploads(options: TrayUploadOptions) {
  const queryClient = useQueryClient();
  const [uploads, setUploads] = useState<LocalUpload[]>([]);
  const [problems, setProblems] = useState<string[]>([]);
  const latest = useRef(options);
  const controllers = useRef(new Map<string, AbortController>());
  // Set at once when an upload makes an image featured, so a second upload
  // finishing in the same moment does not take the tab as well.
  const featuredClaimed = useRef(false);
  // Replaces run one at a time, each from the posts as they are then.
  const replaceChain = useRef<Promise<void>>(Promise.resolve());
  // New videos started here and not yet listed by the server (key to server id).
  const inFlightVideos = useRef(new Map<string, string | null>());
  const batches = useRef(new Map<string, Batch>());

  useEffect(() => {
    latest.current = options;
  });
  useEffect(() => {
    const map = controllers.current;
    return () => map.forEach((c) => c.abort());
  }, []);

  const busy = uploads.some((u) => u.state !== "failed" && !u.doneId);
  // Warn before leaving the page while something is uploading.
  useEffect(() => {
    if (!busy) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [busy]);

  const update = (key: string, patch: Partial<LocalUpload>) =>
    setUploads((list) => list.map((u) => (u.key === key ? { ...u, ...patch } : u)));
  const drop = (key: string) => setUploads((list) => list.filter((u) => u.key !== key));

  /** Live videos as the server counts them (deleted ones do not), plus the new ones on their way. */
  function videoCount(): number {
    const pendingIds = new Set(inFlightVideos.current.values());
    const server = latest.current.videos.filter(
      (v) => (v.status === "ready" || !isExpired(v)) && !isRemovedVideo(v) && !pendingIds.has(v.id),
    ).length;
    return server + inFlightVideos.current.size;
  }

  /** Takes a video slot for a new (not replacing) upload; false when full. */
  function claimVideoSlot(upload: LocalUpload, limits: VideoUploadLimits | undefined): boolean {
    if (upload.kind !== "video" || upload.replaces) return true;
    if (limits && videoCount() >= limits.max_items) return false;
    inFlightVideos.current.set(upload.key, null);
    return true;
  }

  /** One announcement per upload, or one summary when its batch is done. */
  function report(upload: LocalUpload, ok: boolean, message: string, notes: string[] = []) {
    const batch = batches.current.get(upload.key);
    if (!batch) {
      latest.current.announce(message);
      return;
    }
    batches.current.delete(upload.key);
    if (ok) batch.ok += 1;
    else batch.failed += 1;
    batch.notes.push(...notes);
    if (batch.ok + batch.failed === batch.total) {
      latest.current.announce([batchSummary(batch), ...batch.notes].join(" "));
    }
  }

  const fail = (upload: LocalUpload, message: string) => {
    inFlightVideos.current.delete(upload.key);
    update(upload.key, { state: "failed", error: message, progress: null, serverId: null });
    report(upload, false, `${upload.file.name} did not upload. ${message}`);
  };

  /** True once the cached server list holds a finished upload's item (a video as ready). */
  function listed(upload: LocalUpload, doneId: string): boolean {
    const { campaignId } = latest.current;
    if (upload.kind === "image") {
      const pool = queryClient.getQueryData<{ items: { id: string }[] }>(campaignMediaKey(campaignId));
      return !!pool?.items.some((i) => i.id === doneId);
    }
    const list = queryClient.getQueryData<{ items: VideoAsset[] }>(campaignVideosKey(campaignId));
    return !!list?.items.some((v) => v.id === doneId && v.status === "ready");
  }

  /**
   * Drops a finished entry only once a refetched list holds its item, so the
   * tile never blinks out or flashes a stale state (a video read as pending).
   * A few spaced refetches, then it gives way to whatever the server says.
   */
  async function settle(upload: LocalUpload, doneId: string, queryKey: readonly unknown[]) {
    for (let attempt = 0; attempt < SETTLE_ATTEMPTS; attempt += 1) {
      if (attempt > 0) await new Promise((r) => setTimeout(r, SETTLE_WAIT_MS));
      await queryClient.invalidateQueries({ queryKey }).catch(() => undefined);
      if (listed(upload, doneId)) break;
    }
    inFlightVideos.current.delete(upload.key);
    drop(upload.key);
  }

  /** The posts as the server has them now; null when they cannot be read. */
  const readPosts = (campaignId: string): Promise<CampaignPostFormatState[] | null> =>
    readPostFormats(queryClient, campaignId).then(
      ({ posts }) => posts,
      () => null,
    );

  /** A video's cover must be a JPEG (Story 36-8), whatever the file is. */
  const asCover = async (file: File) => new File([await imageToCover(file)], "cover.jpg", { type: "image/jpeg" });

  async function runImage(upload: LocalUpload) {
    const { campaignId } = latest.current;
    let file = upload.file;
    let coverFile: File | null = null;
    const replacesId = upload.replaces?.id ?? null;
    if (replacesId) {
      const uses = openUses((await readPosts(campaignId)) ?? [], replacesId);
      if (uses.asCover) {
        try {
          coverFile = await asCover(file);
        } catch (err) {
          return fail(upload, err instanceof CoverError ? err.message : "Image upload failed. Please try again.");
        }
        // Only a cover: the JPEG is the new image. A post image keeps its own quality.
        if (!uses.asMedia && !upload.replaces?.featured) file = coverFile;
      }
    }
    // After the conversion, so a large picture that becomes a small cover is fine.
    const problem = imageUploadProblem(file);
    if (problem) return fail(upload, problem);
    const isCover = file === coverFile;
    let item;
    try {
      item = await campaignMediaApi.upload(campaignId, file);
    } catch (err) {
      void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
      return fail(upload, err instanceof APIError ? err.message : "Image upload failed. Please try again.");
    }
    // The image is in the Campaign now: a later step that fails is reported,
    // never retried as a second upload. The entry stays until the pool lists it.
    update(upload.key, { doneId: item.id, doneUrl: item.url, progress: null });
    if (!upload.replaces) latest.current.onUploaded?.(item.id, "image");
    const notes: string[] = [];
    const left: string[] = [];
    let madeFeatured = false;
    let campaignChanged = false;
    try {
      const old = upload.replaces;
      if (old) {
        // Read the posts fresh: an earlier Replace may have changed them.
        let swapFailed = false;
        let swapped = 0;
        if (old.id) {
          const legs = await readPosts(campaignId);
          if (!legs) swapFailed = true;
          let coverId: string | null = isCover ? item.id : null;
          for (const leg of legsToSwap(legs ?? [], old.id)) {
            try {
              const coverToo = leg.cover_media_id === old.id;
              if (coverToo && !coverId) {
                // Also a post image, so the cover gets its own JPEG beside it.
                const jpeg = coverFile ?? (await asCover(upload.file));
                coverId = (await campaignMediaApi.upload(campaignId, jpeg, replacedCoverName(old.alt ?? "") || undefined)).id;
              }
              await campaignMediaApi.setSelection(campaignId, leg.platform, {
                items: swappedSelection(leg, old.id, item.id),
                ...(coverToo ? { cover_media_id: coverId } : {}),
              });
              swapped += 1;
              campaignChanged = true;
            } catch {
              swapFailed = true;
            }
          }
        }
        // The new image keeps the old one's alt text; a frame's name fits only that frame.
        const keptAlt = old.alt?.trim() ? old.alt : null;
        const oldAlt = keptAlt && isCover ? replacedCoverName(keptAlt) : publicAlt(keptAlt) || null;
        if (oldAlt) {
          try {
            await campaignMediaApi.patchAlt(campaignId, item.id, oldAlt);
          } catch {
            left.push(REPLACE_ALT_NOT_COPIED);
          }
        }
        let featuredFailed = false;
        if (old.featured) {
          try {
            await campaignsApi.patchImage(campaignId, { image_url: item.url, image_alt: oldAlt ?? "" });
            campaignChanged = true;
            latest.current.onFeaturedChange(item.url, oldAlt);
            notes.push(oldAlt ? "It is now the featured image." : "It is now the featured image. Add alt text for it.");
          } catch {
            featuredFailed = true;
            left.push(REPLACE_FEATURED_NOT_CHANGED);
          }
        }
        if (old.id) {
          if (swapFailed) {
            left.push(swapped > 0 ? REPLACE_SOME_POSTS_KEPT : REPLACE_NO_POSTS);
          } else if (!featuredFailed) {
            try {
              await campaignMediaApi.remove(campaignId, old.id);
            } catch (err) {
              if (err instanceof APIError && err.status === 409) notes.push(IMAGE_KEPT_NOTICE);
              else left.push(REPLACE_OLD_KEPT);
            }
          }
        }
        if (left.length) setProblems(left);
      } else {
        const { hasArticle, featuredUrl, featuredPending } = latest.current;
        if (hasArticle && !featuredUrl && !featuredPending && !featuredClaimed.current) {
          featuredClaimed.current = true;
          try {
            const alt = publicAlt(item.alt);
            await campaignsApi.patchImage(campaignId, { image_url: item.url, image_alt: alt });
            latest.current.onFeaturedChange(item.url, alt || null);
            madeFeatured = true;
            campaignChanged = true;
          } catch (err) {
            // Free the slot, so the next upload can try again.
            featuredClaimed.current = false;
            notes.push(err instanceof APIError ? err.message : "The featured image could not change. Try again.");
          }
        }
      }
      if (campaignChanged) latest.current.onCampaignChanged?.(null);
      const single = [`${upload.file.name} uploaded.`, madeFeatured ? "It is the featured image." : null, ...notes, ...left];
      const inBatch = [madeFeatured ? `${upload.file.name} is the featured image.` : null, ...notes, ...left];
      report(
        upload,
        true,
        single.filter(Boolean).join(" "),
        inBatch.filter((n): n is string => !!n),
      );
    } finally {
      void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
      await settle(upload, item.id, campaignMediaKey(campaignId));
    }
  }

  async function runVideo(upload: LocalUpload) {
    const { campaignId, videoFormats } = latest.current;
    let limits = latest.current.videoLimits;
    if (!limits) {
      // Dropped before the video rules loaded: read them now.
      try {
        const data = await queryClient.ensureQueryData({
          queryKey: campaignVideosKey(campaignId),
          queryFn: () => campaignVideosApi.list(campaignId),
        });
        limits = data.upload_limits;
      } catch {
        return fail(upload, "Video details could not load. Refresh the page to try again.");
      }
      // The slot was taken without the limit: check it now, without this upload.
      if (!upload.replaces && videoCount() - 1 >= limits.max_items) return fail(upload, MAX_VIDEOS_MESSAGE);
    }
    const problem = videoUploadProblem(upload.file, limits);
    if (problem) return fail(upload, problem);

    const controller = new AbortController();
    controllers.current.set(upload.key, controller);
    let serverId: string | null = null;
    let keepPending = false;
    let doneId: string | null = null;
    try {
      const facts = await readVideoFacts(upload.file);
      if (controller.signal.aborted) throw new VideoUploadError("Upload cancelled.", true);
      const replaceId = upload.replaces?.id ?? null;
      const { item, upload: ticket } = await campaignVideosApi.startUpload(campaignId, {
        filename: upload.file.name,
        content_type: upload.file.type || uploadTypeFor(upload.file.name, limits),
        byte_size: upload.file.size,
        ...(replaceId ? { replaces_id: replaceId } : {}),
      });
      serverId = item.id;
      if (inFlightVideos.current.has(upload.key)) inFlightVideos.current.set(upload.key, serverId);
      update(upload.key, { serverId, progress: 0 });
      if (controller.signal.aborted) throw new VideoUploadError("Upload cancelled.", true);
      await uploadVideoResumable(upload.file, ticket, {
        signal: controller.signal,
        onProgress: (p) => update(upload.key, { progress: p.total ? Math.floor((p.sent / p.total) * 100) : 0 }),
      });
      update(upload.key, { state: "processing", progress: null });
      // The confirm moves the posts to the new video, and a cover belongs to its own video.
      const withCover = replaceId
        ? ((await readPosts(campaignId)) ?? []).filter(
            (leg) => leg.status !== "published" && leg.media_refs?.[0] === replaceId && coverSource(leg) !== null,
          )
        : [];
      try {
        await campaignVideosApi.confirm(campaignId, item.id);
      } catch (err) {
        // A temporary storage problem: the server keeps the upload, and the
        // tray offers Retry on it.
        if (err instanceof APIError && err.status === 503) keepPending = true;
        throw err;
      }
      let replaceNote: string | null = null;
      if (replaceId) {
        // The confirm moved the posts to the new video.
        latest.current.onCampaignChanged?.(null);
        try {
          const list = await campaignVideosApi.list(campaignId);
          const earlier = list.items.find((i) => i.id === replaceId);
          replaceNote = !earlier
            ? REPLACE_DONE_NOTICE
            : isRemovedVideo(earlier)
              ? REPLACE_DELETED_NOTICE
              : REPLACE_KEPT_NOTICE;
        } catch {
          replaceNote = REPLACE_DONE_NOTICE;
        }
        if (withCover.length > 0) {
          const now = (await readPosts(campaignId)) ?? [];
          if (withCover.some((leg) => lostCover(leg, now.find((post) => post.platform === leg.platform)))) {
            setProblems([COVER_REMOVED]);
            replaceNote = `${replaceNote} ${COVER_REMOVED}`;
          }
        }
      }
      const warning = facts ? lengthWarning(facts.duration, videoFormats) : null;
      // Keep the processing tile until the refetched list shows the video ready.
      update(upload.key, { doneId: item.id });
      doneId = item.id;
      if (!replaceId) latest.current.onUploaded?.(item.id, "video");
      const notes = [replaceNote, warning].filter((n): n is string => !!n);
      report(upload, true, [`${upload.file.name} uploaded.`, ...notes].join(" "), notes);
    } catch (err) {
      if (err instanceof VideoUploadError && err.cancelled) {
        inFlightVideos.current.delete(upload.key);
        drop(upload.key);
        report(upload, false, `Upload of ${upload.file.name} cancelled.`);
      } else if (keepPending) {
        inFlightVideos.current.delete(upload.key);
        drop(upload.key);
        report(upload, false, `${upload.file.name} did not upload. ${err instanceof Error ? err.message : ""}`.trim());
      } else {
        fail(upload, err instanceof VideoUploadError || err instanceof APIError ? err.message : "The upload did not finish. Try again.");
      }
      if (serverId && !keepPending) {
        // Best effort: drop the unfinished upload (the cleanup job catches anything left).
        campaignVideosApi.remove(campaignId, serverId).catch(() => undefined);
      }
    } finally {
      controllers.current.delete(upload.key);
      void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
      void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
      if (doneId) await settle(upload, doneId, campaignVideosKey(campaignId));
      else void queryClient.invalidateQueries({ queryKey: campaignVideosKey(campaignId) });
    }
  }

  function run(upload: LocalUpload) {
    return upload.kind === "video" ? runVideo(upload) : runImage(upload);
  }

  function start(upload: LocalUpload, announceStart = true) {
    if (!claimVideoSlot(upload, latest.current.videoLimits)) {
      fail(upload, MAX_VIDEOS_MESSAGE);
      return;
    }
    if (announceStart) latest.current.announce(`Uploading ${upload.file.name}.`);
    if (upload.replaces) {
      // One Replace at a time: each builds its swap from the posts as the
      // one before left them.
      setProblems([]);
      replaceChain.current = replaceChain.current.then(() => run(upload)).catch(() => undefined);
    } else {
      void run(upload);
    }
  }

  function makeUpload(file: File, kind: TrayKind, replaces: TrayItem | null): LocalUpload {
    uploadSeq += 1;
    return {
      key: `upload-${uploadSeq}`,
      kind,
      file,
      state: "uploading",
      progress: kind === "video" ? 0 : null,
      error: null,
      replaces,
      serverId: null,
      doneId: null,
      doneUrl: null,
    };
  }

  return {
    uploads,
    /** What the last Replace left undone, for a visible alert. */
    problems,
    clearProblems: () => setProblems([]),
    /** Images and videos from "Add media" or a drop on the tray. */
    addFiles(files: File[]) {
      const made = files.map((file) => makeUpload(file, kindOfFile(file, latest.current.videoLimits), null));
      setUploads((list) => [...list, ...made]);
      if (made.length > 1) {
        const batch: Batch = { total: made.length, ok: 0, failed: 0, notes: [] };
        for (const upload of made) batches.current.set(upload.key, batch);
        latest.current.announce(`Uploading ${plural(made.length)}.`);
      }
      for (const upload of made) start(upload, made.length === 1);
    },
    /** An upload of the same kind that takes the item's place. */
    replace(item: TrayItem, file: File) {
      const upload = makeUpload(file, item.kind, item);
      setUploads((list) => [...list, upload]);
      start(upload);
    },
    retry(key: string) {
      const upload = uploads.find((u) => u.key === key);
      if (!upload) return;
      const fresh: LocalUpload = { ...upload, state: "uploading", progress: upload.kind === "video" ? 0 : null, error: null, serverId: null };
      update(key, fresh);
      start(fresh);
    },
    cancel(key: string) {
      controllers.current.get(key)?.abort();
    },
    dismiss(key: string) {
      inFlightVideos.current.delete(key);
      drop(key);
    },
  };
}
