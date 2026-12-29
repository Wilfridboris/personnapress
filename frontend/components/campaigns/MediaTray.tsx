"use client";

import { useCallback, useEffect, useId, useRef, useState, type DragEvent } from "react";
import { APIError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { MediaTrayHeader } from "@/components/campaigns/MediaTrayHeader";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { MediaThumb } from "@/components/ui/MediaThumb";
import { Skeleton, SkeletonGroup } from "@/components/ui/Skeleton";
import { useCampaignMediaItems } from "@/hooks/useCampaignMedia";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { useHydrated } from "@/hooks/useHydrated";
import { useSubscription } from "@/hooks/useSubscription";
import { IMAGE_ACCEPT, useMediaTrayUploads } from "@/hooks/useMediaTrayUploads";
import { useMediaTrayActions } from "@/hooks/useMediaTrayActions";
import { VIDEO_KEPT_NOTICE, formatBytes } from "@/lib/videoAssets";
import { videoDownloadUrl } from "@/lib/videoDownload";
import { isUnlimited } from "@/lib/plans/limits";
import { CHOOSE_PLAN_HREF } from "@/lib/plans/links";
import { buildTrayItems, heldByPublishedPost, usesOf, type TrayItem } from "@/lib/mediaTray";
import { MediaTrayItem, type TrayAction } from "@/components/campaigns/MediaTrayItemMenu";
import { AltTextDialog, RemoveMediaDialog } from "@/components/campaigns/MediaTrayDialogs";
import type { CampaignStatus } from "@/lib/types";

/** Per-Campaign cap on image generations (backend services/image.py). */
export const CAMPAIGN_IMAGE_GENERATIONS = 3;
export const NO_MONTHLY_GENERATIONS = "No image generations left this month.";
export const NO_CAMPAIGN_GENERATIONS = "This Campaign has used its 3 image generations.";
export const STILL_WRITING = "The Campaign is still being written. Generate an image once it is done.";
export const EMPTY_TRAY = "No media yet. Add images or a video, or generate an image.";
export const POSTS_NOT_LOADED = "Posts did not load. Refresh the page to try again.";
export const POSTS_LOADING = "Posts are still loading.";
export const GENERATIONS_USED = "You have used this billing cycle's image generations.";
export const GENERATION_FAILED = "Image generation failed. The article and posts are complete.";
/** The rights sentence from the earlier video panel (Story 29.2). */
export const VIDEO_RIGHTS =
  "Use only music and sound you have the rights to. Platforms can mute or remove a video with sound you do not own.";

const ITEM_MIN_PX = 112;
const GAP_PX = 12;
const ANNOUNCE_KEEP_MS = 7000;

export interface MediaTrayProps {
  campaignId: string;
  /** The Campaign has an article: a first added image becomes featured. */
  hasArticle: boolean;
  featuredUrl: string | null;
  featuredAlt: string | null;
  onFeaturedChange: (url: string, alt: string | null) => void;
  imageRegenCount: number;
  /**
   * The media cannot change now (publishing, published or rejected): no add, generate, replace, remove, make featured or drop.
   */
  readOnly: boolean;
  /** Alt text can change; false while publishing. Defaults to true. */
  altEditable?: boolean;
  /** Publish platforms shown on the page; their feed posts use the featured image. */
  includedPlatforms?: readonly string[];
  /** Writing is running and the featured image may still arrive. */
  isGenerating?: boolean;
  jobErrorDetails?: string | null;
  /**
   * A tray change the posts may use was saved (s24): alt text, remove, make
   * featured or generate. It carries the Campaign status the server returned,
   * or null when the answer had none, so the page reads it.
   */
  onCampaignChanged?: (campaignStatus: CampaignStatus | null) => void;
}

/**
 * Polite announcements that are never lost: each message is a new node in
 * the live region (additions are read), so a repeated message is read again
 * and two quick messages are both read. Old ones leave after a while.
 */
function useAnnouncer() {
  const [messages, setMessages] = useState<{ id: number; text: string }[]>([]);
  const seq = useRef(0);
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>());
  useEffect(() => {
    const set = timers.current;
    return () => set.forEach(clearTimeout);
  }, []);
  const announce = useCallback((text: string) => {
    seq.current += 1;
    const id = seq.current;
    setMessages((list) => [...list.slice(-4), { id, text }]);
    const timer = setTimeout(() => {
      timers.current.delete(timer);
      setMessages((list) => list.filter((m) => m.id !== id));
    }, ANNOUNCE_KEEP_MS);
    timers.current.add(timer);
  }, []);
  return { messages, announce };
}

