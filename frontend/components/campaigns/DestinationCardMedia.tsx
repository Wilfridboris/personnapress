"use client";

import { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import { ArrowDown, ArrowUp, ImagePlus, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { MediaPickerDialog } from "@/components/campaigns/MediaPickerDialog";
import { FitLine, fitFor } from "@/components/campaigns/videoFit";
import { APIError } from "@/lib/api";
import { useCampaignMediaItems, useSetMediaSelection } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { IMAGE_ACCEPT, useMediaTrayUploads } from "@/hooks/useMediaTrayUploads";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { countChars } from "@/lib/platformLimits";
import { savedSlides, selectionItems, type FieldErrors } from "@/lib/postDrafts";
import {
  acceptedKinds,
  isSingleItem,
  moveItem,
  pickItems,
  pickReason,
  publishesAltText,
  toggleChoice,
} from "@/lib/mediaPick";
import { isExpired } from "@/lib/videoAssets";
import type { CampaignPostFormatState, CampaignStatus, ReelContent } from "@/lib/types";

/**
 * Told when a card's media save (picker, Move, Remove from post) answered,
 * with the Campaign status the server returned (s24): an Approved Campaign
 * whose post media changed goes back to review. The posts list provides it.
 */
export const PostMediaSavedContext = createContext<
  ((platform: string, campaignStatus: CampaignStatus | null) => void) | null
>(null);

export interface DestinationCardMediaProps {
  campaignId: string;
  platformName: string;
  state: CampaignPostFormatState;
  /** Unsaved alt text by media id; autosaved with the post (s22). */
  slides: Record<string, string>;
  onSlideChange: (id: string, value: string) => void;
  errors?: FieldErrors;
  /** Told whether an upload from this card's picker is a video still waiting to be ready. */
  onVideoWaitingChange?: (waiting: boolean) => void;
}

type FocusTarget = { id: string | null; action: "earlier" | "later" | "remove" } | null;

/**
 * Kit 6.3 card media (s21): the post's items in order as small thumbs, each
 * with "Move earlier", "Move later" (multi-item formats) and "Remove from
 * post", saved at once through the media PUT. "Choose from media" opens the
 * picker. Alt text stays for the formats that publish it.
 */
export function DestinationCardMedia({
  campaignId,
  platformName,
  state,
  slides,
  onSlideChange,
  errors = {},
  onVideoWaitingChange,
}: DestinationCardMediaProps) {
  const uid = useId();
  const { platform, post_format: format } = state;
  const limits = state.media_limits ?? null;
  const refs = state.media_refs ?? [];
  const single = isSingleItem(format, limits);
  const formatName = FORMAT_LABELS[format] ?? format;
  const altText = publishesAltText(platform, format);
  const saved = savedSlides(state);

  const imagesQuery = useCampaignMediaItems(campaignId);
  const videosQuery = useCampaignVideos(campaignId);
  const videos = videosQuery.data?.items ?? [];
  const items = pickItems(imagesQuery.data?.items ?? [], videos, (v) => isExpired(v));
  const byId = new Map(items.map((item) => [item.id, item]));
  const selection = useSetMediaSelection(campaignId);
  const onMediaSaved = useContext(PostMediaSavedContext);
  const busy = selection.isPending;

  const [error, setError] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const focusRef = useRef<FocusTarget>(null);
  const [waiting, setWaiting] = useState<string[]>([]);
  // Uploads finished after Cancel are left in Media, never added to the post.
  // Save keeps them: an upload started then saved joins the post once ready.
  const keepUploadsRef = useRef(true);

  // "Upload new" goes through the Media tray's upload path, so the item lands in Media.
  const uploads = useMediaTrayUploads({
    campaignId,
    hasArticle: false,
    featuredUrl: null,
    featuredPending: true,
    videoLimits: videosQuery.data?.upload_limits,
    videoFormats: videosQuery.data?.formats ?? [],
    videos,
    onFeaturedChange: () => undefined,
    announce: setAnnouncement,
    // Finished uploads wait until Media lists them as ready, then they are chosen.
    onUploaded: (id) => {
      if (!keepUploadsRef.current) return;
      setWaiting((list) => (list.includes(id) ? list : [...list, id]));
    },
  });
  const isReady = (id: string) => {
    const item = byId.get(id);
    return !!item && (item.kind === "image" || item.video?.status === "ready");
  };
  const readyIds = waiting.filter(isReady);
  if (open && readyIds.length > 0) {
    setWaiting((list) => list.filter((id) => !readyIds.includes(id)));
    // Each ready upload is chosen only when it can go in the post.
    setChosen((list) =>
      readyIds.reduce((ids, id) => {
        const item = byId.get(id);
        if (!item || ids.includes(id)) return ids;
        const reason = pickReason(
          { platform, format, limits, selectedCount: ids.length },
          { kind: item.kind, video: item.video, selected: false },
        );
        return reason ? ids : toggleChoice(ids, id, single);
      }, list),
    );
  }

  function save(ids: string[], message: string, focus: FocusTarget = null, shareToFeed?: boolean) {
    setError(null);
    focusRef.current = focus;
    selection.mutate(
      { platform, items: selectionItems(state, ids), shareToFeed },
      {
        onSuccess: (saved) => {
          setAnnouncement(message);
          onMediaSaved?.(platform, saved?.campaign_status ?? null);
        },
        onError: (err) => {
          focusRef.current = null;
          setError(err instanceof APIError ? err.message : "The media could not be saved. Try again.");
        },
      },
    );
  }

  // An upload that became ready after the picker closed is added to the post here.
  const closedReadyKey = open ? "" : readyIds.join(",");
  useEffect(() => {
    if (!closedReadyKey || busy) return;
    const ids = closedReadyKey.split(",");
    let next = refs;
    for (const id of ids) {
      // A single-item post never has its item swapped without the user.
      if (single && next.length > 0) break;
      const item = byId.get(id);
      const reason = item ? pickReason({ platform, format, limits, selectedCount: next.length }, { kind: item.kind, video: item.video, selected: false }) : "gone";
      if (!reason) next = toggleChoice(next, id, single);
    }
    setWaiting((list) => list.filter((id) => !ids.includes(id))); // eslint-disable-line react-hooks/set-state-in-effect
    if (next !== refs) save(next, "The new media is in the post.");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [closedReadyKey, busy]);

  // Keep keyboard focus on the moved item's button once the save settles.
  const listRef = useRef<HTMLOListElement>(null);
  const refsKey = refs.join(",");
  useEffect(() => {
    const target = focusRef.current;
    if (!target || busy) return;
    focusRef.current = null;
    const root = listRef.current;
    const find = (action: string) =>
      root?.querySelector<HTMLButtonElement>(`[data-media-id="${target.id}"][data-media-action="${action}"]`);
    const el = find(target.action);
    const usable = el && el.getAttribute("aria-disabled") !== "true" && !el.disabled ? el : find("remove");
    (usable ?? document.getElementById(`${uid}-choose`))?.focus();
  }, [refsKey, busy, uid]);

  const kinds = acceptedKinds(platform, format);
  const videoAccept = videosQuery.data?.upload_limits
    ? [...videosQuery.data.upload_limits.mime_types, ...videosQuery.data.upload_limits.extensions]
    : ["video/mp4", "video/quicktime", ".mp4", ".mov"];
  const accept = [...(kinds.includes("image") ? IMAGE_ACCEPT : []), ...(kinds.includes("video") ? videoAccept : [])].join(",");
  const content = (state.content ?? {}) as Partial<ReelContent>;
  const feedChoice = platform === "instagram" && format === "reel" && "share_to_feed" in content;

  function openPicker() {
    keepUploadsRef.current = true;
    setChosen(refs);
    setDialogError(null);
    setOpen(true);
  }

  function savePicker() {
    setDialogError(null);
    selection.mutate(
      { platform, items: selectionItems(state, chosen) },
      {
        onSuccess: () => {
          setOpen(false);
          setAnnouncement(`${chosen.length} chosen for the ${platformName} ${formatName}.`);
        },
        onError: (err) => setDialogError(err instanceof APIError ? err.message : "The media could not be saved. Try again."),
      },
    );
  }

  function cancelPicker() {
    keepUploadsRef.current = false;
    setWaiting([]);
    setOpen(false);
  }

  // A video upload still on its way locks the format (kit 6.3).
  const videoWaiting =
    uploads.uploads.some((u) => u.kind === "video" && u.state !== "failed") ||
    waiting.some((id) => byId.get(id)?.kind !== "image");
  const reportRef = useRef(onVideoWaitingChange);
  useEffect(() => {
    reportRef.current = onVideoWaitingChange;
  });
  useEffect(() => {
    reportRef.current?.(videoWaiting);
  }, [videoWaiting]);
  useEffect(() => () => reportRef.current?.(false), []);

  return (
    <section aria-labelledby={`${uid}-heading`} className="space-y-3">
      <p className="sr-only" role="status" aria-live="polite">{announcement}</p>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 id={`${uid}-heading`} className="text-label text-graphite">Media</h4>
        <Button id={`${uid}-choose`} variant="secondary" size="sm" iconStart={ImagePlus} onClick={openPicker}>
          Choose from media
        </Button>
      </div>
      {altText && limits?.slide_caption_hint ? <p className="text-xs text-graphite">{limits.slide_caption_hint}</p> : null}

      {refs.length === 0 ? (
        <p className="text-sm text-graphite">No media chosen for this {formatName} yet.</p>
      ) : (
        <ol ref={listRef} className="space-y-3" aria-label={`Media in the ${platformName} ${formatName}, in order`}>
          {refs.map((id, index) => {
            const item = byId.get(id);
            const position = index + 1;
            const noun = item?.kind ?? "item";
            const slideId = `${uid}-alt-${id}`;
            const slideValue = slides[id] ?? saved[id] ?? "";
            const slideMax = limits?.slide_caption_max_chars ?? undefined;
            return (
              <li key={id} className="flex flex-col gap-3 border border-border bg-white p-3 sm:flex-row" data-selected-media={id}>
                <div className="flex min-w-0 flex-1 items-start gap-3">
                  <MediaThumb
                    kind={item?.kind ?? "image"}
                    src={item?.url}
                    alt={item?.alt}
                    index={position}
                    total={refs.length}
                    labelled
                    size="sm"
                    state={!item ? "failed" : item.video && item.video.status !== "ready" ? "processing" : "ready"}
                    durationSeconds={item?.durationSeconds ?? null}
                  />
                  <div className="min-w-0 flex-1 space-y-2">
                    <p className="break-all text-sm text-ink">
                      {item ? item.name : imagesQuery.isLoading || videosQuery.isLoading ? "Loading." : "This item is no longer in Media."}
                    </p>
                    {item?.video ? <FitLine fit={fitFor(item.video, platform, format)} formatLabel={formatName} /> : null}
                    {altText && item?.kind === "image" ? (
                      <Field
                        id={slideId}
                        label={`Alt text for image ${position}`}
                        error={errors[`slide-${id}`]}
                        counter={slideMax ? { value: countChars(platform, slideValue), max: slideMax } : undefined}
                      >
                        <input
                          id={slideId}
                          type="text"
                          value={slideValue}
                          onChange={(e) => onSlideChange(id, e.target.value)}
                          className="w-full min-h-11 bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink"
                        />
                      </Field>
                    ) : null}
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 sm:flex-col">
                  {!single ? (
                    <>
                      <Button
                        variant="secondary"
                        size="sm"
                        iconStart={ArrowUp}
                        data-media-id={id}
                        data-media-action="earlier"
                        disabled={busy || index === 0}
                        onClick={() => save(moveItem(refs, index, -1), `Moved to place ${position - 1} of ${refs.length}.`, { id, action: "earlier" })}
                      >
                        Move earlier<span className="sr-only">{`: ${noun} ${position}`}</span>
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        iconStart={ArrowDown}
                        data-media-id={id}
                        data-media-action="later"
                        disabled={busy || index === refs.length - 1}
                        onClick={() => save(moveItem(refs, index, 1), `Moved to place ${position + 1} of ${refs.length}.`, { id, action: "later" })}
                      >
                        Move later<span className="sr-only">{`: ${noun} ${position}`}</span>
                      </Button>
                    </>
                  ) : null}
                  <Button
                    variant="quiet"
                    size="sm"
                    iconStart={X}
                    data-media-id={id}
                    data-media-action="remove"
                    disabled={busy}
                    onClick={() => {
                      const neighbour = refs[index + 1] ?? refs[index - 1] ?? null;
                      save(refs.filter((r) => r !== id), "Removed from the post.", { id: neighbour, action: "remove" });
                    }}
                  >
                    Remove from post<span className="sr-only">{`: ${noun} ${position}`}</span>
                  </Button>
                </div>
              </li>
            );
          })}
        </ol>
      )}

      {feedChoice ? (
        <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            checked={content.share_to_feed !== false}
            disabled={busy}
            onChange={(e) => save(refs, e.target.checked ? "The Reel also shows in the feed." : "The Reel shows in Reels only.", null, e.target.checked)}
            className="size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          />
          Also show in the feed
        </label>
      ) : null}

      {error ? <InlineAlert tone="danger">{error}</InlineAlert> : null}

      <MediaPickerDialog
        isOpen={open}
        onClose={cancelPicker}
        platform={platform}
        platformName={platformName}
        format={format}
        limits={limits}
        items={items}
        chosen={chosen}
        onToggle={(id) => setChosen((list) => toggleChoice(list, id, single))}
        uploads={uploads.uploads}
        accept={accept}
        onUpload={uploads.addFiles}
        loading={imagesQuery.isLoading || videosQuery.isLoading}
        saving={busy && open}
        error={dialogError}
        onSave={savePicker}
      />
    </section>
  );
}
