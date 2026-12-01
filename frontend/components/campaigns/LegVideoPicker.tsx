"use client";

import { useEffect, useId, useState } from "react";
import { CheckCircle2, Info, XCircle } from "lucide-react";
import { APIError } from "@/lib/api";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { useSetMediaSelection } from "@/hooks/useCampaignMedia";
import { formatBytes, formatLength } from "@/components/campaigns/CampaignVideoPanel";
import { HARD_LIMITS, countChars, dangerThreshold, overLimit } from "@/lib/platformLimits";
import { cn } from "@/lib/utils";
import { FORMAT_LABELS } from "@/components/campaigns/FormatSelector";
import type { CampaignPostFormatState, PostFormat, ReelContent, VideoAsset, VideoFormatFit } from "@/lib/types";

/** Where a format shows besides the Feed, for the Feed choice (only formats that carry share_to_feed). */
const FORMAT_TABS: Partial<Record<PostFormat, string>> = { reel: "Reels tab" };

interface LegVideoPickerProps {
  campaignId: string;
  platform: string;
  platformLabel: string;
  formatState: CampaignPostFormatState;
  readOnly: boolean;
  /**
   * False for a format that publishes the video only (a Story, Story 29.5): no
   * caption field and no Feed choice; choosing a video saves an empty caption.
   */
  withCaption?: boolean;
  /**
   * False for a Reel with no Feed choice (a Facebook Reel, Story 29.6): only an
   * Instagram Reel sends share_to_feed, so the choice is shown only there.
   */
  withFeedChoice?: boolean;
  /**
   * What the text is called on this platform (Story 29.8): an X Video post
   * publishes its text as the post itself, so it reads "Post text" there.
   * Defaults to "Caption".
   */
  captionLabel?: string;
}

function fitFor(item: VideoAsset, platform: string, postFormat: string): VideoFormatFit | undefined {
  return item.fits.find((fit) => fit.platform === platform && fit.post_format === postFormat);
}

function FitLine({ fit, formatLabel }: { fit: VideoFormatFit | undefined; formatLabel: string }) {
  if (!fit) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-graphite">
        <Info className="size-3.5 shrink-0" aria-hidden="true" />
        The fit for this {formatLabel} is checked when you publish.
      </p>
    );
  }
  if (fit.blocker) {
    return (
      <p className="flex items-start gap-1.5 text-xs text-graphite">
        <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
        <span>Not available yet. {fit.blocker}</span>
      </p>
    );
  }
  if (fit.fits) {
    return (
      <p className="flex items-center gap-1.5 text-xs text-ink">
        <CheckCircle2 className="size-3.5 shrink-0" aria-hidden="true" />
        Fits this {formatLabel}.
      </p>
    );
  }
  return (
    <div className="text-xs text-ink">
      <p className="flex items-center gap-1.5 font-medium">
        <XCircle className="size-3.5 shrink-0" aria-hidden="true" />
        Does not fit this {formatLabel}.
      </p>
      <ul className="mt-1 ml-5 list-disc space-y-0.5 text-graphite">
        {fit.messages.map((message) => (
          <li key={message}>{message}</li>
        ))}
      </ul>
    </div>
  );
}

function videoFacts(item: VideoAsset): string {
  const facts: string[] = [];
  const meta = item.metadata;
  if (meta?.duration_seconds) facts.push(formatLength(meta.duration_seconds));
  if (meta?.width && meta?.height) facts.push(`${meta.width} by ${meta.height}`);
  if (meta?.byte_size) facts.push(formatBytes(meta.byte_size));
  return facts.join(", ");
}

/**
 * The video for one single-video leg (Story 29.4, an Instagram Reel; reused by
 * the Facebook Reel with `withFeedChoice={false}`, Story 29.6, and other video
 * formats). Choose one of the Campaign's
 * ready videos (from the Campaign video panel's data), see whether it fits
 * this format from the API, and edit the caption and the Feed choice. With
 * `withCaption={false}` (a video Story, Story 29.5) there is no caption or
 * Feed choice; a choice saves an empty caption, and leftover text gets a
 * Remove text button. Read-only or locked, it shows the chosen video, its
 * caption (when the format has one), and checks only; the full playable
 * preview is Story 29.11.
 */
