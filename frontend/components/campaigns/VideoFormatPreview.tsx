"use client";

import { CheckCircle2, Clock, Info, Upload, XCircle } from "lucide-react";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { PublishReadiness } from "@/components/campaigns/PublishReadiness";
import { RemovedVideoPreview } from "@/components/campaigns/RemovedVideoPreview";
import { VideoDeletesNote } from "@/components/campaigns/VideoDeletesNote";
import { VideoPreviewPlayer, videoFrameFor } from "@/components/campaigns/VideoPreviewPlayer";
import { videoPublishStatusText } from "@/components/campaigns/VideoPublishStatus";
import { cn } from "@/lib/utils";
import { choicesLine, shortContent } from "@/lib/shortPost";
import { isRemovedVideo } from "@/lib/videoAssets";
import { TRIAL_AUDIENCE, TRIAL_PLANNED, TRIAL_POSTED, coverLeftOut, coverSource } from "@/lib/videoCover";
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
   * `none`: inside an editable card, which says all of that itself.
   */
  checks?: "full" | "summary" | "none";
  /** YouTube Short: the answer about children that counts for it, null when nobody knows. */
  madeForKids?: boolean | null;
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

const TRIAL_TAG = <span className="border border-ink px-1.5 text-xs leading-5 text-ink">Trial Reel</span>;

/** Above the player of a published trial (Story 36-8): the followers of the account do not see this Reel yet. */
function PostedTrial({ state }: { state: CampaignPostFormatState }) {
  if (!state.trial || state.status !== "published") return null;
  return (
    <div className="space-y-1 text-sm text-ink text-pretty" data-preview-trial={state.trial}>
      <p>{TRIAL_TAG}</p>
      <p>{TRIAL_POSTED[state.trial]}</p>
    </div>
  );
}

/** The Trial Reel choice before it is posted, and the cover, of a post that cannot change here (Story 36-8). */
function CoverAndTrial({ state, coverName }: { state: CampaignPostFormatState; coverName?: string | null }) {
  const source = coverSource(state, coverName);
  return (
    <>
      {state.trial && state.status !== "published" ? (
        <div className="space-y-1 text-sm text-graphite text-pretty" data-preview-trial={state.trial}>
          <p>{TRIAL_TAG}</p>
          <p>{TRIAL_AUDIENCE}</p>
          <p>{TRIAL_PLANNED[state.trial]}</p>
        </div>
      ) : null}
      {state.cover_left_out ? (
        <p className="flex items-start gap-1.5 text-sm text-ink" data-preview-cover="left-out">
          <Info className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          {coverLeftOut(state.platform)}
        </p>
      ) : source ? (
        <p className="text-sm text-graphite [overflow-wrap:anywhere]" data-preview-cover="chosen">
          Cover: {source}
        </p>
      ) : null}
    </>
  );
}

function ActivityIcon({ platform, phase }: { platform: string; phase: PublishActivity["phase"] }) {
  const className = "size-4 shrink-0 mt-0.5";
  // YouTube has the video then: it takes longer, nothing went wrong.
  if (phase === "timed_out" && platform === "youtube") return <Clock className={className} aria-hidden="true" />;
  if (phase === "published") return <CheckCircle2 className={className} aria-hidden="true" />;
  if (phase === "failed" || phase === "timed_out") return <XCircle className={className} aria-hidden="true" />;
  if (phase === "uploading") return <Upload className={className} aria-hidden="true" />;
  return <Clock className={className} aria-hidden="true" />;
}

