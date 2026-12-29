"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { CircleAlert, ExternalLink, Loader2, UploadCloud } from "lucide-react";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { roadmapsApi, APIError } from "@/lib/api";
import { useClientStore } from "@/lib/stores/useClientStore";
import { platformName, postHref, SOCIAL_PLATFORMS } from "@/lib/publishReadiness";
import { campaignDisplayStatus, postDisplayStatus } from "@/lib/status";
import { cn } from "@/lib/utils";
import { getAngleLabel } from "@/lib/angles";
import { asUtcDate } from "@/lib/utcDate";
import { videoThumbState } from "@/lib/videoAssets";
import { postDescriptor } from "./planDates";
import {
  activeFormat,
  lanePlatform,
  notReadyReason,
  postHeader,
  takesVideo,
  videoAlt,
  type RoadmapPost,
} from "./postFormat";
import type { RoadmapCampaignSummary } from "@/lib/types";

const MAX_FILE_BYTES = 5 * 1024 * 1024;

export function getPlatformInfo(campaign: RoadmapCampaignSummary): {
  label: string;
  charLimit: number;
  postText: string | null;
  platformKey: string;
} {
  if (campaign.platform_hint === "blog_full") {
    return { label: "Blog", charLimit: 0, postText: campaign.blog_title, platformKey: "wordpress" };
  }
  if (campaign.platform_hint === "linkedin") {
    return { label: "LinkedIn", charLimit: 1300, postText: campaign.linkedin_post, platformKey: "linkedin" };
  }
  if (campaign.platform_hint === "facebook_page") {
    return { label: "Facebook", charLimit: 63206, postText: campaign.facebook_post, platformKey: "facebook_page" };
  }
  if (campaign.platform_hint === "instagram") {
    return { label: "Instagram", charLimit: 2200, postText: campaign.instagram_caption, platformKey: "instagram" };
  }
  return { label: "X", charLimit: 280, postText: campaign.x_post, platformKey: "x" };
}