export function LegVideoPicker({
  campaignId,
  platform,
  platformLabel,
  formatState,
  readOnly,
  withCaption = true,
  withFeedChoice = true,
  captionLabel = "Caption",
}: LegVideoPickerProps) {
  const editable = !readOnly && !formatState.locked;
  const postFormat = formatState.post_format;
  const formatName = FORMAT_LABELS[postFormat] ?? postFormat;
  const formatLabel = `${platformLabel} ${formatName}`;
  const tabName = FORMAT_TABS[postFormat] ?? `${formatName} tab`;
  const content = (formatState.content ?? {}) as Partial<ReelContent>;
  const savedCaption = typeof content.caption === "string" ? content.caption : "";
  const shareToFeed = content.share_to_feed !== false;
  const selectedId = formatState.media_refs?.[0] ?? null;

  const videosQuery = useCampaignVideos(campaignId);
  const setSelection = useSetMediaSelection(campaignId);
  const [caption, setCaption] = useState(savedCaption);
  const [error, setError] = useState<string | null>(null);
  const groupId = useId();
  const captionId = useId();
  const counterId = useId();

  // Follow the saved caption when the server value changes (another save, a refetch).
  useEffect(() => {
    setCaption(savedCaption);
  }, [savedCaption]);

  const ready = (videosQuery.data?.items ?? []).filter((item) => item.status === "ready");
  const selected = ready.find((item) => item.id === selectedId) ?? null;
  const loaded = videosQuery.isSuccess;
  // A saved choice that is no longer a ready video (removed, or replaced while uploading).
  const selectionGone = loaded && !!selectedId && !selected;
  const limit = HARD_LIMITS[platform];
  const count = countChars(platform, caption);
  const over = overLimit(platform, caption) > 0;
  const danger = count >= dangerThreshold(platform);
  const messages = formatState.validation?.messages ?? [];
  const busy = setSelection.isPending;

  function save(update: { mediaItemId?: string | null; caption?: string; shareToFeed?: boolean }) {
    setError(null);
    // Never resend a saved choice that is no longer a ready video: the server
    // would refuse the whole save (and with it a caption edit).
    const id = update.mediaItemId !== undefined ? update.mediaItemId : selected ? selected.id : null;
    setSelection.mutate(
      {
        platform,
        items: id ? [{ media_item_id: id }] : [],
        // A video-only format (a Story) never carries text: clear any left over.
        caption: withCaption ? update.caption : "",
        shareToFeed: withCaption && withFeedChoice ? update.shareToFeed : undefined,
      },
      {
        onError: (err) => {
          setError(err instanceof APIError ? err.message : "The video choice could not be saved. Try again.");
        },
      },
    );
  }

  return (
    <div className="space-y-4" data-leg-video={platform}>
      <fieldset className="space-y-2" aria-describedby={`${groupId}-hint`}>
        <legend className="text-xs font-mono uppercase tracking-widest text-graphite">Video for this {formatLabel}</legend>
        <p id={`${groupId}-hint`} className="text-xs text-graphite">
          {editable
            ? "Choose one of the campaign videos. Upload or replace videos in the campaign video section."
            : "The video that will be published."}
        </p>
        {videosQuery.isLoading ? (
          <p role="status" className="text-sm text-graphite">Loading the campaign videos.</p>
        ) : videosQuery.isError ? (
          <p role="status" className="text-sm text-graphite">The campaign videos could not load. Reload the page to try again.</p>
        ) : selectionGone ? null : !editable ? (
          selected ? (
            <div className="border border-border p-3 space-y-1">
              <p className="text-sm text-ink break-all">{selected.filename ?? "Campaign video"}</p>
              <p className="text-xs font-mono text-graphite">{videoFacts(selected)}</p>
              <FitLine fit={fitFor(selected, platform, postFormat)} formatLabel={formatLabel} />
            </div>
          ) : (
            <p className="text-sm text-graphite">No video is chosen for this {formatLabel}.</p>
          )
        ) : ready.length === 0 ? (
          <p className="flex items-center gap-1.5 text-sm text-graphite">
            <Info className="size-3.5 shrink-0" aria-hidden="true" />
            No video is ready yet. Upload one in the campaign video section, then choose it here.
          </p>
        ) : (
          <ul className="space-y-2">
            {ready.map((item) => {
              const checked = item.id === selectedId;
              return (
                <li key={item.id}>
                  <label
                    className={cn(
                      "flex min-h-11 cursor-pointer items-start gap-3 border p-3 transition-colors",
                      "focus-within:ring-2 focus-within:ring-ink focus-within:ring-offset-2",
                      checked ? "border-ink" : "border-border hover:border-ink",
                      busy && "cursor-wait opacity-60",
                    )}
                  >
                    <input
                      type="radio"
                      name={`${groupId}-video`}
                      value={item.id}
                      checked={checked}
                      disabled={busy}
                      onChange={() => save({ mediaItemId: item.id })}
                      className="mt-1 size-4 shrink-0 accent-ink"
                    />
                    <span className="min-w-0 flex-1 space-y-1">
                      <span className="block text-sm text-ink break-all">{item.filename ?? "Campaign video"}</span>
                      <span className="block text-xs font-mono text-graphite">{videoFacts(item)}</span>
                      <FitLine fit={fitFor(item, platform, postFormat)} formatLabel={formatLabel} />
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
        {selectionGone ? (
          <p className="flex items-start gap-1.5 text-sm text-ink">
            <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
            The video chosen for this {formatLabel} is no longer available.
            {editable && ready.length > 0 ? " Choose another one below." : ""}
          </p>
        ) : null}
        {selectionGone && editable && ready.length > 0 ? (
          <ul className="space-y-2">
            {ready.map((item) => (
              <li key={item.id}>
                <label
                  className={cn(
                    "flex min-h-11 cursor-pointer items-start gap-3 border border-border p-3 transition-colors hover:border-ink",
                    "focus-within:ring-2 focus-within:ring-ink focus-within:ring-offset-2",
                    busy && "cursor-wait opacity-60",
                  )}
                >
                  <input
                    type="radio"
                    name={`${groupId}-video`}
                    value={item.id}
                    checked={false}
                    disabled={busy}
                    onChange={() => save({ mediaItemId: item.id })}
                    className="mt-1 size-4 shrink-0 accent-ink"
                  />
                  <span className="min-w-0 flex-1 space-y-1">
                    <span className="block text-sm text-ink break-all">{item.filename ?? "Campaign video"}</span>
                    <span className="block text-xs font-mono text-graphite">{videoFacts(item)}</span>
                    <FitLine fit={fitFor(item, platform, postFormat)} formatLabel={formatLabel} />
                  </span>
                </label>
              </li>
            ))}
          </ul>
        ) : null}
      </fieldset>

      {withCaption ? (
      <div className="space-y-1">
        <label htmlFor={captionId} className="text-xs font-mono uppercase tracking-widest text-graphite">
          {captionLabel}
        </label>
        {editable ? (
          <>
            <textarea
              id={captionId}
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              aria-describedby={counterId}
              className="w-full resize-none bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink placeholder:text-graphite [field-sizing:content] min-h-[6rem] max-h-[32rem] overflow-y-auto"
              placeholder={`${platformLabel} ${captionLabel.toLowerCase()}...`}
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span
                id={counterId}
                className={cn("text-xs font-mono", over ? "text-[#8B0000]" : danger ? "text-danger" : "text-graphite")}
                aria-live="polite"
                aria-atomic="true"
              >
                {count} / {limit}
                {over ? " (over the limit, shorten it to save)" : ""}
              </span>
              <button
                type="button"
                onClick={() => save({ caption })}
                disabled={busy || !loaded || over || caption === savedCaption}
                className="inline-flex min-h-11 items-center px-4 border border-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                Save {captionLabel.toLowerCase()}
              </button>
            </div>
          </>
        ) : (
          <p id={captionId} className="whitespace-pre-wrap text-sm font-mono text-ink">
            {savedCaption || `No ${captionLabel.toLowerCase()}.`}
          </p>
        )}
      </div>
      ) : null}

      {!withCaption && editable && savedCaption.trim() !== "" ? (
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-sm text-ink">This {formatName} still holds text it will not show.</p>
          <button
            type="button"
            onClick={() => save({ caption: "" })}
            disabled={busy || !loaded}
            className="inline-flex min-h-11 items-center px-4 border border-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            Remove text
          </button>
        </div>
      ) : null}

      {withCaption && withFeedChoice && "share_to_feed" in content ? (
        editable ? (
          <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-ink">
            <input
              type="checkbox"
              checked={shareToFeed}
              disabled={busy}
              onChange={(e) => save({ shareToFeed: e.target.checked })}
              className="size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
            />
            Also show this {formatName} in the {platformLabel} Feed, not only the {tabName}
          </label>
        ) : (
          <p className="text-sm text-graphite">
            {shareToFeed
              ? `Also shown in the ${platformLabel} Feed.`
              : `Shown in the ${tabName} only.`}
          </p>
        )
      ) : null}

      {error ? (
        <p role="alert" className="flex items-start gap-1.5 text-sm text-ink">
          <XCircle className="size-4 shrink-0 mt-0.5" aria-hidden="true" />
          {error}
        </p>
      ) : null}

      {messages.length > 0 ? (
        <div className="border border-ink p-3" role="status" aria-live="polite">
          <p className="text-xs font-mono uppercase tracking-widest text-graphite mb-1">Before this can publish</p>
          <ul className="list-disc ml-5 space-y-1 text-sm text-ink">
            {messages.map((message) => (
              <li key={message}>{message}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
