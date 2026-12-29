"use client";

import { Fragment } from "react";
import { VideoOff } from "lucide-react";
import { coverFrame } from "@/components/campaigns/VideoPreviewPlayer";
import { isWebUrl } from "@/components/campaigns/ViewLiveLink";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { formatUsesMedia, legName } from "@/lib/mediaTray";
import { platformName } from "@/lib/publishReadiness";
import { VIDEO_REMOVED_MESSAGE, videoDay } from "@/lib/videoAssets";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

/** Height of the cover, lower than the player was: there is nothing to play. The neutral tile is lower still. */
const COVER_HEIGHT_REM = 16;
const TILE_HEIGHT_REM = 12;

/** The posts that went out with this video and can still be opened, this card's own first. A Story is gone after 24 hours. */
function livePosts(id: string, posts: readonly CampaignPostFormatState[], own: CampaignPostFormatState) {
  return posts
    .filter(
      (post) =>
        post.status === "published" &&
        post.post_format !== "story" &&
        formatUsesMedia(post.post_format) &&
        (post.media_refs ?? []).includes(id) &&
        isWebUrl(post.permalink),
    )
    .sort((a, b) => Number(b.platform === own.platform) - Number(a.platform === own.platform));
}

/**
 * Where a video played before our copy was deleted (Story 36-9): its cover
 * with a strip that says so, or a neutral tile, in the shape of the post; the
 * day it was deleted; that the post itself is not affected; and links to the
 * posts that went out with it.
 */
export function RemovedVideoPreview({
  campaignId,
  video,
  state,
  coverUrl,
}: {
  campaignId: string;
  video: VideoAsset;
  state: CampaignPostFormatState;
  /** The post's own cover image, when it has one. */
  coverUrl?: string | null;
}) {
  const { data } = useCampaignPostFormats(campaignId);
  const published = state.status === "published";
  const story = published && state.post_format === "story";
  const live = story ? [] : livePosts(video.id, data?.posts ?? [state], state);
  const day = videoDay(video.removed_at);
  const { style } = coverFrame(video, state.post_format, coverUrl ? COVER_HEIGHT_REM : TILE_HEIGHT_REM);

  return (
    <figure className="min-w-0 space-y-3" data-video-removed={video.id}>
      <div
        className="relative mx-auto flex w-full items-center justify-center overflow-hidden border border-ink bg-paper"
        style={style}
        data-preview-frame={coverUrl ? "cover" : "tile"}
      >
        {coverUrl ? (
          <>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={coverUrl} alt="Cover of the deleted video" className="block size-full object-cover" />
            <span className="absolute inset-x-0 bottom-0 flex items-center justify-center gap-1.5 bg-ink px-2 py-1.5 text-xs font-medium text-white">
              <VideoOff className="size-4 shrink-0" aria-hidden="true" />
              Video deleted
            </span>
          </>
        ) : (
          <VideoOff className="size-6 text-graphite" aria-hidden="true" />
        )}
      </div>
      <figcaption className="space-y-1 text-center text-sm text-ink text-pretty">
        <p>
          {day ? (
            <>
              Video deleted on <span className="whitespace-nowrap">{day}</span>.
            </>
          ) : (
            "Video deleted."
          )}
        </p>
        {story ? (
          <p>We delete our copy after posting. Stories show for 24 hours, so there is no live post to open.</p>
        ) : published ? (
          <p>We delete our copy after posting. Your post on {platformName(state.platform)} is not affected.</p>
        ) : (
          <p>{VIDEO_REMOVED_MESSAGE}</p>
        )}
        {live.length > 0 ? (
          <p>
            {live.length === 1 ? "Live post: " : "Live posts: "}
            {live.map((post, i) => (
              <Fragment key={`${post.platform}-${post.post_format}`}>
                {i > 0 ? ", " : null}
                <a
                  href={post.permalink ?? undefined}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline underline-offset-4 hover:no-underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
                >
                  {legName(post.platform, post.post_format)}
                  <span className="sr-only"> (opens in a new tab)</span>
                </a>
              </Fragment>
            ))}
          </p>
        ) : null}
      </figcaption>
    </figure>
  );
}
