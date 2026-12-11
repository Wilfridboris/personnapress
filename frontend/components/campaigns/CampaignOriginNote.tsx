"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Film, ImagePlay, RotateCcw } from "lucide-react";
import { APIError, campaignsApi } from "@/lib/api";
import { clipsRecordingHref } from "@/lib/routes";
import { isJobTerminal, useJobStatus } from "@/hooks/useJobStatus";
import type { Campaign } from "@/lib/types";

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-white px-4 text-sm font-medium text-ink transition-colors hover:bg-ink/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";

const TEXT_FIELDS = ["x_post", "linkedin_post", "instagram_caption", "facebook_post", "threads_post"] as const;
const EDITABLE = new Set(["pending_approval", "approved", "failed"]);

export interface CampaignOriginNoteProps {
  campaign: Pick<Campaign, "id" | "client_id" | "origin" | "status" | (typeof TEXT_FIELDS)[number]>;
  /** Injected in tests. */
  retry?: (campaignId: string) => Promise<{ job_id: string }>;
  /** Injected in tests; defaults to `clipsRecordingHref`. */
  recordingHref?: (clientId: string, recordingId: string) => string | null;
}

/** "1 file", "3 files" for a media Campaign, or null when the count is unknown. */
export function mediaCountLabel(count: number | null | undefined): string | null {
  if (typeof count !== "number" || !Number.isFinite(count) || count < 1) return null;
  return `${count} ${count === 1 ? "file" : "files"}`;
}

/**
 * "Made from a clip" (Story 31.10) or "From media" ("Post my media", batch 10).
 * Plain data only: this Campaign UI never imports clipping modules. Shows the
 * post text writing state from the copy job and a retry when writing failed
 * (or never ran) and the text is still empty.
 */
export function CampaignOriginNote({
  campaign,
  retry = campaignsApi.retryClipCopy,
  recordingHref = clipsRecordingHref,
}: CampaignOriginNoteProps) {
  const router = useRouter();
  const origin = campaign.origin;
  const propJobId = origin?.copy_job_id ?? null;
  const [jobId, setJobId] = useState<string | null>(propJobId);
  const [seenPropJob, setSeenPropJob] = useState(propJobId);
  if (seenPropJob !== propJobId) {
    // A refresh brought a newer job (a retry from another tab).
    setSeenPropJob(propJobId);
    setJobId(propJobId);
  }
  const [retryError, setRetryError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const { job, error } = useJobStatus(origin ? jobId : null);
  const sawRunning = useRef<string | null>(null);
  const refreshed = useRef<string | null>(null);
  const statusRef = useRef<HTMLParagraphElement>(null);

  const terminal = isJobTerminal(job);
  const succeeded = terminal && job?.status !== "failed";
  // Refresh to show the drafted text, once, and only when this page watched the job run.
  useEffect(() => {
    if (!job) return;
    if (!terminal) {
      sawRunning.current = job.id;
      return;
    }
    if (succeeded && sawRunning.current === job.id && refreshed.current !== job.id) {
      refreshed.current = job.id;
      router.refresh();
    }
  }, [job, terminal, succeeded, router]);

  if (!origin || (origin.type !== "clip" && origin.type !== "media")) return null;
  const fromMedia = origin.type === "media";

  const hasText = TEXT_FIELDS.some((f) => !!campaign[f]);
  const editable = EDITABLE.has(campaign.status);
  // Running from the retry until the first poll answers, too.
  const running = !!jobId && !error && (!job || job.id !== jobId || !terminal);
  const canRetry = editable && !hasText && !running && (!jobId || !!error || job?.status === "failed");
  const href = !fromMedia && origin.recording_id ? recordingHref(campaign.client_id, origin.recording_id) : null;

  const onRetry = async () => {
    setRetrying(true);
    setRetryError(null);
    try {
      const res = await retry(campaign.id);
      setJobId(res.job_id);
      statusRef.current?.focus();
    } catch (err) {
      setRetryError(err instanceof APIError ? err.message : "The post text could not be started. Try again in a moment.");
    } finally {
      setRetrying(false);
    }
  };

  return (
    <aside aria-label="Campaign origin" className="mb-8 space-y-2 border-[1.5px] border-ink bg-white p-4">
      <p className="flex flex-wrap items-center gap-2 text-sm text-ink">
        {fromMedia ? (
          <ImagePlay className="size-4 shrink-0" aria-hidden="true" />
        ) : (
          <Film className="size-4 shrink-0" aria-hidden="true" />
        )}
        <span className="font-medium">{fromMedia ? "From media" : "Made from a clip"}</span>
        {fromMedia
          ? mediaCountLabel(origin.item_count) && <span className="text-graphite">{mediaCountLabel(origin.item_count)}</span>
          : origin.title && <span className="text-ink/80">{origin.title}</span>}
        {href && (
          <Link
            href={href}
            className="inline-flex min-h-11 items-center underline underline-offset-4 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            Open the recording
          </Link>
        )}
      </p>
      <p
        ref={statusRef}
        tabIndex={-1}
        aria-live="polite"
        role="status"
        className="min-h-6 font-mono text-sm text-ink focus-visible:outline-none"
      >
        {running && !hasText ? "Writing the post text in the Client voice." : ""}
      </p>
      {canRetry && (
        <div className="space-y-2">
          <p className="text-sm text-ink">The post text could not be written. Try again.</p>
          <button type="button" className={BUTTON} disabled={retrying} onClick={() => void onRetry()}>
            <RotateCcw className="size-4" aria-hidden="true" />
            Write the post text
          </button>
        </div>
      )}
      {retryError && (
        <p role="alert" className="text-sm text-ink">
          {retryError}
        </p>
      )}
    </aside>
  );
}