/**
 * The Campaign's Media tray (kit 6.2): every image and video in one sunken
 * band, the featured image first with its highlighter tab, each with the
 * posts that use it and a menu of actions (Stories 34-18 and 34-19).
 */
export function MediaTray({
  campaignId,
  hasArticle,
  featuredUrl,
  featuredAlt,
  onFeaturedChange,
  imageRegenCount,
  readOnly,
  altEditable = true,
  includedPlatforms,
  isGenerating = false,
  jobErrorDetails = null,
  onCampaignChanged,
}: MediaTrayProps) {
  const headingId = useId();
  const { messages, announce } = useAnnouncer();

  const { data: imageData, isLoading: imagesLoading } = useCampaignMediaItems(campaignId);
  const {
    data: videoData,
    isLoading: videosLoading,
    isError: videosError,
    refetch: refetchVideos,
    isRefetching: videosRefetching,
  } = useCampaignVideos(campaignId);
  const { data: legsData, isSuccess: legsLoaded, isError: legsError } = useCampaignPostFormats(campaignId);
  // The browser can have the subscription before the page hydrates; the server never has it.
  const hydrated = useHydrated();
  const { data: loadedSubscription } = useSubscription();
  const subscription = hydrated ? loadedSubscription : undefined;
  const legs = legsData?.posts ?? [];
  const videos = videoData?.items ?? [];
  const videoLimits = videoData?.upload_limits;
  const videoFormats = videoData?.formats ?? [];

  const [regenCount, setRegenCount] = useState(imageRegenCount);
  const [regenFromProps, setRegenFromProps] = useState(imageRegenCount);
  if (regenFromProps !== imageRegenCount) {
    setRegenFromProps(imageRegenCount);
    setRegenCount(imageRegenCount);
  }

  // The featured image is still on its way while the Campaign is written.
  const generating = isGenerating && !featuredUrl && hasArticle;

  const uploads = useMediaTrayUploads({
    campaignId,
    hasArticle,
    featuredUrl,
    featuredPending: generating,
    videoLimits,
    videoFormats,
    videos,
    onFeaturedChange,
    announce,
    onCampaignChanged,
  });
  const actions = useMediaTrayActions({
    campaignId,
    onFeaturedChange,
    onRegenCount: setRegenCount,
    announce,
    onCampaignChanged,
  });

  const images = imageData?.items ?? [];
  const items = buildTrayItems({ images, videos, featuredUrl, featuredAlt, uploads: uploads.uploads });
  const problems = [...uploads.problems, ...(actions.notice ? [actions.notice] : [])];
  const usesFor = (item: TrayItem) => usesOf(item, legs, includedPlatforms ?? null);

  // Generation limits: writing, the monthly allowance, then the Campaign's own cap.
  const planTotal = subscription?.plan_limits.image_gens ?? null;
  const unlimited = planTotal !== null && isUnlimited(planTotal);
  const monthlyTotal = unlimited ? null : planTotal;
  const monthlyLeft =
    subscription && monthlyTotal !== null ? Math.max(0, monthlyTotal - subscription.image_gen_used) : null;
  const campaignLeft = Math.max(0, CAMPAIGN_IMAGE_GENERATIONS - regenCount);
  const generateBlocked = isGenerating
    ? STILL_WRITING
    : monthlyLeft === 0
      ? NO_MONTHLY_GENERATIONS
      : campaignLeft === 0
        ? NO_CAMPAIGN_GENERATIONS
        : undefined;

  // Replace and Remove wait for the posts that use the item.
  const postsBlocked = legsError ? POSTS_NOT_LOADED : legsLoaded ? undefined : POSTS_LOADING;
  const menuOptions = { readOnly, altEditable, postsBlocked };

  // Two rows, then "Show all {n}". A callback ref, so it measures the list
  // whenever it appears (an empty tray first renders no list).
  const [columns, setColumns] = useState(4);
  const [showAll, setShowAll] = useState(false);
  const observerRef = useRef<ResizeObserver | null>(null);
  const listRef = useCallback((list: HTMLUListElement | null) => {
    observerRef.current?.disconnect();
    observerRef.current = null;
    if (!list || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const width = entry.contentRect.width;
      if (width > 0) setColumns(Math.max(1, Math.floor((width + GAP_PX) / (ITEM_MIN_PX + GAP_PX))));
    });
    observer.observe(list);
    observerRef.current = observer;
  }, []);
  const limit = Math.max(1, columns * 2 - (generating ? 1 : 0));
  // Local uploads (in progress or failed) always show, so a new upload or
  // its Retry is never behind "Show all"; the rest fill the two rows.
  const localCount = items.filter((i) => i.local).length;
  let room = Math.max(0, limit - localCount);
  const shown = showAll
    ? items
    : items.filter((i) => {
        if (i.local) return true;
        if (room === 0) return false;
        room -= 1;
        return true;
      });

  // Place within each kind, for the menu names ("Options for video 1, ...").
  const kindIndex = new Map<string, number>();
  const kindSeen = { image: 0, video: 0 };
  for (const item of items) {
    kindSeen[item.kind] += 1;
    kindIndex.set(item.key, kindSeen[item.kind]);
  }

  // One file input for Add media, one for Replace (same kind as the item).
  const addInputRef = useRef<HTMLInputElement>(null);
  const replaceImageRef = useRef<HTMLInputElement>(null);
  const replaceVideoRef = useRef<HTMLInputElement>(null);
  const replaceTarget = useRef<TrayItem | null>(null);
  const videoAccept = videoLimits ? [...videoLimits.mime_types, ...videoLimits.extensions] : ["video/mp4", "video/quicktime", ".mp4", ".mov"];
  const [dragging, setDragging] = useState(false);

  const [altTarget, setAltTarget] = useState<TrayItem | null>(null);
  const [removeTarget, setRemoveTarget] = useState<TrayItem | null>(null);

  // After a Remove, focus moves to the next item's menu, else the previous
  // one's, else the heading, once the removed item leaves the list.
  const [focusAfter, setFocusAfter] = useState<{ removed: string; next: string | null; prev: string | null } | null>(
    null,
  );
  const itemKeys = items.map((i) => i.key).join("|");
  useEffect(() => {
    if (!focusAfter || itemKeys.split("|").includes(focusAfter.removed)) return;
    const menuButton = (key: string | null) =>
      key
        ? document.querySelector<HTMLElement>(`[data-tray-item="${CSS.escape(key)}"] button[aria-haspopup="menu"]`)
        : null;
    const target = menuButton(focusAfter.next) ?? menuButton(focusAfter.prev) ?? document.getElementById(headingId);
    target?.focus();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- a one-shot request, done
    setFocusAfter(null);
  }, [focusAfter, itemKeys, headingId]);

  function neighbours(item: TrayItem) {
    const at = shown.findIndex((i) => i.key === item.key);
    return { next: shown[at + 1]?.key ?? null, prev: at > 0 ? shown[at - 1].key : null };
  }

  function handleAction(item: TrayItem, action: TrayAction) {
    switch (action) {
      case "feature":
        actions.makeFeatured.mutate(item);
        return;
      case "alt":
        actions.saveAlt.reset();
        setAltTarget(item);
        return;
      case "download": {
        const href = videoDownloadUrl(item);
        // Storage answers with the file itself, so no page opens.
        if (href) window.open(href, "_blank", "noopener,noreferrer");
        return;
      }
      case "replace":
        // A ref, so a dismissed file picker never leaves a stale target: every Replace resets it.
        replaceTarget.current = item;
        (item.kind === "video" ? replaceVideoRef : replaceImageRef).current?.click();
        return;
      case "remove":
        if (item.local) {
          setFocusAfter({ removed: item.key, ...neighbours(item) });
          uploads.dismiss(item.key);
        } else {
          actions.remove.reset();
          setRemoveTarget(item);
        }
        return;
      case "retry":
        if (item.local) uploads.retry(item.key);
        else if (item.id) actions.check.mutate(item);
        return;
      case "cancel":
        uploads.cancel(item.key);
        return;
    }
  }

  function onDragOver(e: DragEvent<HTMLElement>) {
    // Always take the drop, so the browser never opens the file instead.
    e.preventDefault();
    if (readOnly) {
      if (e.dataTransfer) e.dataTransfer.dropEffect = "none";
      return;
    }
    setDragging(true);
  }

  function onDragLeave(e: DragEvent<HTMLElement>) {
    // Moving onto a child fires a leave on the tray: ignore it.
    const next = e.relatedTarget as Node | null;
    if (next && e.currentTarget.contains(next)) return;
    setDragging(false);
  }

  function onDrop(e: DragEvent<HTMLElement>) {
    e.preventDefault();
    setDragging(false);
    if (readOnly) return;
    const files = Array.from(e.dataTransfer?.files ?? []);
    if (files.length) uploads.addFiles(files);
  }

  const lowerDetails = (jobErrorDetails ?? "").toLowerCase();
  const generationSkipped = !featuredUrl && lowerDetails.includes("image generation skipped");
  const generationFailed = !featuredUrl && !generationSkipped && lowerDetails.includes("image generation failed");
  const count = items.length + (generating ? 1 : 0);
  const loading = imagesLoading || videosLoading;
  const videoGuidance =
    !readOnly && videoLimits && videoFormats.length > 0
      ? `Videos: ${videoLimits.container_summary}, up to ${formatBytes(videoLimits.max_bytes)}. ${VIDEO_RIGHTS}`
      : null;

  return (
    <section
      aria-labelledby={headingId}
      data-media-tray=""
      data-dragging={dragging || undefined}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={cn(
        "border-y bg-paper-deep p-4",
        dragging ? "border-dashed border-ink outline outline-1 outline-dashed outline-ink" : "border-border",
      )}
    >
      <MediaTrayHeader
        headingId={headingId}
        count={count}
        readOnly={readOnly}
        onAdd={() => addInputRef.current?.click()}
        onGenerate={() => actions.generate.mutate()}
        isGenerating={actions.generate.isPending}
        generateBlocked={generateBlocked}
        monthlyLeft={monthlyLeft}
        monthlyTotal={monthlyTotal}
        campaignLeft={campaignLeft}
        campaignTotal={CAMPAIGN_IMAGE_GENERATIONS}
        videoNotice={videoGuidance ? VIDEO_KEPT_NOTICE : null}
        videoGuidance={videoGuidance}
      />

      {!readOnly && (
        <>
          <input
            ref={addInputRef}
            type="file"
            multiple
            accept={[...IMAGE_ACCEPT, ...videoAccept].join(",")}
            className="sr-only"
            tabIndex={-1}
            aria-hidden="true"
            data-testid="media-tray-add-input"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) uploads.addFiles(files);
            }}
          />
          {(["image", "video"] as const).map((kind) => (
            <input
              key={kind}
              ref={kind === "video" ? replaceVideoRef : replaceImageRef}
              type="file"
              accept={(kind === "video" ? videoAccept : IMAGE_ACCEPT).join(",")}
              className="sr-only"
              tabIndex={-1}
              aria-hidden="true"
              data-testid={`media-tray-replace-${kind}`}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                const target = replaceTarget.current;
                replaceTarget.current = null;
                if (file && target) uploads.replace(target, file);
              }}
            />
          ))}
        </>
      )}

      {actions.actionError && (
        <InlineAlert tone="danger" className="mt-4">
          {actions.actionError}
        </InlineAlert>
      )}
      {problems.length > 0 && (
        <InlineAlert
          tone="act"
          className="mt-4"
          action={{
            children: "Dismiss",
            variant: "quiet",
            size: "sm",
            onClick: () => {
              uploads.clearProblems();
              actions.clearNotice();
            },
          }}
        >
          {problems.join(" ")}
        </InlineAlert>
      )}
      {videosError && (
        <InlineAlert
          tone="danger"
          className="mt-4"
          action={{
            children: "Try again",
            onClick: () => void refetchVideos(),
            loading: videosRefetching,
            loadingLabel: "Loading",
          }}
        >
          Videos did not load.
        </InlineAlert>
      )}
      {generationSkipped && (
        <p className="mt-4 text-sm text-graphite">
          {GENERATIONS_USED}{" "}
          <a href={CHOOSE_PLAN_HREF} className="text-ink underline">
            See plans
          </a>
        </p>
      )}
      {generationFailed && <p className="mt-4 text-sm text-graphite">{GENERATION_FAILED}</p>}

      {loading && count === 0 ? (
        <SkeletonGroup label="Media" className="mt-4 flex flex-wrap gap-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="size-24" />
          ))}
        </SkeletonGroup>
      ) : count === 0 ? (
        <p className="mt-4 text-sm text-graphite">{readOnly ? "No media in this Campaign." : EMPTY_TRAY}</p>
      ) : (
        <ul ref={listRef} aria-label="Campaign media" className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-3">
          {generating && (
            <li className="flex flex-col gap-1">
              <MediaThumb kind="image" index={1} total={count} labelled size="md" state="processing" featured />
              <p className="text-xs text-graphite">Featured image, generating</p>
            </li>
          )}
          {shown.map((item) => {
            const place = items.indexOf(item);
            return (
              <MediaTrayItem
                key={item.key}
                item={item}
                index={place + 1 + (generating ? 1 : 0)}
                total={count}
                kindIndex={kindIndex.get(item.key) ?? 1}
                uses={usesFor(item)}
                menu={{ ...menuOptions, heldByPublished: heldByPublishedPost(item.id, legs) }}
                onAction={handleAction}
              />
            );
          })}
        </ul>
      )}
      {!showAll && shown.length < items.length && (
        <Button variant="quiet" size="sm" className="mt-3" onClick={() => setShowAll(true)}>
          Show all {items.length}
        </Button>
      )}

      <div
        role="status"
        aria-live="polite"
        aria-atomic="false"
        aria-relevant="additions text"
        className="sr-only"
        data-testid="media-tray-status"
      >
        {messages.map((m) => (
          <p key={m.id}>{m.text}</p>
        ))}
      </div>

      <AltTextDialog
        item={altTarget}
        onClose={() => setAltTarget(null)}
        isSaving={actions.saveAlt.isPending}
        error={actions.saveAlt.error ? messageOf(actions.saveAlt.error, "The alt text could not be saved. Try again.") : null}
        onSave={(alt) =>
          altTarget && actions.saveAlt.mutate({ item: altTarget, alt }, { onSuccess: () => setAltTarget(null) })
        }
      />
      <RemoveMediaDialog
        item={removeTarget}
        uses={removeTarget ? usesFor(removeTarget) : []}
        onClose={() => setRemoveTarget(null)}
        isRemoving={actions.remove.isPending}
        error={actions.remove.error ? messageOf(actions.remove.error, "It could not be removed. Try again.") : null}
        onConfirm={() => {
          const target = removeTarget;
          if (!target) return;
          actions.remove.mutate(target, {
            onSuccess: () => {
              setFocusAfter({ removed: target.key, ...neighbours(target) });
              setRemoveTarget(null);
            },
          });
        }}
      />
    </section>
  );
}

function messageOf(err: unknown, fallback: string): string {
  return err instanceof APIError || err instanceof Error ? err.message : fallback;
}
