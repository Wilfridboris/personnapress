"use client";

import { CheckCircle2, Clock, Info, Upload, XCircle } from "lucide-react";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { FORMAT_LABELS } from "@/components/campaigns/FormatSelector";
import { PublishReadiness } from "@/components/campaigns/PublishReadiness";
import { VideoPreviewPlayer, type VideoFrame } from "@/components/campaigns/VideoPreviewPlayer";
import { videoPublishStatusText } from "@/components/campaigns/VideoPublishStatus";
import { cn } from "@/lib/utils";
import { isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, PublishActivity, ReelContent } from "@/lib/types";

interface VideoFormatPreviewProps {
  campaignId: string;
  platform: string;
  /** Display name of the platform, e.g. "Instagram". */
  platformLabel: string;
  formatState: CampaignPostFormatState;
  /**
   * `full` (read-only or locked): the preview stands alone and lists every
   * check and the format notes. `summary`: the editable leg control sits
   * below and already lists the checks and notes, so only the verdict shows.
   */
  checks?: "full" | "summary";
}

const labelClass = "text-[11px] font-mono uppercase tracking-widest text-graphite";

function TextBlock({ label, text, empty }: { label: string; text: string; empty: string }) {
  return (
    <div className="min-w-0">
      <p className={cn(labelClass, "mb-1")}>{label}</p>
      <p className="text-sm font-mono text-ink whitespace-pre-wrap text-pretty break-words">
        {text.trim() ? text : <span className="text-graphite">{empty}</span>}
      </p>
    </div>
  );
}

function ActivityIcon({ phase }: { phase: PublishActivity["phase"] }) {
  const className = "size-4 shrink-0 mt-0.5";
  if (phase === "published") return <CheckCircle2 className={className} aria-hidden="true" />;
  if (phase === "failed" || phase === "timed_out") return <XCircle className={className} aria-hidden="true" />;
  if (phase === "uploading") return <Upload className={className} aria-hidden="true" />;
  return <Clock className={className} aria-hidden="true" />;
}

/** What the post's text is called on each platform and format. */
function textLabel(platform: string, format: string): string {
  if (format === "reel") return platform === "facebook_page" ? "Description" : "Caption";
  return "Post text";
}

/**
 * Format-aware Approval Gate preview for video formats (Story 29.11).
 *
 * Instagram and Facebook Reels and video Stories play in a 9:16 frame; X,
 * LinkedIn and Threads videos in a frame shaped like the video itself. The
 * text that will be published sits where the platform shows it (beneath a
 * Reel, above a feed video), with the Feed choice for an Instagram Reel, the
 * title for a LinkedIn video, and the no-caption note for a Story. The
 * readiness verdict, the video fit messages and the durable publish state
 * (`publish_activity`) show next to it. It edits nothing and polls nothing
 * itself; data comes from the post-formats query (passed in) and the
 * Campaign videos query (TanStack Query).
 */
export function VideoFormatPreview({
  campaignId,
  platform,
  platformLabel,
  formatState,
  checks = "full",
}: VideoFormatPreviewProps) {
  const videosQuery = useCampaignVideos(campaignId);
  const format = formatState.post_format;
  const formatName = FORMAT_LABELS[format] ?? format;
  const formatTitle = `${platformLabel} ${formatName}`;
  const content = (formatState.content ?? {}) as Partial<ReelContent>;
  const text = typeof content.caption === "string" ? content.caption : "";
  const selectedId = formatState.media_refs?.[0] ?? null;
  const chosen = (videosQuery.data?.items ?? []).find((item) => item.id === selectedId) ?? null;
  const video = chosen && chosen.status === "ready" ? chosen : null;
  const vertical = format === "reel" || format === "story";
  const frame: VideoFrame = vertical ? "vertical" : "natural";
  // The durable publish line shows here for a single-video leg (Reel, Video);
  // `VideoPublishStatus` above the sections leaves those legs out, so the
  // sentence is never shown twice.
  const activity = isSingleVideoPostFormat(format) ? (formatState.publish_activity ?? null) : null;
  // While editable, the leg picker below already says when the list is
  // loading, failed, or the choice is gone, so the preview stays quiet then.
  const quiet = checks === "summary";

  let player;
  if (video) {
    player = (
      <VideoPreviewPlayer
        key={video.id}
        video={video}
        frame={frame}
        // "X Video: clip.mp4", "Instagram Reel video: clip.mp4" (never "Video video").
        label={`${format === "video" ? formatTitle : `${formatTitle} video`}: ${video.filename || "campaign video"}`}
      />
    );
  } else if (quiet) {
    player = null;
  } else if (!selectedId) {
    player = <p className="text-sm text-graphite">No video is chosen for this {formatTitle} yet.</p>;
  } else if (!videosQuery.data && videosQuery.isLoading) {
    player = (
      <p role="status" className="text-sm text-graphite">
        Loading the video preview.
      </p>
    );
  } else if (!videosQuery.data && videosQuery.isError) {
    // A failed refetch keeps the list it had, so only a list never loaded is an error.
    player = (
      <p className="flex items-start gap-1.5 text-sm text-ink">
        <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
        The campaign videos could not load, so the preview cannot show. Reload the page to try again.
      </p>
    );
  } else if (chosen) {
    player = (
      <p className="flex items-start gap-1.5 text-sm text-ink">
        <Clock className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
        The video chosen for this {formatTitle} is still being checked. The preview shows once it is ready.
      </p>
    );
  } else {
    player = (
      <p className="flex items-start gap-1.5 text-sm text-ink">
        <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
        The video chosen for this {formatTitle} is no longer available.
      </p>
    );
  }

  const label = textLabel(platform, format);
  const textBlock =
    format === "story" ? null : <TextBlock label={label} text={text} empty={`No ${label.toLowerCase()}.`} />;
  const titleBlock =
    platform === "linkedin" && format === "video" ? (
      <TextBlock
        label="Video title"
        text={formatState.video_title ?? ""}
        empty="LinkedIn shows the campaign title, or the video file name, as the video title."
      />
    ) : null;

  return (
    <section
      className="min-w-0 space-y-4"
      aria-label={`${formatTitle} preview`}
      data-format-preview={`${platform}-${format}`}
    >
      <p className={labelClass}>Preview: {formatTitle}</p>
      {vertical ? (
        <>
          {player}
          {textBlock}
          {platform === "instagram" && format === "reel" && "share_to_feed" in content ? (
            <p className="text-sm text-graphite" data-preview-feed="">
              {content.share_to_feed !== false
                ? "Shown in the Reels tab and the Instagram Feed."
                : "Shown in the Reels tab only, not the Instagram Feed."}
            </p>
          ) : null}
          {format === "story" && checks === "full" ? (
            <p className="flex items-start gap-1.5 text-sm text-graphite text-pretty">
              <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
              {formatState.media_limits?.text_note ||
                `${platformLabel} Stories show no caption. Only the video is published.`}
            </p>
          ) : null}
        </>
      ) : (
        <>
          {textBlock}
          {player}
          {titleBlock}
        </>
      )}
      {activity ? (
        <p
          className="flex items-start gap-1.5 text-sm text-ink break-words"
          role="status"
          aria-live="polite"
          aria-atomic="true"
          data-preview-activity={activity.phase}
        >
          <ActivityIcon phase={activity.phase} />
          {videoPublishStatusText(platform, activity)}
        </p>
      ) : null}
      <PublishReadiness
        formatState={formatState}
        platformLabel={platformLabel}
        formatTitle={formatTitle}
        variant={checks}
      />
    </section>
  );
}
