"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CheckCircle2, Film, Info, RefreshCw, Trash2, Upload, X, XCircle } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { APIError, campaignVideosApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import {
  invalidateCampaignVideoState,
  useCampaignVideos,
  useDeleteCampaignVideo,
} from "@/hooks/useCampaignVideos";
import { readVideoFacts, uploadVideoResumable, VideoUploadError, UPLOAD_MAX_ATTEMPTS } from "@/lib/videoUpload";
import type { VideoAsset, VideoTargetFormat, VideoUploadLimits } from "@/lib/types";

const PLATFORM_NAMES: Record<string, string> = {
  instagram: "Instagram",
  facebook_page: "Facebook",
  x: "X",
  linkedin: "LinkedIn",
  threads: "Threads",
};

/** Decimal units, the way platforms state their limits. */
export function formatBytes(bytes: number): string {
  if (bytes >= 1_000_000_000) return `${trim(bytes / 1_000_000_000)} GB`;
  if (bytes >= 1_000_000) return `${trim(bytes / 1_000_000)} MB`;
  if (bytes >= 1_000) return `${trim(bytes / 1_000)} KB`;
  return `${bytes} bytes`;
}

function trim(value: number): string {
  return value >= 100 ? String(Math.round(value)) : String(Math.round(value * 10) / 10);
}

