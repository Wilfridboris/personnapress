"use client";

import { useId, useRef } from "react";
import { Film, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { VideoCoverDialog, type VideoCoverDialogProps } from "@/components/campaigns/VideoCoverDialog";
import { coverFrame } from "@/components/campaigns/VideoPreviewPlayer";
import { cn } from "@/lib/utils";
import { coverSource } from "@/lib/videoCover";
import type { VideoAsset } from "@/lib/types";

export interface VideoCoverControlProps extends Omit<VideoCoverDialogProps, "video"> {
  platformName: string;
  /** The post's video, ready; null when it could not load, and then the cover can only be removed. */
  video: VideoAsset | null;
  /** The name the cover's image has in Media. */
  coverName?: string | null;
  /** Another save of this post's media is running. */
  busy: boolean;
  /** The dialog is open; the card holds it, so it can close when the post gets another video. */
  open: boolean;
  onOpen: () => void;
  onRemove: () => void;
}

/**
 * The cover of an editable video post (Story 36-8b): what the post shows
 * before it plays, "Choose cover" or "Change cover", and "Remove cover". Only
 * for posts whose platform takes one (`state.takes_cover`).
 */
export function VideoCoverControl({
  platformName,
  video,
  coverName,
  busy,
  open,
  onOpen,
  onRemove,
  ...dialog
}: VideoCoverControlProps) {
  const uid = useId();
  const { state, coverUrl } = dialog;
  const chooseRef = useRef<HTMLButtonElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const source = coverSource(state, coverName);
  const wide = coverFrame(video, state.post_format, 1).ratio > 1;
  const showsImage = !!source && !!coverUrl;

  return (
    <section aria-labelledby={`${uid}-heading`} className="space-y-3 pt-3" data-video-cover={source ? "chosen" : "none"}>
      <h4 ref={headingRef} id={`${uid}-heading`} tabIndex={-1} className="text-label text-graphite focus:outline-none">
        Cover
      </h4>
      <div
        className={cn(
          "flex flex-col gap-3 border border-border bg-white p-3 sm:flex-row",
          showsImage ? "sm:items-start" : "sm:items-center",
        )}
      >
        <div className="flex min-w-0 flex-1 items-start gap-3">
          {showsImage ? (
            <div
              className="w-full shrink-0 overflow-hidden border border-ink"
              style={coverFrame(video, state.post_format, wide ? 4.5 : 7).style}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={coverUrl} alt="" className="block size-full object-cover" data-cover-image="" />
            </div>
          ) : null}
          <p className="min-w-0 text-sm text-ink text-pretty [overflow-wrap:anywhere]">
            {source ?? `${platformName} picks the cover.`}
          </p>
        </div>
        <div className={cn("flex flex-wrap gap-2", showsImage && "sm:flex-col")}>
          {video ? (
            <Button
              ref={chooseRef}
              variant="secondary"
              size="sm"
              iconStart={Film}
              aria-haspopup="dialog"
              // Not `disabled`: keyboard focus stays here while the card saves.
              aria-disabled={busy || undefined}
              className={busy ? "cursor-not-allowed opacity-40" : undefined}
              onClick={() => {
                if (!busy) onOpen();
              }}
            >
              {source ? "Change cover" : "Choose cover"}
            </Button>
          ) : null}
          {source ? (
            <Button
              variant="quiet"
              size="sm"
              iconStart={X}
              disabled={busy}
              onClick={() => {
                // This button goes away with the cover.
                (chooseRef.current ?? headingRef.current)?.focus();
                onRemove();
              }}
            >
              Remove cover
            </Button>
          ) : null}
        </div>
      </div>
      {open && video ? <VideoCoverDialog key={video.id} {...dialog} video={video} /> : null}
    </section>
  );
}