function formatScheduledTime(scheduledFor: string | null): string {
  if (!scheduledFor) return "";
  const d = asUtcDate(scheduledFor);
  return d.toLocaleString("en-US", {
    weekday: "short",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
}

/** The alt text of a post image: the stored one, or a plain description. */
export function postImageAlt(campaign: RoadmapCampaignSummary): string {
  const stored = campaign.image_alt?.trim();
  return stored || `Image for the ${getPlatformInfo(campaign).label} post`;
}

/** Where this post was sent with no answer, so it may be live; null when nowhere. A Blog post can be on any blog. */
export function unknownPlatformOf(post: RoadmapPost): string | null {
  if (post.status === "rejected") return null;
  const unknown = post.unknown_result_platforms ?? [];
  const lane = lanePlatform(post);
  return unknown.find((p) => (lane === "blog" ? !SOCIAL_PLATFORMS.has(p) : p === lane)) ?? null;
}

/**
 * The post's badge key (kit 2.3, the Campaign mapping with `scheduled_for` as
 * the scheduled time). A post removed from the week plan reads "Not included":
 * it was left out, not refused.
 */
export function postCardStatus(post: RoadmapPost, now: Date = new Date()): string {
  if (post.status === "rejected") return "not_included";
  const campaign = campaignDisplayStatus({ status: post.status, scheduled_at: post.scheduled_for }, now);
  const unknownResult = !!unknownPlatformOf(post);
  // It is out on one destination and not on another: neither Published nor Failed.
  if (!unknownResult && campaign.key === "partly_published") return campaign.key;
  const video = takesVideo(activeFormat(post)) ? post.video : null;
  return postDisplayStatus({
    unknownResult,
    status: post.status === "published" || post.status === "failed" ? post.status : "pending",
    included: true,
    // Only a video still being checked reads "Processing video"; a dead one is a reason line.
    videoReady: video?.status === "pending" ? false : undefined,
    campaign,
  }).key;
}

interface PostCardProps {
  campaign: RoadmapCampaignSummary;
  scheduledFor: string | null;
  /**
   * Given only when the post can be removed (waiting, on a ready plan).
   * `fromKeyboard` is true when Remove was pressed with a key, not clicked.
   */
  onRemove?: (fromKeyboard: boolean) => void;
  /** Given only when a removed post can be restored (a ready plan). */
  onRestore?: () => void;
  /** A remove or restore of this post is in flight. */
  pending?: "removing" | "restoring" | null;
  onEdit: () => void;
  onUpdate: (updates: Partial<RoadmapCampaignSummary>) => void;
}

export function PostCard({
  campaign,
  scheduledFor,
  onRemove,
  onRestore,
  pending = null,
  onEdit,
  onUpdate,
}: PostCardProps) {
  const post: RoadmapPost = campaign;
  const isRemoved = campaign.status === "rejected";
  const isPublished = campaign.status === "published";
  const { activeClientId } = useClientStore();
  const [isUploading, setIsUploading] = useState(false);
  // The picked file, shown while it uploads; revoked once the upload settles.
  const [pendingPreview, setPendingPreview] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const { label: platformLabel, postText, platformKey } = getPlatformInfo(campaign);
  const format = activeFormat(post);
  const videoFormat = takesVideo(format);
  const header = postHeader(post, platformLabel);
  const timeLabel = formatScheduledTime(scheduledFor);
  const angleLabel = getAngleLabel(campaign.angle);
  const imageAlt = postImageAlt(campaign);
  // ", Tue 8 Dec 9:00 AM" or ": Three lessons from..." so names tell posts apart.
  const descriptor = postDescriptor(campaign, postText);
  const unknownPlatform = unknownPlatformOf(post);
  const status = postCardStatus(post);
  // A post that may be live asks one thing: is it there?
  const reason = unknownPlatform ? null : notReadyReason(post);

  // Instagram cannot publish a Post without an image. Flag Instagram cards
  // missing one so the user can add an image before the post is scheduled.
  const needsImageToPublish =
    campaign.platform_hint === "instagram" &&
    !videoFormat &&
    !campaign.image_url &&
    !unknownPlatform &&
    !isRemoved &&
    !isPublished;

  const canEditImage = !isRemoved && !isPublished && !videoFormat;

  async function handleImageSelect(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file || !activeClientId) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      setUploadError("Use a PNG, JPEG or WebP image.");
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setUploadError("Image must be under 5 MB.");
      return;
    }
    setIsUploading(true);
    setUploadError(null);
    const localUrl = URL.createObjectURL(file);
    setPendingPreview(localUrl);
    try {
      const { image_url } = await roadmapsApi.uploadCampaignImage(
        campaign.id,
        activeClientId,
        file
      );
      // The upload replaces the image: the old (generated) alt no longer fits.
      onUpdate({ image_url, image_alt: null });
    } catch (err: unknown) {
      setUploadError(err instanceof APIError ? err.message : "Image upload failed.");
    } finally {
      setIsUploading(false);
      setPendingPreview(null);
      URL.revokeObjectURL(localUrl);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  const video = videoFormat ? post.video : null;

  return (
    <Card
      as="div"
      padding="sm"
      data-card-id={campaign.id}
      tabIndex={-1}
      aria-label={`${platformLabel} post${descriptor}`}
      role="group"
      className={cn(
        "flex min-w-0 flex-col gap-2",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink",
        isRemoved && "opacity-50"
      )}
    >
        {/* Platform and format, angle and status: one row that wraps rather than cutting a label short */}
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1" data-testid="post-card-labels">
          <span className="flex items-center gap-1.5 whitespace-nowrap">
            <PlatformIcon platform={platformKey} className="size-3.5 text-graphite shrink-0" color="mono" aria-hidden="true" />
            <span className="font-body text-xs font-medium text-ink">{header}</span>
          </span>
          {angleLabel && platformLabel !== "Blog" && (
            <span className="font-body text-xs text-graphite border border-border px-1.5 py-0.5 whitespace-nowrap">
              {angleLabel}
            </span>
          )}
          <StatusBadge
            domain={status === "partly_published" ? "campaign" : "post"}
            status={status}
            className="ml-auto"
          />
        </div>

        {/* Scheduled time */}
        {timeLabel && <p className="font-body text-xs text-graphite">{timeLabel}</p>}

        {/* Instagram publish-safety cue */}
        {needsImageToPublish && (
          <div className="bg-highlighter border border-ink px-2 py-1">
            <p className="font-body text-xs text-ink">Needs an image to publish</p>
          </div>
        )}

        {/* A Reel or Video post without a fitting, ready video: the backend's reason */}
        {reason && (
          <p className="flex items-start gap-1.5 font-body text-xs text-ink" data-testid="post-card-not-ready" data-kind={reason.kind}>
            {reason.kind === "processing" ? (
              <Loader2 className="mt-0.5 size-3.5 shrink-0 motion-safe:animate-spin text-graphite" aria-hidden="true" />
            ) : (
              <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-danger" aria-hidden="true" />
            )}
            <span>{reason.text}</span>
          </p>
        )}

        {/* Post preview */}
        <p
          className={cn(
            "font-body text-[15px] text-ink line-clamp-2 break-words",
            isRemoved && "line-through"
          )}
        >
          {postText ?? "(No content)"}
        </p>

        {/* Media: the video of a Reel or Video post, otherwise the image */}
        {video ? (
          <MediaThumb
            kind="video"
            alt={videoAlt(post, platformLabel)}
            index={1}
            total={1}
            size="md"
            state={videoThumbState(video.status)}
            durationSeconds={video.duration_seconds ?? null}
          />
        ) : videoFormat ? null : canEditImage ? (
          campaign.image_url || isUploading ? (
            <div className="flex flex-wrap items-end gap-2">
              {/* While uploading, the picked file shows here; the button carries "Uploading". */}
              <MediaThumb
                kind="image"
                src={pendingPreview ?? campaign.image_url}
                alt={imageAlt}
                index={1}
                total={1}
                size="md"
              />
              <Button
                type="button"
                variant="secondary"
                size="sm"
                iconStart={UploadCloud}
                onClick={() => fileInputRef.current?.click()}
                loading={isUploading}
                loadingLabel="Uploading"
                aria-label={`Replace the image of the ${platformLabel} post`}
              >
                Replace image
              </Button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              aria-label={`Add your own image to the ${platformLabel} post`}
              className={cn(
                "group relative flex h-20 w-full items-center justify-center",
                "border border-dashed border-border bg-white",
                "transition-colors duration-150 hover:border-ink hover:bg-paper",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-1"
              )}
            >
              <span className="flex flex-col items-center gap-1">
                <UploadCloud className="size-4 text-graphite transition-colors group-hover:text-ink" aria-hidden="true" />
                <span className="font-body text-xs text-graphite transition-colors group-hover:text-ink">
                  Add your own image
                </span>
              </span>
            </button>
          )
        ) : campaign.image_url ? (
          <MediaThumb
            kind="image"
            src={campaign.image_url}
            alt={imageAlt}
            index={1}
            total={1}
            size="md"
          />
        ) : null}

        {/* Hidden file input */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="sr-only"
          tabIndex={-1}
          aria-hidden="true"
          onChange={handleImageSelect}
        />

        {/* Upload error */}
        {uploadError && (
          <p className="font-body text-xs text-danger" role="alert">
            {uploadError}
          </p>
        )}

        {/* Action row */}
        {isRemoved ? (
          onRestore && (
            <div className="flex gap-2 mt-1">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-action="restore"
                onClick={onRestore}
                loading={pending === "restoring"}
                loadingLabel="Restoring"
                aria-label={`Restore ${platformLabel} post${descriptor}`}
              >
                Restore
              </Button>
            </div>
          )
        ) : (
          <div className="flex flex-wrap gap-2 mt-1 items-center">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={onEdit}
              aria-label={isPublished ? `View ${platformLabel} post` : `Edit ${platformLabel} post`}
            >
              {isPublished ? "View" : "Edit"}
            </Button>
            {onRemove && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                data-action="remove"
                onClick={(e) => onRemove(e.detail === 0)}
                loading={pending === "removing"}
                loadingLabel="Removing"
                aria-label={`Remove ${platformLabel} post${descriptor}`}
              >
                Remove
              </Button>
            )}
            {unknownPlatform ? (
              <Link
                href={postHref(campaign.id, unknownPlatform)}
                className="inline-flex min-h-11 items-center font-body text-xs text-ink underline underline-offset-4 hover:no-underline"
              >
                Go to {platformName(unknownPlatform)} post<span className="sr-only">{descriptor}</span>
              </Link>
            ) : (
              <Link
                href={`/campaigns/${campaign.id}`}
                className="inline-flex items-center gap-1 font-body text-xs text-graphite hover:text-ink transition-colors underline underline-offset-2 min-h-[44px]"
                aria-label={`Open full campaign page for ${platformLabel} post`}
              >
                <ExternalLink className="w-3 h-3" aria-hidden="true" />
                Campaign
              </Link>
            )}
          </div>
        )}
    </Card>
  );
}
