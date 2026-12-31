"use client";

import { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import { notifyManager, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ImagePlus, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { MediaPickerDialog } from "@/components/campaigns/MediaPickerDialog";
import { TrialReelControl } from "@/components/campaigns/TrialReelControl";
import { VideoCoverControl } from "@/components/campaigns/VideoCoverControl";
import { FitLine, fitFor } from "@/components/campaigns/videoFit";
import { APIError } from "@/lib/api";
import { useCampaignMediaItems, useSetMediaSelection } from "@/hooks/useCampaignMedia";
import { readPostFormats } from "@/hooks/useCampaignPostFormats";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { IMAGE_ACCEPT, useMediaTrayUploads } from "@/hooks/useMediaTrayUploads";
import { FORMAT_LABELS } from "@/lib/formatHint";
import { joinNames } from "@/lib/mediaTray";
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
import { refusedOnPost } from "@/lib/shortPost";
import { useUIStore } from "@/lib/stores/useUIStore";
import { isExpired, isRemovedVideo, videoDeletedLine, videoThumbState } from "@/lib/videoAssets";
import {
  COVER_REMOVED,
  CoverError,
  POSTS_NOT_READ,
  POST_OTHER_FORMAT,
  POST_OTHER_VIDEO,
  coverSource,
  lostCover,
} from "@/lib/videoCover";
import type { CampaignPostFormatState, CampaignStatus, ReelContent, TrialReelChoice } from "@/lib/types";

/**
 * Told when a card's media save (picker, Move, Remove from post) answered,
 * with the Campaign status the server returned (s24): an Approved Campaign
 * whose post media changed goes back to review. The posts list provides it.
 * `coverPosts` is how many posts one cover save changed, when more than one.
 */
export const PostMediaSavedContext = createContext<
  ((platform: string, campaignStatus: CampaignStatus | null, coverPosts?: number) => void) | null
>(null);

/** On a video that was deleted after it was posted, after the day it was deleted. */
export const CHOOSE_ANOTHER_VIDEO = "Press Choose from media to upload it again or pick another video.";
/** The card's alert above asks whether the post is live. */
export const MEDIA_WAITS_FOR_ANSWER = "This post may already be live. Its media can change once you have answered above.";

export interface DestinationCardMediaProps {
  campaignId: string;
  platformName: string;
  state: CampaignPostFormatState;
  /** Unsaved alt text by media id; autosaved with the post (s22). */
  slides: Record<string, string>;
  onSlideChange: (id: string, value: string) => void;
  errors?: FieldErrors;
  /** Nobody knows whether the post went out: its media only shows, until the person answers (Story 36-9). */
  resultUnknown?: boolean;
  /** Told whether an upload from this card's picker is a video still waiting to be ready. */
  onVideoWaitingChange?: (waiting: boolean) => void;
}

/** The choices of a video post that save with its media; only those given are sent. */
interface VideoChoices {
  shareToFeed?: boolean;
  /** Null removes the cover, the image and its frame. */
  coverMediaId?: null;
  trial?: TrialReelChoice | null;
}

type FocusTarget = { id: string | null; action: "earlier" | "later" | "remove" } | null;

/**
 * Kit 6.3 card media (s21): the post's items in order as small thumbs, each
 * with "Move earlier", "Move later" (multi-item formats) and "Remove from
 * post", saved at once through the media PUT. "Choose from media" opens the
 * picker. Alt text stays for the formats that publish it. A video post that
 * takes them also gets its cover and its Trial Reel choice (Story 36-8b).
 */
export function DestinationCardMedia({
  campaignId,
  platformName,
  state,
  slides,
  onSlideChange,
  errors = {},
  resultUnknown = false,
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
  const queryClient = useQueryClient();
  const addToast = useUIStore((s) => s.addToast);
  /** A choice of the video post on its way: first the post is read fresh, then it saves. */
  const [savingChoices, setSavingChoices] = useState<VideoChoices | null>(null);
  const busy = selection.isPending || savingChoices !== null;

  const [error, setError] = useState<string | null>(null);
  // The save took the cover away, because it belonged to another video.
  const [coverRemoved, setCoverRemoved] = useState(false);
  // The video the open cover dialog is about. A post that gets another video closes it.
  const [coverFor, setCoverFor] = useState<string | null>(null);
  if (coverFor && coverFor !== refs[0]) {
    setCoverFor(null);
    if (refs[0]) setError(POST_OTHER_VIDEO);
  }
  // Both show inside a long card: on a phone they would sit behind the publish bar.
  const errorRef = useRef<HTMLDivElement>(null);
  const removedRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [error]);
  useEffect(() => {
    if (coverRemoved) removedRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [coverRemoved]);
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

  /** The ids without videos that were deleted after they were posted: the server refuses those. */
  const withoutDeleted = (ids: string[]) => ids.filter((id) => !isRemovedVideo(byId.get(id)?.video));

  function save(ids: string[], message: string, focus: FocusTarget = null) {
    setError(null);
    setCoverRemoved(false);
    focusRef.current = focus;
    selection.mutate(
      { platform, items: selectionItems(state, ids) },
      {
        onSuccess: (saved) => {
          setAnnouncement(message);
          setCoverRemoved(lostCover(state, saved));
          onMediaSaved?.(platform, saved?.campaign_status ?? null);
        },
        onError: (err) => {
          focusRef.current = null;
          setError(err instanceof APIError ? err.message : "The media could not be saved. Try again.");
        },
      },
    );
  }

  /**
   * Saves a choice of the video post (its cover, its trial, the feed) on the
   * post as the server has it now, so an old tab never puts an earlier video back.
   */
  async function saveChoices(message: string, choices: VideoChoices) {
    if (busy) return;
    setError(null);
    setCoverRemoved(false);
    setSavingChoices(choices);
    try {
      const posts = await readPostFormats(queryClient, campaignId).then(
        (fresh) => fresh.posts,
        () => {
          throw new CoverError(POSTS_NOT_READ);
        },
      );
      const now = posts.find((post) => post.platform === platform);
      if (!now || now.post_format !== format) throw new CoverError(POST_OTHER_FORMAT);
      if ("coverMediaId" in choices && now.media_refs?.[0] !== refs[0]) throw new CoverError(POST_OTHER_VIDEO);
      const saved = await selection.mutateAsync({ platform, items: selectionItems(now), ...choices });
      setAnnouncement(message);
      onMediaSaved?.(platform, saved?.campaign_status ?? null);
    } catch (err) {
      setError(
        err instanceof APIError || err instanceof CoverError ? err.message : "The media could not be saved. Try again.",
      );
    } finally {
      // After the saved post reached the card, so the earlier choice never shows in between.
      notifyManager.schedule(() => setSavingChoices(null));
    }
  }

  // An upload that became ready after the picker closed is added to the post here.
  const closedReadyKey = open ? "" : readyIds.join(",");
  useEffect(() => {
    if (!closedReadyKey || busy || resultUnknown) return;
    const ids = closedReadyKey.split(",");
    // The new upload takes the place of a deleted video, which no save may hold.
    const kept = withoutDeleted(refs);
    let next = kept;
    for (const id of ids) {
      // A single-item post never has its item swapped without the user.
      if (single && next.length > 0) break;
      const item = byId.get(id);
      const reason = item ? pickReason({ platform, format, limits, selectedCount: next.length }, { kind: item.kind, video: item.video, selected: false }) : "gone";
      if (!reason) next = toggleChoice(next, id, single);
    }
    setWaiting((list) => list.filter((id) => !ids.includes(id))); // eslint-disable-line react-hooks/set-state-in-effect
    if (next !== kept) save(next, "The new media is in the post.");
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
  const instagramReel = platform === "instagram" && format === "reel";
  // The choice shows at once while it saves, and goes back when the save fails.
  const savingTrial = savingChoices?.trial;
  const trial = savingTrial !== undefined ? savingTrial : (state.trial ?? null);
  // An API from before Trial Reels does not name the field. Without a video there is nothing to try out.
  // A deleted video cannot go out: the server refuses its choices until another one is chosen.
  const videoDeleted = isRemovedVideo(videos.find((v) => v.id === refs[0]));
  const trialChoice = instagramReel && "trial" in state && refs.length > 0 && !videoDeleted;
  // A trial never shows in the feed at first, so the question goes away with it.
  const feedChoice = instagramReel && "share_to_feed" in content && trial === null && !videoDeleted;
  const coverVideo = state.takes_cover ? videos.find((v) => v.id === refs[0] && v.status === "ready") : undefined;
  // Without the video list a cover that is set can still be seen and removed.
  const coverShows = !!coverVideo || (!!state.takes_cover && !videosQuery.isLoading && !videoDeleted && coverSource(state) !== null);
  const coverImage = state.cover_media_id ? byId.get(state.cover_media_id) : undefined;

  function openPicker() {
    keepUploadsRef.current = true;
    setChosen(withoutDeleted(refs));
    setDialogError(null);
    setOpen(true);
  }

  function savePicker() {
    setDialogError(null);
    setCoverRemoved(false);
    selection.mutate(
      { platform, items: selectionItems(state, chosen) },
      {
        onSuccess: (saved) => {
          setOpen(false);
          setError(null);
          setCoverRemoved(lostCover(state, saved));
          setAnnouncement(`${chosen.length} chosen for the ${platformName} ${formatName}.`);
          onMediaSaved?.(platform, saved?.campaign_status ?? null);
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
        {resultUnknown ? null : (
          <Button id={`${uid}-choose`} variant="secondary" size="sm" iconStart={ImagePlus} onClick={openPicker}>
            Choose from media
          </Button>
        )}
      </div>
      {resultUnknown ? <p className="text-sm text-graphite">{MEDIA_WAITS_FOR_ANSWER}</p> : null}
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
                    state={!item ? "failed" : item.video ? videoThumbState(item.video.status) : "ready"}
                    durationSeconds={item?.durationSeconds ?? null}
                  />
                  <div className="min-w-0 flex-1 space-y-2">
                    <p className="break-all text-sm text-ink">
                      {item ? item.name : imagesQuery.isLoading || videosQuery.isLoading ? "Loading." : "This item is no longer in Media."}
                    </p>
                    {item?.video && isRemovedVideo(item.video) ? (
                      <p className="text-xs text-ink">
                        {videoDeletedLine(item.video.removed_at)}
                        {resultUnknown ? null : ` ${CHOOSE_ANOTHER_VIDEO}`}
                      </p>
                    ) : item?.video && !refusedOnPost(state) ? (
                      <FitLine fit={fitFor(item.video, platform, format)} formatLabel={formatName} />
                    ) : null}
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
                {resultUnknown ? null : (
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
                )}
              </li>
            );
          })}
        </ol>
      )}

      {coverRemoved ? (
        <div ref={removedRef}>
          <InlineAlert tone="info" live>
            {COVER_REMOVED}
          </InlineAlert>
        </div>
      ) : null}

      {coverShows && !resultUnknown ? (
        <VideoCoverControl
          campaignId={campaignId}
          platformName={platformName}
          state={state}
          video={coverVideo ?? null}
          coverUrl={coverImage?.url ?? null}
          coverName={coverImage?.alt}
          busy={busy}
          open={coverFor !== null}
          onOpen={() => setCoverFor(refs[0] ?? null)}
          onClose={() => setCoverFor(null)}
          onRemove={() => void saveChoices("Cover removed.", { coverMediaId: null })}
          onSaved={(names) => {
            setCoverFor(null);
            if (names.length > 1) addToast(`Cover saved on ${joinNames(names)}.`, "success");
            else setAnnouncement("Cover saved.");
          }}
          onPostsSaved={(platforms, status) => {
            setError(null);
            setCoverRemoved(false);
            onMediaSaved?.(platforms[0], status, platforms.length > 1 ? platforms.length : undefined);
          }}
        />
      ) : null}

      {trialChoice && !resultUnknown ? (
        <TrialReelControl
          value={trial}
          busy={busy}
          onChange={(next) =>
            void saveChoices(next ? "Saved as a Trial Reel." : "Trial Reel is off.", { trial: next })
          }
        />
      ) : null}

      {feedChoice && !resultUnknown ? (
        <label className="flex min-h-11 cursor-pointer items-center gap-3 text-sm text-ink">
          <input
            type="checkbox"
            checked={content.share_to_feed !== false}
            disabled={busy}
            onChange={(e) =>
              void saveChoices(e.target.checked ? "The Reel also shows in the feed." : "The Reel shows in Reels only.", {
                shareToFeed: e.target.checked,
              })
            }
            className="size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          />
          Also show in the feed
        </label>
      ) : null}

      {error ? (
        <div ref={errorRef}>
          <InlineAlert tone="danger">{error}</InlineAlert>
        </div>
      ) : null}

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
