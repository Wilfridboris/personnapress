"use client";

import { useEffect, useId, useRef, useState, type FocusEvent } from "react";
import { ArrowDown, ArrowUp, Film, ImagePlus, Info, Plus, Trash2, X } from "lucide-react";
import { APIError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useUIStore } from "@/lib/stores/useUIStore";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import {
  MEDIA_UPLOAD_EXTENSIONS,
  MEDIA_UPLOAD_MAX_BYTES,
  useCampaignMediaItems,
  useDeleteCampaignMedia,
  useSetMediaSelection,
  useUploadCampaignMedia,
} from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { FitLine, fitFor, videoFacts } from "@/components/campaigns/videoFit";
import { HARD_LIMITS, countChars, dangerThreshold, overLimit } from "@/lib/platformLimits";
import type {
  CampaignPostFormatState,
  CarouselContent,
  MediaItem,
  MediaSelectionItem,
  VideoAsset,
} from "@/lib/types";
import { takesMixedMedia } from "@/lib/types";

const FORMAT_NAMES: Record<string, string> = {
  carousel: "Carousel",
  multi_image: "Multi-image",
  story: "Story",
};

// Formats whose per-image text is published as the image's alt text:
// Instagram Carousel (backend/app/services/publishing.py, _carousel_images) and
// LinkedIn Multi-image (_publish_linkedin_multi_image). Elsewhere (X Multi-image,
// Threads Carousel) the text stays in PersonnaPress as a note.
const ALT_TEXT_FORMATS: ReadonlySet<string> = new Set(["instagram:carousel", "linkedin:multi_image"]);

const ACCEPTED_TYPES = ["image/png", "image/jpeg", "image/webp", ...MEDIA_UPLOAD_EXTENSIONS].join(",");

/** Client-side pre-check only; the server is authoritative. */
function uploadProblem(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!MEDIA_UPLOAD_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    return "Only .png, .jpg, .jpeg, and .webp files are supported.";
  }
  if (file.size > MEDIA_UPLOAD_MAX_BYTES) {
    return "Image must be under 5 MB.";
  }
  return null;
}

interface MediaItemsManagerProps {
  campaignId: string;
  platform: string;
  /** Display name of the platform, e.g. "Instagram". */
  platformLabel: string;
  formatState: CampaignPostFormatState;
  readOnly?: boolean;
}

interface SelectedEntry {
  id: string;
  caption: string;
}

/**
 * Where keyboard focus goes after a save re-renders the list. `id: null`
 * targets the list heading (used when the last image is removed).
 */
type FocusTarget = { id: string | null; action: "up" | "down" | "remove" } | null;

