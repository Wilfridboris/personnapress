"use client";

import { useEffect, useId, useRef, useState, type FocusEvent } from "react";
import { Info, XCircle } from "lucide-react";
import { FitLine, fitFor, videoFacts } from "@/components/campaigns/videoFit";
import { APIError } from "@/lib/api";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { useSetMediaSelection } from "@/hooks/useCampaignMedia";
import { HARD_LIMITS, countChars, dangerThreshold, overLimit } from "@/lib/platformLimits";
import { cn } from "@/lib/utils";
import { FORMAT_LABELS } from "@/components/campaigns/FormatSelector";
import type { CampaignPostFormatState, PostFormat, ReelContent, VideoAsset } from "@/lib/types";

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
   * The name of the text field, its save button and its empty line. Every
   * platform calls a post's words "Post text" (Kit section 1), which is the
   * default; callers pass it explicitly only to keep the name visible at the
   * call site.
   */
  captionLabel?: string;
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
 * caption (when the format has one), and checks only (kept for any caller
 * outside the Approval Gate); the gate itself shows the playable preview
 * instead (Story 29.11, `VideoFormatPreview`) and mounts the picker only
 * while the leg is editable. A typed
 * caption saves itself when the field loses focus (as the 28.2 captions do),
 * and leaving the page with unsaved text asks first.
 */
export function LegVideoPicker({
  campaignId,
  platform,
  platformLabel,
  formatState,
  readOnly,
  withCaption = true,
  withFeedChoice = true,
  captionLabel = "Post text",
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

  // Follow the saved caption when the server value changes (another save, a
  // refetch), but keep text typed while a save was on its way (Story 29.11).
  const prevSavedRef = useRef(savedCaption);
  const sentCaptionRef = useRef<string | null>(null);
  useEffect(() => {
    const prevSaved = prevSavedRef.current;
    prevSavedRef.current = savedCaption;
    setCaption((current) =>
      current === prevSaved || current === sentCaptionRef.current ? savedCaption : current,
    );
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
  const captionDirty = editable && withCaption && caption !== savedCaption;

  // Story 29.11 (29.4 deferral): warn before leaving the page with unsaved text.
  useEffect(() => {
    if (!captionDirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [captionDirty]);

  // Save a changed caption when the field (or the Save button) loses focus,
  // as the 28.2 captions do. Focus moving between the field and Save, or onto
  // a video choice or the Feed choice (those saves carry the typed text
  // themselves), saves nothing here; nor does text that cannot be saved now.
  function handleCaptionBlur(e: FocusEvent<HTMLElement>) {
    const next = e.relatedTarget as HTMLElement | null;
    if (next && (next.id === captionId || next.closest("[data-caption-save], [data-caption-carrier]"))) return;
    if (!captionDirty || busy || !loaded || over) return;
    save({ caption });
  }

  function save(update: { mediaItemId?: string | null; caption?: string; shareToFeed?: boolean }) {
    setError(null);
    // Never resend a saved choice that is no longer a ready video: the server
    // would refuse the whole save (and with it a caption edit).
    const id = update.mediaItemId !== undefined ? update.mediaItemId : selected ? selected.id : null;
    // A video or Feed choice made with unsaved text sends the text too, so a
    // choice never drops a typed caption (Story 29.11).
    const text = update.caption !== undefined ? update.caption : captionDirty && !over ? caption : undefined;
    if (text !== undefined) sentCaptionRef.current = text;
    setSelection.mutate(
      {
        platform,
        items: id ? [{ media_item_id: id }] : [],
        // A video-only format (a Story) never carries text: clear any left over.
        caption: withCaption ? text : "",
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
                      data-caption-carrier=""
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
          <p role="status" className="flex items-start gap-1.5 text-sm text-ink">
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
                    data-caption-carrier=""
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
              onBlur={handleCaptionBlur}
              aria-describedby={counterId}
              className="w-full resize-none bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink placeholder:text-graphite [field-sizing:content] min-h-[6rem] max-h-[32rem] overflow-y-auto"
              placeholder={`${platformLabel} ${captionLabel.toLowerCase()}...`}
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span
                id={counterId}
                className={cn("text-xs font-mono", over ? "text-[#8B0000]" : danger ? "text-danger" : "text-graphite")}
              >
                {count} / {limit}
                {over ? " (over the limit, shorten it to save)" : ""}
              </span>
              {/* Epic 29 retro FN-9: announce threshold crossings only, never each keystroke. */}
              <span className="sr-only" role="status" aria-live="polite" data-caption-threshold="">
                {over
                  ? `Over the ${limit} character limit. Shorten it to save.`
                  : danger
                    ? `Close to the ${limit} character limit.`
                    : ""}
              </span>
              <button
                type="button"
                data-caption-save=""
                onClick={() => save({ caption })}
                onBlur={handleCaptionBlur}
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
              data-caption-carrier=""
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