export function formatLength(seconds: number): string {
  const total = Math.round(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  const parts: string[] = [];
  if (m) parts.push(`${m} minute${m === 1 ? "" : "s"}`);
  if (s || !m) parts.push(`${s} second${s === 1 ? "" : "s"}`);
  return parts.join(" ");
}

/** Instant browser check against the server's upload rules; the server stays the authority. */
export function uploadProblem(file: File, limits: VideoUploadLimits): string | null {
  const name = file.name.toLowerCase();
  const ext = limits.extensions.find((e) => name.endsWith(e));
  if (!ext || (file.type && !limits.mime_types.includes(file.type))) {
    return `Upload an ${limits.container_summary} file. Other video types are not accepted yet.`;
  }
  if (file.size <= 0) return "This file is empty. Choose a video file.";
  if (file.size > limits.max_bytes) {
    return `This video is ${formatBytes(file.size)}. Videos can be at most ${formatBytes(limits.max_bytes)}.`;
  }
  return null;
}

/** A pending upload past its expiry (the server no longer counts it). */
export function isExpired(item: VideoAsset, now: number = Date.now()): boolean {
  if (item.status !== "pending") return false;
  if (!item.expires_at) return true;
  const expires = Date.parse(item.expires_at);
  return Number.isNaN(expires) || expires <= now;
}

/**
 * Instant length feedback from the browser: a note when no connected format
 * with known rules accepts this length. The server check after upload stays
 * the authority, so this never blocks the upload.
 */
export function lengthWarning(duration: number, formats: VideoTargetFormat[]): string | null {
  const ruled = formats.filter((f) => !f.blocker);
  if (!ruled.length || !(duration > 0)) return null;
  const fitsOne = ruled.some((f) => {
    const { min_duration_seconds: min, max_duration_seconds: max } = f.limits;
    return (min === null || duration >= min) && (max === null || duration <= max);
  });
  if (fitsOne) return null;
  return `It is ${formatLength(duration)} long, which none of your connected video formats accepts. Check the reasons below.`;
}

type Phase =
  | { kind: "idle" }
  | { kind: "reading"; name: string }
  | { kind: "uploading"; name: string; sent: number; total: number; retry: number }
  | { kind: "checking"; name: string };

interface CampaignVideoPanelProps {
  campaignId: string;
  readOnly?: boolean;
}

/** Epic 29 retro FN-8: what Replace did to the posts that used the earlier video. */
export const REPLACE_DONE_NOTICE = "Posts that used the earlier video now use this one.";
export const REPLACE_KEPT_NOTICE =
  "The earlier video is part of a published post or one being published, so it was kept. Other posts now use this one.";

const buttonClass =
  "inline-flex items-center justify-center gap-1.5 min-h-[44px] min-w-[44px] px-3 border border-ink bg-white text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-white disabled:hover:text-ink";

/**
 * The Campaign video (Story 29.2): rules up front, a direct resumable upload
 * to storage with a bounded status line, cancel and replace, and for each
 * connected video format whether the video fits and why not. A ready video is
 * chosen in a Reel, Story or video post (Stories 29.4 to 29.10).
 */
export function CampaignVideoPanel({ campaignId, readOnly = false }: CampaignVideoPanelProps) {
  const queryClient = useQueryClient();
  const { data, isLoading, isError } = useCampaignVideos(campaignId);
  const deleteVideo = useDeleteCampaignVideo(campaignId);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingIdRef = useRef<string | null>(null);
  // The video a chosen file replaces. A ref, so a dismissed file picker never
  // leaves a stale value behind: every "Choose a video" click resets it.
  const replaceRef = useRef<string | null>(null);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [removeTarget, setRemoveTarget] = useState<VideoAsset | null>(null);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [activeUploadId, setActiveUploadId] = useState<string | null>(null);
  const inputId = useId();
  const statusId = useId();

  useEffect(() => () => abortRef.current?.abort(), []);

  const limits = data?.upload_limits;
  const items = data?.items ?? [];
  const formats = data?.formats ?? [];
  const busy = phase.kind !== "idle";
  // Count what the server counts: ready videos and unexpired pending uploads.
  const liveCount = items.filter((i) => i.status === "ready" || !isExpired(i)).length;
  const atMax = !!limits && liveCount >= limits.max_items;

  // Warn before leaving the page while a video is uploading.
  useEffect(() => {
    if (!busy) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [busy]);

  // Epic 29 retro FN-7: a video change also changes the posts that use it.
  const refresh = () => invalidateCampaignVideoState(queryClient, campaignId);

  const chooseFile = (forReplace: string | null) => {
    replaceRef.current = forReplace;
    setError(null);
    setNotice(null);
    inputRef.current?.click();
  };

  async function handleFile(file: File) {
    if (!limits) return;
    const replaceId = replaceRef.current;
    replaceRef.current = null;
    const problem = uploadProblem(file, limits);
    if (problem) {
      setError(problem);
      return;
    }
    setError(null);
    setNotice(null);
    const controller = new AbortController();
    abortRef.current = controller;
    setPhase({ kind: "reading", name: file.name });
    let keepPending = false;
    try {
      const facts = await readVideoFacts(file);
      if (controller.signal.aborted) throw new VideoUploadError("Upload cancelled.", true);
      const warning = facts ? lengthWarning(facts.duration, formats) : null;
      const { item, upload } = await campaignVideosApi.startUpload(campaignId, {
        filename: file.name,
        content_type: file.type || uploadTypeFor(file.name, limits),
        byte_size: file.size,
        ...(replaceId ? { replaces_id: replaceId } : {}),
      });
      pendingIdRef.current = item.id;
      setActiveUploadId(item.id);
      if (controller.signal.aborted) throw new VideoUploadError("Upload cancelled.", true);
      setPhase({ kind: "uploading", name: file.name, sent: 0, total: file.size, retry: 0 });
      await uploadVideoResumable(file, upload, {
        signal: controller.signal,
        onProgress: (p) => setPhase({ kind: "uploading", name: file.name, ...p }),
      });
      setPhase({ kind: "checking", name: file.name });
      try {
        await campaignVideosApi.confirm(campaignId, item.id);
      } catch (err) {
        // A temporary storage problem: the server kept the upload, so keep it
        // here too and offer "Check again" on its row.
        if (err instanceof APIError && err.status === 503) keepPending = true;
        throw err;
      }
      pendingIdRef.current = null;
      // Epic 29 retro FN-8: on confirm the server moves the posts that used the
      // earlier video to the new one and removes the earlier video, unless a
      // published post (or one being published) still uses it.
      let replaceNote: string | null = null;
      if (replaceId) {
        try {
          const latest = await campaignVideosApi.list(campaignId);
          replaceNote = latest.items.some((i) => i.id === replaceId) ? REPLACE_KEPT_NOTICE : REPLACE_DONE_NOTICE;
        } catch {
          replaceNote = REPLACE_DONE_NOTICE;
        }
      }
      setNotice(
        [
          facts ? `${file.name} is ready (${formatLength(facts.duration)}).` : `${file.name} is ready.`,
          replaceNote,
          warning,
        ]
          .filter(Boolean)
          .join(" "),
      );
    } catch (err) {
      const pendingId = pendingIdRef.current;
      pendingIdRef.current = null;
      if (err instanceof VideoUploadError && err.cancelled) {
        setNotice("Upload cancelled.");
      } else if (err instanceof VideoUploadError || err instanceof APIError) {
        setError(err.message);
      } else {
        setError("The upload did not finish. Try again.");
      }
      if (pendingId && !keepPending) {
        // Best effort: a confirm refusal already removed it; otherwise drop the
        // unfinished upload now (the cleanup scheduler catches anything left).
        campaignVideosApi.remove(campaignId, pendingId).catch(() => undefined);
      }
    } finally {
      abortRef.current = null;
      setActiveUploadId(null);
      setPhase({ kind: "idle" });
      refresh();
    }
  }

  async function checkAgain(item: VideoAsset) {
    setCheckingId(item.id);
    setError(null);
    setNotice(null);
    try {
      await campaignVideosApi.confirm(campaignId, item.id);
      setNotice(`${item.filename ?? "The video"} is ready.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "We could not check the uploaded video. Try again in a moment.");
    } finally {
      setCheckingId(null);
      refresh();
    }
  }

  // The live region changes only on phase changes and every 10 percent, so a
  // screen reader is not flooded; the progress bar carries the fine detail.
  const statusLine = (() => {
    switch (phase.kind) {
      case "reading":
        return `Reading ${phase.name}`;
      case "uploading": {
        const percent = phase.total ? Math.floor((phase.sent / phase.total) * 10) * 10 : 0;
        const base = `Uploading ${phase.name}: ${percent} percent`;
        return phase.retry
          ? `${base}. Connection dropped, resuming (attempt ${phase.retry} of ${UPLOAD_MAX_ATTEMPTS - 1})`
          : base;
      }
      case "checking":
        return `Checking ${phase.name} against each platform's rules`;
      default:
        return notice ?? "";
    }
  })();

  return (
    <section className="space-y-4 border border-ink bg-white p-4 shadow-[4px_4px_0px_#111111]" aria-labelledby={`${inputId}-title`}>
      <div className="flex items-center gap-2">
        <Film className="size-4 text-ink" aria-hidden="true" />
        <h3 id={`${inputId}-title`} className="text-xs font-mono uppercase tracking-widest text-graphite">
          Campaign video
        </h3>
      </div>

      {isLoading && <p className="text-sm text-graphite">Loading video details.</p>}
      {isError && <p className="text-sm text-danger" role="alert">Video details could not be loaded. Refresh the page to try again.</p>}

      {limits && (
        <div className="space-y-3 text-sm text-ink">
          <p className="text-pretty">
            Upload a finished video with its sound already in it. Choose this video in a Reel, Story or video post
            below.
          </p>
          <p data-testid="video-upload-rules" className="font-mono text-xs">
            {limits.container_summary} file, up to {formatBytes(limits.max_bytes)}, at most {limits.max_items} videos
          </p>
          <p className="flex items-start gap-1.5 text-graphite">
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            Use only music and sound you have the rights to. Platforms can mute or remove a video with sound you do not own.
          </p>
          {formats.length > 0 ? (
            <details className="border-t border-ink pt-2">
              <summary className="cursor-pointer min-h-[44px] flex items-center text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink">
                Rules for each connected video format
              </summary>
              <ul className="mt-2 space-y-3">
                {formats.map((f) => (
                  <li key={`${f.platform}-${f.post_format}`} data-testid={`video-format-rules-${f.platform}-${f.post_format}`}>
                    <p className="font-medium">{f.limits.label}</p>
                    <ul className="list-disc pl-5 text-graphite">
                      {f.limits.summary.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ul>
                    {f.blocker && <p className="text-graphite mt-1">{f.blocker}</p>}
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            <p className="text-graphite">Connect Instagram, Facebook, X, LinkedIn, or Threads to see their video rules.</p>
          )}
        </div>
      )}

      {!readOnly && limits && (
        <div className="space-y-2">
          <input
            ref={inputRef}
            id={inputId}
            type="file"
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            accept={[...limits.mime_types, ...limits.extensions].join(",")}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) void handleFile(file);
            }}
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={buttonClass}
              onClick={() => chooseFile(null)}
              disabled={busy || atMax}
              aria-describedby={statusId}
            >
              <Upload className="size-4" aria-hidden="true" />
              Choose a video
            </button>
            {(phase.kind === "uploading" || phase.kind === "reading") && (
              <button type="button" className={buttonClass} onClick={() => abortRef.current?.abort()}>
                <X className="size-4" aria-hidden="true" />
                Cancel upload
              </button>
            )}
          </div>
          {atMax && (
            <p className="text-sm text-graphite">This campaign holds the most videos it can. Replace one, or remove one to add another.</p>
          )}
          {phase.kind === "uploading" && (
            <div className="space-y-1">
              <progress
                className="w-full h-2 accent-ink"
                max={phase.total || 1}
                value={phase.sent}
                aria-label="Upload progress"
              />
              <p className="font-mono text-xs text-graphite">
                {formatBytes(phase.sent)} of {formatBytes(phase.total)}
              </p>
            </div>
          )}
        </div>
      )}

      <p id={statusId} className="font-mono text-xs text-ink min-h-[1rem]" role="status" aria-live="polite" aria-atomic="true">
        {statusLine}
      </p>
      {error && (
        <p className="flex items-start gap-1.5 text-sm text-danger" role="alert">
          <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          {error}
        </p>
      )}

      {items.length > 0 && (
        <ul className="space-y-3" aria-label="Campaign videos">
          {items
            .filter((item) => item.id !== activeUploadId)
            .map((item) => (
              <VideoRow
                key={item.id}
                item={item}
                readOnly={readOnly}
                disabled={busy || checkingId !== null}
                checking={checkingId === item.id}
                onReplace={() => chooseFile(item.id)}
                onRemove={() => setRemoveTarget(item)}
                onCheckAgain={() => void checkAgain(item)}
              />
            ))}
        </ul>
      )}

      <ConfirmModal
        isOpen={removeTarget !== null}
        onClose={() => {
          setRemoveTarget(null);
          deleteVideo.reset();
        }}
        onConfirm={() => {
          if (!removeTarget) return;
          deleteVideo.mutate(removeTarget.id, {
            onSuccess: () => {
              setRemoveTarget(null);
              setNotice("Video removed.");
            },
          });
        }}
        title="Remove this video?"
        description="The video and its stored file are deleted. Posts that have not been published stop using it."
        confirmLabel="Remove video"
        confirmVariant="danger"
        isLoading={deleteVideo.isPending}
        error={deleteVideo.error instanceof Error ? deleteVideo.error.message : null}
      />
    </section>
  );
}

function uploadTypeFor(name: string, limits: VideoUploadLimits): string {
  // Some browsers leave File.type empty for .mov; map the extension to the
  // server's accepted type list order (mp4 then quicktime).
  const lower = name.toLowerCase();
  const byExt = lower.endsWith(".mov") ? "video/quicktime" : "video/mp4";
  return limits.mime_types.includes(byExt) ? byExt : limits.mime_types[0];
}

interface VideoRowProps {
  item: VideoAsset;
  readOnly: boolean;
  disabled: boolean;
  checking: boolean;
  onReplace: () => void;
  onRemove: () => void;
  onCheckAgain: () => void;
}

function VideoRow({ item, readOnly, disabled, checking, onReplace, onRemove, onCheckAgain }: VideoRowProps) {
  const expired = isExpired(item);
  const meta = item.metadata;
  const name = item.filename ?? "Video";
  const facts: string[] = [];
  if (meta) {
    if (meta.duration_seconds) facts.push(formatLength(meta.duration_seconds));
    if (meta.width && meta.height) facts.push(`${meta.width} by ${meta.height} pixels`);
    if (meta.frame_rate) facts.push(`${Math.round(meta.frame_rate * 100) / 100} frames per second`);
    if (meta.byte_size) facts.push(formatBytes(meta.byte_size));
    facts.push(meta.has_audio ? "with sound" : "no sound");
  }
  return (
    <li className="border border-ink p-3 space-y-3" data-testid={`video-asset-${item.id}`}>
      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium text-ink break-words">{name}</p>
          {item.status === "ready" ? (
            <p className="font-mono text-xs text-graphite">{facts.join(", ")}</p>
          ) : (
            <p className="text-sm text-graphite">
              {expired
                ? "This upload did not finish. Remove it and upload the video again."
                : "This video is uploaded but not checked yet. Check it again, or remove it."}
            </p>
          )}
        </div>
        {!readOnly && (
          <div className="flex flex-wrap gap-2 shrink-0">
            {item.status === "pending" && !expired && (
              <button type="button" className={buttonClass} onClick={onCheckAgain} disabled={disabled}>
                <RefreshCw className="size-4" aria-hidden="true" />
                {checking ? "Checking" : "Check again"}<span className="sr-only"> {name}</span>
              </button>
            )}
            {item.status === "ready" && (
              <button type="button" className={buttonClass} onClick={onReplace} disabled={disabled}>
                <RefreshCw className="size-4" aria-hidden="true" />
                Replace<span className="sr-only"> {name}</span>
              </button>
            )}
            <button type="button" className={buttonClass} onClick={onRemove} disabled={disabled}>
              <Trash2 className="size-4" aria-hidden="true" />
              Remove<span className="sr-only"> {name}</span>
            </button>
          </div>
        )}
      </div>
      {item.status === "ready" && item.fits.length > 0 && (
        <ul className="space-y-2" aria-label={`Where ${name} fits`}>
          {item.fits.map((fit) => {
            const blocked = !!fit.blocker;
            const reasons = fit.messages.filter((m) => m !== fit.blocker);
            return (
              <li key={`${fit.platform}-${fit.post_format}`} className="text-sm" data-testid={`video-fit-${fit.platform}-${fit.post_format}`}>
                <p className={cn("flex items-start gap-1.5 font-medium", fit.fits ? "text-ink" : "text-danger")}>
                  {fit.fits ? (
                    <CheckCircle2 className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
                  ) : (
                    <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
                  )}
                  {fit.label}: {fit.fits ? "fits" : reasons.length ? "does not fit" : "not available yet"}
                  <span className="sr-only"> on {PLATFORM_NAMES[fit.platform] ?? fit.platform}</span>
                </p>
                {reasons.length > 0 && (
                  <ul className="list-disc pl-10 text-graphite">
                    {reasons.map((m) => (
                      <li key={m}>{m}</li>
                    ))}
                  </ul>
                )}
                {blocked && <p className="pl-6 text-graphite">{fit.blocker}</p>}
              </li>
            );
          })}
        </ul>
      )}
    </li>
  );
}