/**
 * Format-aware Approval Gate preview for video formats (Story 29.11).
 *
 * Reels, video Stories and YouTube Shorts play in a 9:16 frame; X,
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
  madeForKids,
}: VideoFormatPreviewProps) {
  const videosQuery = useCampaignVideos(campaignId);
  // The cover is one of the Campaign's images. A cover that was left out is not the post's cover.
  const coverId = formatState.cover_left_out ? null : (formatState.cover_media_id ?? null);
  const imagesQuery = useCampaignMediaItems(campaignId, !!coverId);
  const cover = coverId ? imagesQuery.data?.items.find((item) => item.id === coverId) : undefined;
  const coverUrl = cover?.url ?? null;
  const format = formatState.post_format;
  const formatName = FORMAT_LABELS[format] ?? format;
  const formatTitle = `${platformLabel} ${formatName}`;
  const content = (formatState.content ?? {}) as Partial<ReelContent>;
  const text = typeof content.caption === "string" ? content.caption : "";
  const selectedId = formatState.media_refs?.[0] ?? null;
  const chosen = (videosQuery.data?.items ?? []).find((item) => item.id === selectedId) ?? null;
  const video = chosen && chosen.status === "ready" ? chosen : null;
  const frame = videoFrameFor(format);
  const vertical = frame === "vertical";
  const short = format === "short" ? shortContent(formatState) : null;
  // The durable publish line shows here for a single-video leg (Reel, Video);
  // `VideoPublishStatus` above the sections leaves those legs out, so the
  // sentence is never shown twice.
  const activity =
    isSingleVideoPostFormat(format) &&
    checks !== "none" &&
    // The alert of a failed Short has the reason already, and the foot of a published one says it is out.
    !(short && (formatState.status === "published" || formatState.publish_activity?.phase === "failed"))
      ? (formatState.publish_activity ?? null)
      : null;
  // While editable, the leg picker below already says when the list is
  // loading, failed, or the choice is gone, so the preview stays quiet then.
  const quiet = checks === "summary";

  let player;
  if (video) {
    player = (
      <div>
        <VideoPreviewPlayer
          key={video.id}
          video={video}
          frame={frame}
          poster={coverUrl}
          // "X Video: clip.mp4", "Instagram Reel video: clip.mp4" (never "Video video").
          label={`${format === "video" ? formatTitle : `${formatTitle} video`}: ${video.filename || "campaign video"}`}
        />
        <VideoDeletesNote video={video} state={formatState} />
      </div>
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
  } else if (chosen && isRemovedVideo(chosen)) {
    player = <RemovedVideoPreview campaignId={campaignId} video={chosen} state={formatState} coverUrl={coverUrl} />;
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

  const textBlock = short ? (
    <>
      <TextBlock label="Title" text={short.title} empty="No title." />
      {short.caption.trim() ? <TextBlock label="Description" text={short.caption} empty="" /> : null}
      <p className="text-sm text-graphite" data-preview-choices="">
        {choicesLine(short, madeForKids)}
      </p>
    </>
  ) : format === "story" ? null : (
    <TextBlock label="Post text" text={text} empty="No post text." />
  );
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
      {checks === "none" ? null : <p className={labelClass}>Preview: {formatTitle}</p>}
      <PostedTrial state={formatState} />
      {vertical ? (
        <>
          {player}
          {textBlock}
          {platform === "instagram" && format === "reel" && "share_to_feed" in content && !formatState.trial ? (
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
                `${platformLabel} Stories show no post text. Only the video is published.`}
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
      <CoverAndTrial state={formatState} coverName={cover?.alt} />
      {activity ? (
        <p
          className="flex items-start gap-1.5 text-sm text-ink break-words"
          // The page announces the phases of a Short itself.
          {...(short ? {} : { role: "status", "aria-live": "polite", "aria-atomic": true })}
          data-preview-activity={activity.phase}
        >
          <ActivityIcon platform={platform} phase={activity.phase} />
          {videoPublishStatusText(platform, activity)}
        </p>
      ) : null}
      {/* The foot of a Short's card already says if it is ready, on its way or published. */}
      {checks === "none" || short ? null : (
        <PublishReadiness
          formatState={formatState}
          platformLabel={platformLabel}
          formatTitle={formatTitle}
          variant={checks}
        />
      )}
    </section>
  );
}
