"use client";

import { CheckCircle2, Clock, Upload, XCircle } from "lucide-react";
import { isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, PublishActivity } from "@/lib/types";

const PLATFORM_LABELS: Record<string, string> = {
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook_page: "Facebook",
  threads: "Threads",
  tiktok: "TikTok",
  youtube: "YouTube",
};

function platformLabel(platform: string): string {
  return PLATFORM_LABELS[platform] ?? platform;
}

function clockTime(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** A whole percent in 10 point steps, clamped to 0 to 100 (null when unknown). */
function percentStep(percent: number | null | undefined): number | null {
  if (percent == null || !Number.isFinite(percent)) return null;
  return Math.min(100, Math.max(0, Math.floor(percent / 10) * 10));
}

/** One plain, bounded sentence per phase. Never a spinner; changes only when the phase or percent changes. */
export function videoPublishStatusText(platform: string, activity: PublishActivity): string {
  const label = platformLabel(platform);
  switch (activity.phase) {
    case "uploading": {
      // Coarse 10 percent steps, so the live region speaks only now and then.
      const step = percentStep(activity.percent);
      return step != null ? `${label}: sending the video, ${step} percent sent.` : `${label}: sending the video.`;
    }
    case "processing": {
      const next = clockTime(activity.next_check_at);
      // Story 29.8: a platform that reports a processing percent (X) shows it in 10 point steps.
      const step = percentStep(activity.percent);
      const done = step != null ? `, ${step} percent done` : "";
      return next
        ? `${label}: processing the video${done}. Next check at ${next}.`
        : `${label}: processing the video${done}.`;
    }
    case "published":
      return `${label}: video published.`;
    case "timed_out":
      // YouTube has the video then, so nothing here may ask for another try.
      if (platform === "youtube" && !activity.reason) {
        return `${label}: still processing the video, so it may take a while to appear.`;
      }
      return activity.reason
        ? `${label}: ${activity.reason} Your video is kept.`
        : `${label}: processing took too long, so the video was not posted. Your video is kept, so you can publish again.`;
    case "failed":
      return activity.reason
        ? `${label}: ${activity.reason}`
        : platform === "youtube"
          ? `${label}: the video was not published.`
          : `${label}: the video was not posted. Try publishing again.`;
    default:
      return `${label}: ${activity.phase}.`;
  }
}

/**
 * What a change of phase announces for YouTube: no percent and no next check,
 * and no reason either, because the card's alert has it. The page keeps one
 * live region for it, there before the first phase, so that one is read too.
 */
export function phaseAnnouncement(platform: string, activity: PublishActivity | null | undefined): string {
  return activity
    ? videoPublishStatusText(platform, { ...activity, percent: null, next_check_at: null, reason: null })
    : "";
}

/** The status sentence in its live region. A YouTube one is announced by the page (`phaseAnnouncement`). */
function VideoPublishLine({
  platform,
  activity,
  className,
}: {
  platform: string;
  activity: PublishActivity;
  className?: string;
}) {
  const text = videoPublishStatusText(platform, activity);
  if (platform === "youtube") return <p className={className}>{text}</p>;
  return (
    <p className={className} role="status" aria-live="polite" aria-atomic="true">
      {text}
    </p>
  );
}

function PhaseIcon({ platform, phase }: { platform: string; phase: string }) {
  const className = "size-4 shrink-0";
  // YouTube has the video then: it takes longer, nothing went wrong.
  if (phase === "timed_out" && platform === "youtube") return <Clock className={`${className} text-graphite`} aria-hidden="true" />;
  if (phase === "published") return <CheckCircle2 className={`${className} text-ink`} aria-hidden="true" />;
  if (phase === "failed" || phase === "timed_out") return <XCircle className={`${className} text-ink`} aria-hidden="true" />;
  if (phase === "uploading") return <Upload className={`${className} text-graphite`} aria-hidden="true" />;
  return <Clock className={`${className} text-graphite`} aria-hidden="true" />;
}

interface VideoPublishStatusProps {
  formatStates: CampaignPostFormatState[];
  /**
   * Leave out single-video legs (Reel, Video): their playable preview shows
   * the same line next to the video (Story 29.11), so it is never shown twice.
   */
  skipPreviewedLegs?: boolean;
}

/**
 * Durable video publish status (Story 29.3): one monospace status line per leg
 * that is uploading, processing, published, failed, or timed out. No spinner and
 * no animation (nothing to reduce under prefers-reduced-motion); upload progress
 * uses a native progress element. Status is given by text and icon, never by
 * color alone.
 */
export function VideoPublishStatus({ formatStates, skipPreviewedLegs = false }: VideoPublishStatusProps) {
  const rows = formatStates.filter(
    (post) => post.publish_activity && !(skipPreviewedLegs && isSingleVideoPostFormat(post.post_format)),
  );
  if (rows.length === 0) return null;
  return (
    <section aria-label="Video publishing status" data-video-publish-status className="space-y-2">
      <h3 className="text-xs font-mono uppercase tracking-widest text-graphite">Video publishing</h3>
      <ul className="space-y-2">
        {rows.map((post) => {
          const activity = post.publish_activity as PublishActivity;
          return (
            <li
              key={`${post.platform}-${post.post_format}`}
              data-testid={`video-publish-status-${post.platform}`}
              data-phase={activity.phase}
              className="flex items-start gap-2"
            >
              <PhaseIcon platform={post.platform} phase={activity.phase} />
              <div className="min-w-0 flex-1 space-y-1">
                <VideoPublishLine
                  platform={post.platform}
                  activity={activity}
                  className="font-mono text-xs text-ink break-words"
                />
                {activity.phase === "uploading" && activity.percent != null && (
                  <progress
                    className="h-1 w-full max-w-xs motion-reduce:transition-none"
                    max={100}
                    value={activity.percent}
                    aria-label={`${platformLabel(post.platform)} video sent`}
                  />
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
