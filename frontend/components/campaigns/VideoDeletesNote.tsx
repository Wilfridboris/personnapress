import { Download } from "lucide-react";
import { platformName } from "@/lib/publishReadiness";
import { videoDay } from "@/lib/videoAssets";
import { videoDownloadUrl } from "@/lib/videoDownload";
import type { CampaignPostFormatState, VideoAsset } from "@/lib/types";

/**
 * Under the player of a published post, in the days before our copy of its
 * video goes (Story 36-9): the day, and a way to keep the file.
 */
export function VideoDeletesNote({ video, state }: { video: VideoAsset; state: CampaignPostFormatState }) {
  const day = videoDay(video.deletes_at);
  if (!day || state.status !== "published") return null;
  const href = videoDownloadUrl(video);
  return (
    <div className="mt-3 space-y-1 text-center text-sm text-ink text-pretty" data-video-deletes={video.id}>
      <p>
        We delete our copy of this video on <span className="whitespace-nowrap">{day}</span>. Your post on{" "}
        {platformName(state.platform)} is not affected.
      </p>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          aria-label="Download the video"
          className="inline-flex min-h-11 items-center gap-1.5 underline underline-offset-4 hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
        >
          <Download className="size-4 shrink-0" aria-hidden="true" />
          Download
        </a>
      ) : null}
    </div>
  );
}