function readContent(state: CampaignPostFormatState): CarouselContent {
  const content = (state.content ?? {}) as Partial<CarouselContent>;
  return {
    caption: typeof content.caption === "string" ? content.caption : "",
    slides: Array.isArray(content.slides) ? content.slides : [],
  };
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/**
 * Media Items manager (Story 28.2).
 *
 * Upload images into the Campaign pool and pick an ordered subset for one
 * carousel or multi-image post. Reordering uses explicit Move up, Move down,
 * and Remove buttons only (no drag). Every order change is saved straight
 * away through the selection endpoint, so the order shown is the saved
 * order. Post text and per-image text are edited locally and saved on blur or with the save button;
 * an order change also carries them when they are within limits. Count limits
 * come from the API, never from here.
 */
export function MediaItemsManager({
  campaignId,
  platform,
  platformLabel,
  formatState,
  readOnly = false,
}: MediaItemsManagerProps) {
  const uid = useId();
  const addToast = useUIStore((s) => s.addToast);
  const locked = formatState.locked;
  const isReadOnly = readOnly || locked;

  const { data: poolData, isLoading: isPoolLoading, isError: isPoolError } =
    useCampaignMediaItems(campaignId);
  const uploadMutation = useUploadCampaignMedia(campaignId);
  const deleteMutation = useDeleteCampaignMedia(campaignId);
  const selectionMutation = useSetMediaSelection(campaignId);

  const pool: MediaItem[] = poolData?.items ?? [];
  const poolById = new Map(pool.map((item) => [item.id, item]));

  // Story 29.10: a mixed carousel (Threads) also takes the Campaign's ready
  // videos, from the Campaign video panel's data. Every label then says
  // "item" instead of "image".
  const mixed = takesMixedMedia(platform, formatState.post_format);
  const altText = !mixed && ALT_TEXT_FORMATS.has(`${platform}:${formatState.post_format}`);
  const { data: videoData, isLoading: isVideosLoading, isError: isVideosError } = useCampaignVideos(
    campaignId,
    mixed,
  );
  const videos: VideoAsset[] = mixed ? (videoData?.items ?? []) : [];
  const readyVideos = videos.filter((video) => video.status === "ready");
  const videoById = new Map(videos.map((video) => [video.id, video]));
  const noun = mixed ? "item" : "image";
  const Noun = mixed ? "Item" : "Image";

  // Server truth for this post.
  const refs = formatState.media_refs ?? [];
  const content = readContent(formatState);
  const serverSlides: Record<string, string> = Object.fromEntries(
    refs.map((id, i) => [id, content.slides?.[i]?.caption ?? ""]),
  );
  const serverKey = JSON.stringify([refs, content.slides, content.caption]);

  // Local caption drafts. When the saved state changes, a draft the user has
  // edited (it differs from the previous saved value) survives for every image
  // still in the post; untouched drafts take the new saved value.
  const [synced, setSynced] = useState({ key: serverKey, caption: content.caption, slides: serverSlides });
  const [captionDraft, setCaptionDraft] = useState(content.caption);
  const [slideDrafts, setSlideDrafts] = useState<Record<string, string>>(serverSlides);
  if (synced.key !== serverKey) {
    const captionWasEdited = captionDraft !== synced.caption;
    setCaptionDraft(captionWasEdited ? captionDraft : content.caption);
    setSlideDrafts(
      Object.fromEntries(
        refs.map((id) => {
          const draft = slideDrafts[id];
          const previous = synced.slides[id];
          const edited = draft !== undefined && previous !== undefined && draft !== previous;
          return [id, edited ? draft : serverSlides[id]];
        }),
      ),
    );
    setSynced({ key: serverKey, caption: content.caption, slides: serverSlides });
  }

  const [announcement, setAnnouncement] = useState("");
  const [pendingDelete, setPendingDelete] = useState<MediaItem | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const focusTargetRef = useRef<FocusTarget>(null);

  // Restore keyboard focus after a save re-renders the list, so a keyboard
  // user keeps their place. Runs once the save settles (buttons re-enabled)
  // and always clears the target.
  const busy = selectionMutation.isPending;
  useEffect(() => {
    const target = focusTargetRef.current;
    const root = containerRef.current;
    if (!target || !root || busy) return;
    focusTargetRef.current = null;
    if (target.id === null) {
      root.querySelector<HTMLElement>("[data-media-heading]")?.focus();
      return;
    }
    const find = (action: string) =>
      root.querySelector<HTMLButtonElement>(
        `[data-media-id="${target.id}"][data-media-action="${action}"]`,
      );
    let el = find(target.action);
    if (!el || el.disabled) el = find("remove");
    if (el && !el.disabled) el.focus();
  }, [serverKey, busy]);

  const selected: SelectedEntry[] = refs.map((id) => ({ id, caption: slideDrafts[id] ?? "" }));
  const limits = formatState.media_limits ?? null;
  const count = selected.length;
  const atMax = limits ? count >= limits.max_items : false;
  const formatName = FORMAT_NAMES[formatState.post_format] ?? "post";
  const formatTitle = `${platformLabel} ${formatName}`;

  // The same platform text limit the backend applies to the caption. Per-image
  // text uses the limit the API reports for this format (Instagram Carousel
  // alt text, Story 28.3), falling back to the platform text limit.
  const captionLimit = HARD_LIMITS[platform];
  const isOver = (text: string) => captionLimit !== undefined && overLimit(platform, text) > 0;
  const slideLimit = limits?.slide_caption_max_chars ?? captionLimit;
  const slideHint = limits?.slide_caption_hint ?? null;
  const isSlideOver = (text: string) =>
    slideLimit !== undefined && countChars(platform, text) > slideLimit;
  // Same 95 percent warning point as the caption counter.
  const isSlideDanger = (text: string) =>
    slideLimit !== undefined && countChars(platform, text) >= Math.floor(slideLimit * 0.95);
  const captionCount = countChars(platform, captionDraft);
  const captionOver = isOver(captionDraft);
  const captionDanger = captionLimit !== undefined && captionCount >= dangerThreshold(platform);
  const anySlideOver = selected.some((entry) => isSlideOver(entry.caption));
  const anyOver = captionOver || anySlideOver;
  const captionsDirty =
    captionDraft !== content.caption || refs.some((id) => (slideDrafts[id] ?? "") !== serverSlides[id]);

  // Image-only formats (Stories, Story 28.6) show no caption and no per-image
  // text. Their text fields are replaced by a plain note; a field stays visible
  // only while it still holds text, so the user can clear what the backend
  // reports rather than having it dropped silently.
  const textSupported = limits?.text_supported !== false;
  const textNote = limits?.text_note ?? null;
  const showCaptionField = textSupported || captionDraft.trim() !== "" || content.caption.trim() !== "";
  const showSlideField = (entry: SelectedEntry) =>
    textSupported || entry.caption.trim() !== "" || (serverSlides[entry.id] ?? "").trim() !== "";
  const showSaveCaptions = textSupported || showCaptionField || selected.some(showSlideField);
  // What the save button saves, in the names of the fields it saves.
  const savesImageText = selected.some(showSlideField);
  const savedText = showCaptionField && savesImageText
    ? "post and image text"
    : showCaptionField
      ? "post text"
      : "image text";

  /**
   * Persist an ordered selection. Captions travel with it only when within
   * limits; an over-limit draft is replaced by its saved value so an order
   * change never persists an over-limit caption.
   */
  function save(next: SelectedEntry[], message: string, focus: FocusTarget = null) {
    const items: MediaSelectionItem[] = next.map((entry) => {
      // A saved value can itself be over a newer, stricter limit (Instagram alt
      // text since Story 28.3); never re-send it, send no caption instead.
      const saved = serverSlides[entry.id] ?? "";
      const fallback = isSlideOver(saved) ? "" : saved;
      const caption = isSlideOver(entry.caption) ? fallback : entry.caption;
      return { media_item_id: entry.id, ...(caption.trim() ? { caption } : {}) };
    });
    focusTargetRef.current = focus;
    selectionMutation.mutate(
      { platform, items, caption: captionOver ? content.caption : captionDraft },
      {
        onSuccess: () => setAnnouncement(message),
        onError: (err) => {
          focusTargetRef.current = null;
          const text = err instanceof APIError ? err.message : "The images could not be saved.";
          setAnnouncement(text);
          addToast(text, "error");
        },
      },
    );
  }

  function move(index: number, delta: -1 | 1) {
    const target = index + delta;
    if (target < 0 || target >= selected.length) return;
    const next = [...selected];
    const [entry] = next.splice(index, 1);
    next.splice(target, 0, entry);
    save(
      next,
      `${Noun} moved to position ${target + 1} of ${next.length}.`,
      { id: entry.id, action: delta === -1 ? "up" : "down" },
    );
  }

  function removeAt(index: number) {
    const next = selected.filter((_, i) => i !== index);
    const neighbour = selected[index + 1] ?? selected[index - 1];
    save(
      next,
      `${Noun} removed from the post. ${plural(next.length, noun)} selected.`,
      neighbour ? { id: neighbour.id, action: "remove" } : { id: null, action: "remove" },
    );
  }

  function add(item: { id: string }) {
    if (refs.includes(item.id) || atMax) return;
    const next = [...selected, { id: item.id, caption: "" }];
    save(next, `${Noun} added as number ${next.length}. ${plural(next.length, noun)} selected.`, {
      id: item.id,
      action: "up",
    });
  }

  function saveCaptions() {
    if (anyOver || !captionsDirty) return;
    save(selected, `${savedText.charAt(0).toUpperCase()}${savedText.slice(1)} saved.`);
  }

  // Auto-save captions when focus leaves a caption field, unless focus moves
  // to an image control (that action saves the captions itself) or the
  // captions are unchanged, over a limit, or a save is already running.
  function handleCaptionBlur(e: FocusEvent<HTMLElement>) {
    const next = e.relatedTarget as HTMLElement | null;
    if (next?.closest("[data-media-action]")) return;
    if (busy) return;
    saveCaptions();
  }

  async function handleFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    let uploaded = 0;
    for (const file of Array.from(files)) {
      const problem = uploadProblem(file);
      if (problem) {
        addToast(`${file.name}: ${problem}`, "error");
        continue;
      }
      try {
        await uploadMutation.mutateAsync({ file });
        uploaded += 1;
      } catch (err) {
        const text = err instanceof APIError ? err.message : "Image upload failed. Please try again.";
        addToast(`${file.name}: ${text}`, "error");
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (uploaded > 0) {
      setAnnouncement(`${plural(uploaded, "image")} uploaded to the campaign.`);
    }
  }

  function confirmDelete() {
    const item = pendingDelete;
    if (!item) return;
    deleteMutation.mutate(item.id, {
      onSuccess: () => {
        setPendingDelete(null);
        setAnnouncement("Image deleted from the campaign.");
      },
      onError: (err) => {
        setPendingDelete(null);
        const text = err instanceof APIError ? err.message : "The image could not be deleted.";
        setAnnouncement(text);
        addToast(text, "error");
      },
    });
  }

  const takes = limits
    ? limits.min_items === limits.max_items
      ? `exactly ${plural(limits.max_items, noun)}`
      : `${limits.min_items} to ${limits.max_items} ${mixed ? "images or videos" : "images"}`
    : "";
  const countText = limits
    ? `${plural(count, noun)} selected. ${formatTitle} takes ${takes}.`
    : `${plural(count, noun)} selected.`;
  let countStatus = "";
  if (limits && count < limits.min_items) {
    countStatus = `Add ${plural(limits.min_items - count, `more ${noun}`)} to reach the minimum.`;
  } else if (limits && count > limits.max_items) {
    countStatus = `Remove ${plural(count - limits.max_items, noun)} to stay within the limit.`;
  } else if (limits && count === limits.max_items) {
    countStatus = "Maximum reached.";
  }

  const iconButton =
    "inline-flex items-center justify-center gap-1.5 min-h-[44px] min-w-[44px] px-3 border border-ink bg-white text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-white disabled:hover:text-ink";

  const validationMessages = formatState.validation?.messages ?? [];

  return (
    <div ref={containerRef} className="space-y-6" data-testid={`media-manager-${platform}`}>
      {/* Live region for order, add, remove, and upload results. */}
      <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {announcement}
      </p>

      {formatState.publish_ready === false && (
        <p className="flex items-start gap-1.5 text-sm text-graphite">
          <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
          {formatTitle} publishing is not available yet. You can prepare the images and post text
          now.
        </p>
      )}

      {/* Post caption */}
      <div>
        {textNote && (
          <p
            id={`${uid}-text-note`}
            className="flex items-start gap-1.5 text-sm text-graphite mb-3"
            data-testid="media-text-note"
          >
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            {textNote}
          </p>
        )}
        {!showCaptionField ? null : isReadOnly ? (
          <>
            <h5
              id={`${uid}-caption-label`}
              className="block text-xs font-mono uppercase tracking-widest text-graphite mb-1"
            >
              Post text
            </h5>
            <p
              aria-labelledby={`${uid}-caption-label`}
              className="text-sm font-mono text-ink whitespace-pre-wrap py-2"
            >
              {content.caption || "No post text."}
            </p>
          </>
        ) : (
          <>
            <label
              htmlFor={`${uid}-caption`}
              className="block text-xs font-mono uppercase tracking-widest text-graphite mb-1"
            >
              Post text
            </label>
            <textarea
              id={`${uid}-caption`}
              value={captionDraft}
              onChange={(e) => setCaptionDraft(e.target.value)}
              onBlur={handleCaptionBlur}
              aria-invalid={captionOver || undefined}
              aria-describedby={
                [
                  captionLimit !== undefined ? `${uid}-caption-counter` : null,
                  textNote ? `${uid}-text-note` : null,
                ]
                  .filter(Boolean)
                  .join(" ") || undefined
              }
              className="w-full resize-none bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink [field-sizing:content] min-h-[4rem] max-h-[24rem] overflow-y-auto"
            />
            {captionLimit !== undefined && (
              <span
                id={`${uid}-caption-counter`}
                className={cn(
                  "text-xs font-mono mt-1 block",
                  captionOver ? "text-[#8B0000]" : captionDanger ? "text-danger" : "text-graphite",
                )}
                aria-live="polite"
                aria-atomic="true"
              >
                {captionCount} / {captionLimit}
                {captionOver ? " (over the limit)" : ""}
              </span>
            )}
          </>
        )}
      </div>

      {/* Ordered selection */}
      <section aria-labelledby={`${uid}-selected-heading`}>
        <div className="flex flex-wrap items-baseline justify-between gap-2 mb-2">
          <h4
            id={`${uid}-selected-heading`}
            data-media-heading=""
            tabIndex={-1}
            className="text-xs font-mono uppercase tracking-widest text-graphite focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
          >
            {mixed ? "Items in this post" : "Images in this post"}
          </h4>
          <p className="text-xs font-mono text-graphite" data-testid="media-count">
            {countText}
            {countStatus ? ` ${countStatus}` : ""}
          </p>
        </div>
        {slideHint && (
          <p
            id={`${uid}-slide-hint`}
            className="flex items-start gap-1.5 text-sm text-graphite mb-3"
            data-testid="media-slide-hint"
          >
            <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
            {slideHint}
          </p>
        )}

        {selected.length === 0 ? (
          <p className="text-sm text-graphite py-2">
            {isReadOnly
              ? `No ${noun}s selected.`
              : mixed
                ? "No items selected yet. Add images or videos from the campaign media below."
                : "No images selected yet. Add images from the campaign images below."}
          </p>
        ) : (
          <ol className="space-y-3" aria-label={`Ordered ${noun}s for ${platformLabel}`}>
            {selected.map((entry, index) => {
              const item = poolById.get(entry.id);
              const video = item ? undefined : videoById.get(entry.id);
              const position = index + 1;
              return (
                <li
                  key={entry.id}
                  className="flex flex-col sm:flex-row gap-3 border border-ink bg-white p-3 shadow-[4px_4px_0px_#111111]"
                >
                  <div className="flex items-start gap-3 flex-1 min-w-0">
                    <span className="text-xs font-mono text-graphite pt-1 w-14 shrink-0">
                      {Noun} {position}
                    </span>
                    {video ? (
                      <div className="w-40 shrink-0 space-y-1" data-media-video={video.id}>
                        <span className="flex items-center gap-1.5 text-sm font-medium text-ink break-all">
                          <Film className="size-4 shrink-0" aria-hidden="true" />
                          {video.filename || "Video"}
                        </span>
                        {videoFacts(video) && (
                          <span className="block text-xs font-mono text-graphite">{videoFacts(video)}</span>
                        )}
                        {video.status !== "ready" ? (
                          <p className="text-xs text-ink">This video is not ready yet.</p>
                        ) : (
                          <FitLine
                            fit={fitFor(video, platform, formatState.post_format)}
                            formatLabel={formatName}
                          />
                        )}
                      </div>
                    ) : item ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={item.url}
                        alt={item.alt || `Image ${position}`}
                        className="size-20 object-cover border border-border shrink-0"
                      />
                    ) : (
                      <span className="size-20 shrink-0 border border-dashed border-border flex items-center justify-center text-[10px] font-mono text-graphite text-center px-1">
                        {mixed && isVideosLoading
                          ? "Loading item"
                          : mixed && isVideosError
                            ? "Videos could not load"
                            : `${Noun} unavailable`}
                      </span>
                    )}
                    <div className="flex-1 min-w-0">
                      {!showSlideField(entry) ? null : isReadOnly ? (
                        <p className="text-sm text-ink whitespace-pre-wrap">
                          {entry.caption || (
                            <span className="text-graphite">
                              {mixed ? "No note for this item." : altText ? "No alt text for this image." : "No note for this image."}
                            </span>
                          )}
                        </p>
                      ) : (
                        <>
                          <label
                            htmlFor={`${uid}-slide-${entry.id}`}
                            className="block text-[11px] font-mono uppercase tracking-widest text-graphite mb-1"
                          >
                            {mixed
                              ? `Note for item ${position} (optional)`
                              : altText
                                ? `Alt text for image ${position} (optional)`
                                : `Note for image ${position} (optional)`}
                          </label>
                          <input
                            id={`${uid}-slide-${entry.id}`}
                            type="text"
                            value={entry.caption}
                            onChange={(e) => {
                              const value = e.target.value;
                              setSlideDrafts((prev) => ({ ...prev, [entry.id]: value }));
                            }}
                            onBlur={handleCaptionBlur}
                            aria-invalid={isSlideOver(entry.caption) || undefined}
                            aria-describedby={
                              [
                                slideLimit !== undefined ? `${uid}-slide-${entry.id}-counter` : null,
                                slideHint ? `${uid}-slide-hint` : null,
                                textNote ? `${uid}-text-note` : null,
                              ]
                                .filter(Boolean)
                                .join(" ") || undefined
                            }
                            className="w-full min-h-[44px] bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink"
                          />
                          {slideLimit !== undefined && (
                            <span
                              id={`${uid}-slide-${entry.id}-counter`}
                              className={cn(
                                "text-xs font-mono mt-1 block",
                                isSlideOver(entry.caption)
                                  ? "text-[#8B0000]"
                                  : isSlideDanger(entry.caption)
                                    ? "text-danger"
                                    : "text-graphite",
                              )}
                            >
                              {countChars(platform, entry.caption)} / {slideLimit}
                              {isSlideOver(entry.caption) ? " (over the limit)" : ""}
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                  {!isReadOnly && (
                    <div className="flex gap-2 sm:flex-col sm:justify-start shrink-0">
                      <button
                        type="button"
                        data-media-id={entry.id}
                        data-media-action="up"
                        onClick={() => move(index, -1)}
                        disabled={busy || index === 0}
                        aria-label={`Move ${noun} ${position} up`}
                        className={iconButton}
                      >
                        <ArrowUp className="size-4" aria-hidden="true" />
                        <span className="sm:sr-only">Move up</span>
                      </button>
                      <button
                        type="button"
                        data-media-id={entry.id}
                        data-media-action="down"
                        onClick={() => move(index, 1)}
                        disabled={busy || index === selected.length - 1}
                        aria-label={`Move ${noun} ${position} down`}
                        className={iconButton}
                      >
                        <ArrowDown className="size-4" aria-hidden="true" />
                        <span className="sm:sr-only">Move down</span>
                      </button>
                      <button
                        type="button"
                        data-media-id={entry.id}
                        data-media-action="remove"
                        onClick={() => removeAt(index)}
                        disabled={busy}
                        aria-label={`Remove ${noun} ${position} from the post`}
                        className={iconButton}
                      >
                        <X className="size-4" aria-hidden="true" />
                        <span className="sm:sr-only">Remove</span>
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        )}

        {validationMessages.length > 0 && (
          <ul className="mt-3 space-y-1" aria-label="Checks before publishing">
            {validationMessages.map((message) => (
              <li key={message} className="flex items-start gap-1.5 text-sm text-ink">
                <Info className="size-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                <span>
                  <span className="font-medium">Needs attention: </span>
                  {message}
                </span>
              </li>
            ))}
          </ul>
        )}

        {!isReadOnly && showSaveCaptions && (
          <button
            type="button"
            onClick={saveCaptions}
            disabled={busy || !captionsDirty || anyOver}
            className="mt-4 inline-flex items-center gap-2 min-h-[44px] px-4 py-2 border border-ink text-sm font-medium transition-colors hover:bg-ink hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {busy ? "Saving..." : `Save ${savedText}`}
          </button>
        )}
      </section>

      {/* Campaign pool */}
      {!isReadOnly && (
        <section aria-labelledby={`${uid}-pool-heading`}>
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <h4
              id={`${uid}-pool-heading`}
              className="text-xs font-mono uppercase tracking-widest text-graphite"
            >
              Campaign images
            </h4>
            <div>
              <input
                ref={fileInputRef}
                id={`${uid}-upload`}
                type="file"
                accept={ACCEPTED_TYPES}
                multiple
                className="sr-only"
                onChange={(e) => handleFiles(e.target.files)}
                disabled={uploadMutation.isPending}
              />
              <label
                htmlFor={`${uid}-upload`}
                className={cn(
                  iconButton,
                  "cursor-pointer focus-within:ring-2 focus-within:ring-ink focus-within:ring-offset-2",
                  uploadMutation.isPending && "opacity-40 cursor-not-allowed",
                )}
              >
                <ImagePlus className="size-4" aria-hidden="true" />
                {uploadMutation.isPending ? "Uploading..." : "Upload images"}
              </label>
            </div>
          </div>
          <p className="text-xs text-graphite mb-3">PNG, JPG, or WEBP, under 5 MB each.</p>

          {isPoolLoading ? (
            <p role="status" className="text-sm text-graphite">Loading campaign images.</p>
          ) : isPoolError ? (
            <p role="status" className="text-sm text-graphite">Campaign images could not load.</p>
          ) : pool.length === 0 ? (
            <p className="text-sm text-graphite">No campaign images yet. Upload images to start.</p>
          ) : (
            <ul className="grid grid-cols-2 sm:grid-cols-3 gap-3" aria-label="Campaign images">
              {pool.map((item, index) => {
                const inPost = refs.includes(item.id);
                const label = item.alt || `Campaign image ${index + 1}`;
                return (
                  <li key={item.id} className="border border-border bg-white p-2 flex flex-col gap-2">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={item.url} alt={label} className="w-full aspect-square object-cover" />
                    <p className="text-[11px] font-mono text-graphite">
                      {inPost ? `In this post as ${noun} ${refs.indexOf(item.id) + 1}` : "Not in this post"}
                    </p>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        data-media-id={item.id}
                        data-media-action="add"
                        onClick={() => add(item)}
                        disabled={busy || inPost || atMax}
                        aria-label={`Add ${label} to the post`}
                        className={cn(iconButton, "flex-1")}
                      >
                        <Plus className="size-4" aria-hidden="true" />
                        <span>Add</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => setPendingDelete(item)}
                        disabled={busy || deleteMutation.isPending}
                        aria-label={`Delete ${label} from the campaign`}
                        className={iconButton}
                      >
                        <Trash2 className="size-4" aria-hidden="true" />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      {/* Campaign videos (Story 29.10): ready videos can join a mixed carousel.
          Uploading and removing videos stays in the campaign video panel. */}
      {!isReadOnly && mixed && (
        <section aria-labelledby={`${uid}-video-pool-heading`} data-testid="media-video-pool">
          <h4
            id={`${uid}-video-pool-heading`}
            className="text-xs font-mono uppercase tracking-widest text-graphite mb-2"
          >
            Campaign videos
          </h4>
          {isVideosLoading ? (
            <p role="status" className="text-sm text-graphite">Loading campaign videos.</p>
          ) : isVideosError ? (
            <p role="status" className="text-sm text-graphite">Campaign videos could not load.</p>
          ) : readyVideos.length === 0 ? (
            <p className="text-sm text-graphite">
              No ready campaign videos. Upload a video in the campaign video panel to add it here.
            </p>
          ) : (
            <ul className="space-y-3" aria-label="Campaign videos">
              {readyVideos.map((video) => {
                const inPost = refs.includes(video.id);
                const label = video.filename || "Campaign video";
                return (
                  <li
                    key={video.id}
                    className="border border-border bg-white p-3 flex flex-col sm:flex-row sm:items-start gap-3"
                  >
                    <div className="flex-1 min-w-0 space-y-1">
                      <span className="flex items-center gap-1.5 text-sm font-medium text-ink break-all">
                        <Film className="size-4 shrink-0" aria-hidden="true" />
                        {label}
                      </span>
                      {videoFacts(video) && (
                        <span className="block text-xs font-mono text-graphite">{videoFacts(video)}</span>
                      )}
                      <FitLine fit={fitFor(video, platform, formatState.post_format)} formatLabel={formatName} />
                      <p className="text-[11px] font-mono text-graphite">
                        {inPost ? `In this post as item ${refs.indexOf(video.id) + 1}` : "Not in this post"}
                      </p>
                    </div>
                    <button
                      type="button"
                      data-media-id={video.id}
                      data-media-action="add"
                      onClick={() => add(video)}
                      disabled={busy || inPost || atMax}
                      aria-label={`Add ${label} to the post`}
                      className={cn(iconButton, "shrink-0")}
                    >
                      <Plus className="size-4" aria-hidden="true" />
                      <span>Add</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      <ConfirmModal
        isOpen={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        onConfirm={confirmDelete}
        title="Delete image from campaign"
        description="This removes the image from the campaign and from every post that has not been published. Published posts keep their images."
        confirmLabel="Delete image"
        confirmVariant="danger"
        isLoading={deleteMutation.isPending}
      />
    </div>
  );
}
