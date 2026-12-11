"use client";

import { useState, useEffect, useRef, forwardRef, useImperativeHandle, useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { campaignsApi, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { FormatSelector } from "@/components/campaigns/FormatSelector";
import { FormatDraftingIndicator } from "@/components/campaigns/FormatDraftingIndicator";
import { FormatDraftPreview } from "@/components/campaigns/FormatDraftPreview";
import { DocumentRenderPanel } from "@/components/campaigns/DocumentRenderPanel";
import { MediaItemsManager } from "@/components/campaigns/MediaItemsManager";
import { MediaFormatPreview } from "@/components/campaigns/MediaFormatPreview";
import { VideoPublishStatus } from "@/components/campaigns/VideoPublishStatus";
import { LegVideoPicker } from "@/components/campaigns/LegVideoPicker";
import { VideoFormatPreview } from "@/components/campaigns/VideoFormatPreview";
import { useCampaignPostFormats, useSetCampaignPostFormat } from "@/hooks/useCampaignPostFormats";
import { isMediaPostFormat, isSingleVideoPostFormat, takesImageOrVideo } from "@/lib/types";
import { StoryMediaChooser } from "@/components/campaigns/StoryMediaChooser";
import type { CampaignPostFormatState, PostFormat, PollContent, ThreadContent } from "@/lib/types";
import { HARD_LIMITS, countChars, dangerThreshold, overLimit } from "@/lib/platformLimits";

// Canonical hard limits imported from the single source of truth.
const X_LIMIT = HARD_LIMITS.x;           // 280
const LINKEDIN_LIMIT = HARD_LIMITS.linkedin;  // 3000
const INSTAGRAM_LIMIT = HARD_LIMITS.instagram; // 2200
const FACEBOOK_LIMIT = HARD_LIMITS.facebook_page; // 63206
const THREADS_LIMIT = HARD_LIMITS.threads;   // 500
// Danger thresholds at 95% of hard limits
const X_DANGER_THRESHOLD = dangerThreshold("x");
const LINKEDIN_DANGER_THRESHOLD = dangerThreshold("linkedin");
const INSTAGRAM_DANGER_THRESHOLD = dangerThreshold("instagram");
const FACEBOOK_DANGER_THRESHOLD = dangerThreshold("facebook_page");
const THREADS_DANGER_THRESHOLD = dangerThreshold("threads");

interface MediaPostSectionProps {
  campaignId: string;
  platform: string;
  platformLabel: string;
  formatState: CampaignPostFormatState;
  readOnly: boolean;
}

/**
 * A media-format leg (carousel, multi-image, Story) in the Approval Gate
 * (Story 28.11): the format-aware preview, and below it the Media Items
 * manager while the post can still change. Read-only or locked, the preview
 * stands alone and lists every publish check itself.
 */
function MediaPostSection({ campaignId, platform, platformLabel, formatState, readOnly }: MediaPostSectionProps) {
  const editable = !readOnly && !formatState.locked;
  return (
    <div className="space-y-6">
      <MediaFormatPreview
        campaignId={campaignId}
        platform={platform}
        platformLabel={platformLabel}
        formatState={formatState}
        checks={editable ? "summary" : "full"}
      />
      {editable && (
        <MediaItemsManager
          campaignId={campaignId}
          platform={platform}
          platformLabel={platformLabel}
          formatState={formatState}
        />
      )}
    </div>
  );
}

interface VideoPostSectionProps extends MediaPostSectionProps {
  /** Props for the editable leg video picker (Stories 29.4 to 29.10). */
  withFeedChoice?: boolean;
  captionLabel?: string;
}

/**
 * A single-video leg (Reel, X, LinkedIn or Threads Video) in the Approval Gate
 * (Story 29.11): the playable format-aware preview, and below it the leg video
 * picker while the post can still change (the preview then gives a short
 * verdict, the picker lists the checks). Read-only or locked, the preview
 * stands alone.
 */
function VideoPostSection({
  campaignId,
  platform,
  platformLabel,
  formatState,
  readOnly,
  withFeedChoice,
  captionLabel,
}: VideoPostSectionProps) {
  const editable = !readOnly && !formatState.locked;
  return (
    <div className="space-y-6">
      <VideoFormatPreview
        campaignId={campaignId}
        platform={platform}
        platformLabel={platformLabel}
        formatState={formatState}
        checks={editable ? "summary" : "full"}
      />
      {editable && (
        <LegVideoPicker
          campaignId={campaignId}
          platform={platform}
          platformLabel={platformLabel}
          formatState={formatState}
          readOnly={false}
          withFeedChoice={withFeedChoice}
          captionLabel={captionLabel}
        />
      )}
    </div>
  );
}

interface MetaContext {
  threads?: boolean;
  instagram?: boolean;
  facebook_page?: boolean;
}

interface SocialPostEditorsProps {
  campaignId: string;
  initialXPost: string | null;
  initialLinkedInPost: string | null;
  initialInstagramCaption?: string | null;
  initialFacebookPost?: string | null;
  initialThreadsPost?: string | null;
  readOnly?: boolean;
  showXSection?: boolean;
  showLinkedInSection?: boolean;
  metaContext?: MetaContext;
  /** True when the Campaign has a featured image: an Instagram post needs one. */
  hasFeaturedImage?: boolean;
  /** Told which platforms have an editable post section on the page now. */
  onEditableSectionsChange?: (platforms: string[]) => void;
  /**
   * Told which post sections are shown, in page order, by their
   * `data-social-section` key. Read-only sections count too.
   */
  onVisibleSectionsChange?: (sections: SocialSectionKey[]) => void;
}

/** The `data-social-section` keys, in page order. Facebook is "facebook", not "facebook_page". */
export const SOCIAL_SECTION_KEYS = ["x", "linkedin", "instagram", "facebook", "threads"] as const;
export type SocialSectionKey = (typeof SOCIAL_SECTION_KEYS)[number];

export interface SocialPostEditorsHandle {
  isDirty: boolean;
  getCurrentValues: () => {
    x_post: string;
    linkedin_post: string;
    instagram_caption: string;
    facebook_post: string;
    threads_post: string;
  };
}

export const SocialPostEditors = forwardRef<
  SocialPostEditorsHandle,
  SocialPostEditorsProps
>(({
  campaignId,
  initialXPost,
  initialLinkedInPost,
  initialInstagramCaption,
  initialFacebookPost,
  initialThreadsPost,
  readOnly = false,
  showXSection = true,
  showLinkedInSection = true,
  metaContext,
  hasFeaturedImage,
  onEditableSectionsChange,
  onVisibleSectionsChange,
}, ref) => {
  const [xPost, setXPost] = useState(initialXPost ?? "");
  const [linkedinPost, setLinkedInPost] = useState(initialLinkedInPost ?? "");
  const [instagramCaption, setInstagramCaption] = useState(initialInstagramCaption ?? "");
  const [facebookPost, setFacebookPost] = useState(initialFacebookPost ?? "");
  const [threadsPost, setThreadsPost] = useState(initialThreadsPost ?? "");
  const [isSaving, setIsSaving] = useState(false);
  const [isDirty, setIsDirty] = useState(false);

  // Sync state when props arrive post-generation (null -> value transition only)
  useEffect(() => {
    if (initialXPost && xPost === "") setXPost(initialXPost);
  }, [initialXPost]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (initialLinkedInPost && linkedinPost === "") setLinkedInPost(initialLinkedInPost);
  }, [initialLinkedInPost]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (initialInstagramCaption && instagramCaption === "") setInstagramCaption(initialInstagramCaption);
  }, [initialInstagramCaption]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (initialFacebookPost && facebookPost === "") setFacebookPost(initialFacebookPost);
  }, [initialFacebookPost]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (initialThreadsPost && threadsPost === "") setThreadsPost(initialThreadsPost);
  }, [initialThreadsPost]); // eslint-disable-line react-hooks/exhaustive-deps

  const addToast = useUIStore((s) => s.addToast);

  // Per-platform Post Format state (Stories 27.6 / 27.11). Fetched in both
  // editable and read-only modes so a reviewer sees the thread/poll preview once
  // the campaign leaves the editable pending state. Server components do
  // auth/session only; this is client-side.
  const formatsEnabled = true;
  const queryClient = useQueryClient();
  const {
    data: postFormatsData,
    isLoading: isFormatsLoading,
    isError: isFormatsError,
  } = useCampaignPostFormats(campaignId, formatsEnabled);
  const setPostFormatMutation = useSetCampaignPostFormat(campaignId);
  const formatStates = postFormatsData?.posts ?? [];
  const formatStateFor = (platform: string) =>
    formatStates.find((p) => p.platform === platform);

  // Active drafting job per platform. Seeded from the PATCH result and, on
  // reload, from the GET response's job_id for an in-flight draft.
  const [draftJobs, setDraftJobs] = useState<Record<string, string>>({});

  async function handleSelectFormat(platform: string, format: PostFormat) {
    // A switch into a media format seeds its caption from the saved feed text,
    // so persist unsaved feed edits first.
    if ((isMediaPostFormat(format) || isSingleVideoPostFormat(format)) && isDirty && !readOnly) {
      const saved = await handleSave();
      if (!saved) return;
    }
    setPostFormatMutation.mutate(
      { platform, postFormat: format },
      {
        onSuccess: (data) => {
          setDraftJobs((prev) => {
            const next = { ...prev };
            if (data.job_id) {
              next[platform] = data.job_id;
            } else {
              delete next[platform];
            }
            return next;
          });
        },
        onError: (err) => {
          const message = err instanceof APIError ? err.message : "Failed to update post format.";
          addToast(message, "error");
        },
      }
    );
  }

  const invalidatePostFormats = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ["campaign-post-formats", campaignId] });
  }, [queryClient, campaignId]);

  const xFormatState = formatStateFor("x");
  const xActiveFormat = xFormatState?.post_format ?? "feed";
  const xIsNonFeed = xActiveFormat !== "feed";
  // Multi-image (Story 28.2) is a media format: it is edited in the Media Items
  // manager and is never drafted by the thread/poll job.
  const xIsMedia = isMediaPostFormat(xActiveFormat);
  // X Video (Story 29.8): one of the Campaign's videos plus the post text, in
  // the leg video picker (no Feed choice); never drafted by a format job.
  const xIsVideo = isSingleVideoPostFormat(xActiveFormat);

  const linkedinFormatState = formatStateFor("linkedin");
  const linkedinActiveFormat = linkedinFormatState?.post_format ?? "feed";
  const linkedinIsMedia = isMediaPostFormat(linkedinFormatState?.post_format);
  // LinkedIn Poll (Story 28.8): drafted by the same format job as the X poll
  // and shown read-only through FormatDraftPreview with LinkedIn's durations.
  const linkedinIsPoll = linkedinActiveFormat === "poll";
  // LinkedIn Document (Story 28.9): slides drafted and rendered to a PDF by the
  // same format job; a minimal read-only state until Story 28.11's preview.
  const linkedinIsDocument = linkedinActiveFormat === "document";
  // LinkedIn Video (Story 29.9): one of the Campaign's videos plus the post
  // text, in the leg video picker (no Feed choice); never drafted by a job.
  const linkedinIsVideo = isSingleVideoPostFormat(linkedinActiveFormat);
  const linkedinDraftJobId = draftJobs.linkedin ?? linkedinFormatState?.job_id ?? null;
  const linkedinContent = (linkedinFormatState?.content ?? null) as PollContent | null;
  const linkedinHasDraft = !!linkedinContent && Object.keys(linkedinContent).length > 0;
  const linkedinIsDrafting = !readOnly && linkedinIsPoll && !!linkedinDraftJobId && !linkedinHasDraft;
  const instagramFormatState = formatStateFor("instagram");
  const instagramIsMedia = isMediaPostFormat(instagramFormatState?.post_format);
  // Instagram Reel (Story 29.4): one of the Campaign's videos, chosen in the leg video picker.
  const instagramIsVideo = isSingleVideoPostFormat(instagramFormatState?.post_format);
  // Facebook Page image Story (Story 28.7) is a media format edited in the
  // Media Items manager, like the Instagram Story.
  const facebookFormatState = formatStateFor("facebook_page");
  const facebookIsMedia = isMediaPostFormat(facebookFormatState?.post_format);
  // Facebook Reel (Story 29.6): one of the Campaign's videos, chosen in the
  // same leg video picker as the Instagram Reel, with no Feed choice.
  const facebookIsVideo = isSingleVideoPostFormat(facebookFormatState?.post_format);
  // Threads Video (Story 29.10): one of the Campaign's videos plus the post
  // text, in the same leg video picker, with no Feed choice.
  const threadsFormatState = formatStateFor("threads");
  const threadsIsVideo = isSingleVideoPostFormat(threadsFormatState?.post_format);
  // Threads Carousel (Story 29.10): an ordered mix of the Campaign's images and
  // ready videos, in the Media Items manager with its video list.
  const threadsIsMedia = isMediaPostFormat(threadsFormatState?.post_format);

  // Clear local X feed state when the X format switches away from feed so stale
  // feed text is never re-patched to the legacy `x_post` column on approve
  // (the thread/poll content lives in the post-formats query, not here). When
  // the format switches back to feed, reconcile from the server-provided value.
  const prevXIsNonFeedRef = useRef<boolean | null>(null);
  useEffect(() => {
    const prev = prevXIsNonFeedRef.current;
    if (prev === null) {
      prevXIsNonFeedRef.current = xIsNonFeed;
      return;
    }
    if (prev !== xIsNonFeed) {
      prevXIsNonFeedRef.current = xIsNonFeed;
      if (xIsNonFeed) {
        // Switched to thread/poll: drop any local feed draft.
        setXPost("");
        setIsDirty(false);
      } else {
        // Switched back to feed: restore the server-provided feed value.
        setXPost(initialXPost ?? "");
      }
    }
  }, [xIsNonFeed, initialXPost]);
  // Prefer the locally-captured job id; fall back to the one reported by GET
  // so a reloaded composer resumes polling an in-flight draft.
  const xDraftJobId = draftJobs.x ?? xFormatState?.job_id ?? null;
  const xContent = (xFormatState?.content ?? null) as ThreadContent | PollContent | null;
  const xHasDraft = !!xContent && Object.keys(xContent).length > 0;
  // Read-only is a terminal state with no in-flight draft, so never poll a job
  // there (Story 27.11). The drafting indicator stays an editable-only affordance.
  const xIsDrafting = !readOnly && xIsNonFeed && !xIsMedia && !xIsVideo && !!xDraftJobId && !xHasDraft;

  useImperativeHandle(
    ref,
    () => ({
      isDirty,
      getCurrentValues: () => ({
        x_post: xPost,
        linkedin_post: linkedinPost,
        instagram_caption: instagramCaption,
        facebook_post: facebookPost,
        threads_post: threadsPost,
      }),
    }),
    [isDirty, xPost, linkedinPost, instagramCaption, facebookPost, threadsPost],
  );

  // X uses weighted count: URLs count as 23 chars (matching X's platform behavior)
  const xCount = countChars("x", xPost);
  const xAtDanger = xCount >= X_DANGER_THRESHOLD;
  const xOverLimit = overLimit("x", xPost) > 0;

  const liCount = countChars("linkedin", linkedinPost);
  const liAtDanger = liCount >= LINKEDIN_DANGER_THRESHOLD;
  const liOverLimit = overLimit("linkedin", linkedinPost) > 0;

  const igCount = instagramCaption.length;
  const igAtDanger = igCount >= INSTAGRAM_DANGER_THRESHOLD;
  const igOverLimit = overLimit("instagram", instagramCaption) > 0;

  const fbCount = facebookPost.length;
  const fbAtDanger = fbCount >= FACEBOOK_DANGER_THRESHOLD;
  const fbOverLimit = overLimit("facebook_page", facebookPost) > 0;

  const threadsCount = countChars("threads", threadsPost);
  const threadsAtDanger = threadsCount >= THREADS_DANGER_THRESHOLD;
  const threadsOverLimit = overLimit("threads", threadsPost) > 0;

  // X-section visibility (Story 27.11). A thread/poll X leg leaves the legacy
  // `x_post` empty, so a parent that keys `showXSection` on `!!campaign.x_post`
  // would hide exactly the campaigns this preview exists for. Force the section
  // visible whenever a non-feed X leg has drafted content.
  // A media-format X leg is always shown: its editor lives here even before any
  // image is selected (the legacy x_post is not its content).
  // While the post can still change, a section shows whenever its leg exists,
  // even with empty text, so its format can be switched (UX review item 8).
  const showXSectionEffective =
    showXSection !== false || (xIsNonFeed && xHasDraft) || xIsMedia || xIsVideo || (!readOnly && !!xFormatState);
  // Same rule as X for a drafted LinkedIn Poll leg: the legacy linkedin_post is
  // not its content, so a social-only poll is never hidden.
  const showLinkedInSectionEffective =
    showLinkedInSection !== false ||
    (linkedinIsPoll && linkedinHasDraft) ||
    linkedinIsDocument ||
    linkedinIsVideo ||
    linkedinIsMedia ||
    (!readOnly && !!linkedinFormatState);

  // Show new sections based on platform connection state
  const showInstagram = metaContext?.instagram === true;
  const showFacebook = metaContext?.facebook_page === true;
  const showThreads = metaContext?.threads === true;

  // The publish footer links a not-ready platform to its post section only
  // when that section is here and editable.
  const editableSectionsKey = readOnly
    ? ""
    : [
        showXSectionEffective && "x",
        showLinkedInSectionEffective && "linkedin",
        showInstagram && "instagram",
        showFacebook && "facebook_page",
        showThreads && "threads",
      ]
        .filter(Boolean)
        .join(",");
  useEffect(() => {
    onEditableSectionsChange?.(editableSectionsKey ? editableSectionsKey.split(",") : []);
  }, [editableSectionsKey, onEditableSectionsChange]);

  // The Campaign page builds one mobile tab per shown section.
  const visibleSectionsKey = [
    showXSectionEffective && "x",
    showLinkedInSectionEffective && "linkedin",
    showInstagram && "instagram",
    showFacebook && "facebook",
    showThreads && "threads",
  ]
    .filter(Boolean)
    .join(",");
  useEffect(() => {
    onVisibleSectionsChange?.(
      visibleSectionsKey ? (visibleSectionsKey.split(",") as SocialSectionKey[]) : [],
    );
  }, [visibleSectionsKey, onVisibleSectionsChange]);

  async function handleSave(): Promise<boolean> {
    setIsSaving(true);
    try {
      await campaignsApi.patch(campaignId, {
        x_post: xPost,
        linkedin_post: linkedinPost,
        instagram_caption: instagramCaption,
        facebook_post: facebookPost,
        threads_post: threadsPost,
      });
      setIsDirty(false);
      addToast("Posts saved.", "success");
      return true;
    } catch (err) {
      const message = err instanceof APIError ? err.message : "Failed to save posts.";
      addToast(message, "error");
      return false;
    } finally {
      setIsSaving(false);
    }
  }

  const containerRef = useRef<HTMLDivElement>(null);

  // JS fallback for browsers without field-sizing: content support
  const autoResize = useCallback((el: HTMLTextAreaElement | null) => {
    if (!el || CSS.supports("field-sizing", "content")) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, []);

  // Fire autoResize on mount so existing content sizes correctly in legacy browsers
  useEffect(() => {
    if (!containerRef.current || CSS.supports("field-sizing", "content")) return;
    containerRef.current.querySelectorAll("textarea").forEach((ta) =>
      autoResize(ta as HTMLTextAreaElement)
    );
  }, [autoResize]);

  const textareaBase =
    "w-full resize-none bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink placeholder:text-graphite disabled:opacity-60 disabled:cursor-default [field-sizing:content] min-h-[6rem] max-h-[32rem] overflow-y-auto";

  return (
    <div ref={containerRef} className="space-y-8">
      {/* Save button -- shown at top whenever editable so it's always visible */}
      {!readOnly && (
        <button
          type="button"
          onClick={handleSave}
          disabled={isSaving || !isDirty}
          className="inline-flex items-center gap-2 px-4 py-2 border border-ink text-sm font-medium hover:bg-ink hover:text-white transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:opacity-40 disabled:cursor-not-allowed"
        >
          {isSaving ? (
            <>
              <span
                className="inline-block w-3 h-3 border border-current border-t-transparent rounded-full animate-spin"
                aria-hidden="true"
              />
              Saving...
            </>
          ) : (
            "Save posts"
          )}
        </button>
      )}
      {/* Story 29.3: per-leg durable video publish status (uploading, processing, result). */}
      {/* Story 29.11: single-video legs show this line in their preview instead. */}
      <VideoPublishStatus formatStates={formatStates} skipPreviewedLegs />
      {showXSectionEffective && (
        <div id="post-x" data-social-section="x" className="scroll-mt-24">
          <div className="flex items-center justify-between mb-2">
            <label
              htmlFor={xIsNonFeed ? undefined : "x-post"}
              className="text-xs font-mono uppercase tracking-widest text-graphite"
            >
              X
            </label>
          </div>
          {!readOnly && xFormatState && (
            <FormatSelector
              platform="x"
              value={xActiveFormat}
              availableFormats={xFormatState.available_formats}
              publishableFormats={xFormatState.publishable_formats}
              locked={xFormatState.locked}
              publishing={xFormatState.publish_activity?.in_flight === true}
              disabled={setPostFormatMutation.isPending}
              onSelect={(format) => handleSelectFormat("x", format)}
            />
          )}
          {!readOnly && isFormatsError ? (
            <p
              role="status"
              className="flex items-center gap-1.5 text-sm text-graphite py-2"
            >
              <Info className="size-3.5 shrink-0" aria-hidden="true" />
              Post format options could not load. The feed post is still editable below.
            </p>
          ) : null}
          {!readOnly && isFormatsLoading && !xFormatState ? (
            <p
              role="status"
              aria-label="Loading post format options"
              className="flex items-center gap-1.5 text-sm text-graphite py-2"
            >
              <span
                className="inline-block size-3 border border-current border-t-transparent rounded-full animate-spin"
                aria-hidden="true"
              />
              Loading post format options.
            </p>
          ) : null}
          {xIsVideo && xFormatState ? (
            <VideoPostSection
              campaignId={campaignId}
              platform="x"
              platformLabel="X"
              formatState={xFormatState}
              readOnly={readOnly}
              withFeedChoice={false}
              captionLabel="Post text"
            />
          ) : xIsMedia && xFormatState ? (
            <MediaPostSection
              campaignId={campaignId}
              platform="x"
              platformLabel="X"
              formatState={xFormatState}
              readOnly={readOnly}
            />
          ) : xIsNonFeed ? (
            xIsDrafting ? (
              <FormatDraftingIndicator
                jobId={xDraftJobId as string}
                format={xActiveFormat as "thread" | "poll"}
                onComplete={() => {
                  setDraftJobs((prev) => {
                    const next = { ...prev };
                    delete next.x;
                    return next;
                  });
                  invalidatePostFormats();
                }}
                onError={(message) => {
                  setDraftJobs((prev) => {
                    const next = { ...prev };
                    delete next.x;
                    return next;
                  });
                  addToast(message, "error");
                  invalidatePostFormats();
                }}
              />
            ) : xHasDraft ? (
              <FormatDraftPreview
                format={xActiveFormat as "thread" | "poll"}
                content={xContent}
                validation={xFormatState?.validation}
              />
            ) : (
              <p className="flex items-center gap-1.5 text-sm text-graphite py-2">
                <Info className="size-3.5 shrink-0" aria-hidden="true" />
                {xActiveFormat === "thread"
                  ? "Thread content is drafted automatically."
                  : "Poll content is drafted automatically."}
              </p>
            )
          ) : (
            <>
              <textarea
                id="x-post"
                value={xPost}
                onChange={(e) => {
                  setXPost(e.target.value);
                  setIsDirty(true);
                }}
                onInput={(e) => autoResize(e.currentTarget)}
                disabled={readOnly}
                aria-label="X post content"
                aria-describedby={!readOnly ? "x-post-counter" : undefined}
                className={textareaBase}
                placeholder="X post..."
              />
              {!readOnly && (
                <span
                  id="x-post-counter"
                  className={`text-xs font-mono mt-1 block ${xOverLimit ? "text-[#8B0000]" : xAtDanger ? "text-danger" : "text-graphite"}`}
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {xCount} / {X_LIMIT}
                </span>
              )}
            </>
          )}
        </div>
      )}

      {showLinkedInSectionEffective && (
        <div id="post-linkedin" data-social-section="linkedin" className="scroll-mt-24">
          <div className="flex items-center justify-between mb-2">
            <label
              htmlFor={linkedinIsMedia || linkedinIsPoll || linkedinIsDocument || linkedinIsVideo ? undefined : "linkedin-post"}
              className="text-xs font-mono uppercase tracking-widest text-graphite"
            >
              LinkedIn
            </label>
          </div>
          {!readOnly && linkedinFormatState && (
            <FormatSelector
              platform="linkedin"
              value={linkedinFormatState.post_format}
              availableFormats={linkedinFormatState.available_formats}
              publishableFormats={linkedinFormatState.publishable_formats}
              locked={linkedinFormatState.locked}
              publishing={linkedinFormatState.publish_activity?.in_flight === true}
              disabled={setPostFormatMutation.isPending}
              onSelect={(format) => handleSelectFormat("linkedin", format)}
            />
          )}
          {linkedinIsVideo && linkedinFormatState ? (
            <VideoPostSection
              campaignId={campaignId}
              platform="linkedin"
              platformLabel="LinkedIn"
              formatState={linkedinFormatState}
              readOnly={readOnly}
              withFeedChoice={false}
              captionLabel="Post text"
            />
          ) : linkedinIsMedia && linkedinFormatState ? (
            <MediaPostSection
              campaignId={campaignId}
              platform="linkedin"
              platformLabel="LinkedIn"
              formatState={linkedinFormatState}
              readOnly={readOnly}
            />
          ) : linkedinIsDocument && linkedinFormatState ? (
            <DocumentRenderPanel
              campaignId={campaignId}
              platform="linkedin"
              formatState={linkedinFormatState}
              readOnly={readOnly}
              jobId={linkedinDraftJobId}
              onJobStarted={(jobId) => setDraftJobs((prev) => ({ ...prev, linkedin: jobId }))}
              onJobSettled={(message) => {
                setDraftJobs((prev) => {
                  const next = { ...prev };
                  delete next.linkedin;
                  return next;
                });
                if (message) addToast(message, "error");
                invalidatePostFormats();
              }}
            />
          ) : linkedinIsPoll ? (
            linkedinIsDrafting ? (
              <FormatDraftingIndicator
                jobId={linkedinDraftJobId as string}
                format="poll"
                onComplete={() => {
                  setDraftJobs((prev) => {
                    const next = { ...prev };
                    delete next.linkedin;
                    return next;
                  });
                  invalidatePostFormats();
                }}
                onError={(message) => {
                  setDraftJobs((prev) => {
                    const next = { ...prev };
                    delete next.linkedin;
                    return next;
                  });
                  addToast(message, "error");
                  invalidatePostFormats();
                }}
              />
            ) : linkedinHasDraft ? (
              <FormatDraftPreview
                format="poll"
                platform="linkedin"
                content={linkedinContent}
                validation={linkedinFormatState?.validation}
              />
            ) : (
              <p className="flex items-center gap-1.5 text-sm text-graphite py-2">
                <Info className="size-3.5 shrink-0" aria-hidden="true" />
                Poll content is drafted automatically.
              </p>
            )
          ) : (
            <>
              <textarea
                id="linkedin-post"
                value={linkedinPost}
                onChange={(e) => {
                  setLinkedInPost(e.target.value);
                  setIsDirty(true);
                }}
                onInput={(e) => autoResize(e.currentTarget)}
                disabled={readOnly}
                aria-label="LinkedIn post content"
                aria-describedby={!readOnly ? "linkedin-post-counter" : undefined}
                className={textareaBase}
                placeholder="LinkedIn post..."
              />
              {!readOnly && (
                <span
                  id="linkedin-post-counter"
                  className={`text-xs font-mono mt-1 block ${liOverLimit ? "text-[#8B0000]" : liAtDanger ? "text-danger" : "text-graphite"}`}
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {liCount} / {LINKEDIN_LIMIT}
                </span>
              )}
            </>
          )}
        </div>
      )}

      {showInstagram && (
        <div id="post-instagram" data-social-section="instagram" className="scroll-mt-24">
          <div className="flex items-center justify-between mb-2">
            <label
              htmlFor={instagramIsMedia || instagramIsVideo ? undefined : "instagram-caption"}
              className="flex items-center gap-1.5 text-xs font-mono uppercase tracking-widest text-graphite"
            >
              <PlatformIcon platform="instagram" className="size-3" color="mono" aria-hidden="true" />
              Instagram
            </label>
          </div>
          {!readOnly && instagramFormatState && (
            <FormatSelector
              platform="instagram"
              value={instagramFormatState.post_format}
              availableFormats={instagramFormatState.available_formats}
              publishableFormats={instagramFormatState.publishable_formats}
              locked={instagramFormatState.locked}
              publishing={instagramFormatState.publish_activity?.in_flight === true}
              disabled={setPostFormatMutation.isPending}
              onSelect={(format) => handleSelectFormat("instagram", format)}
            />
          )}
          {instagramIsVideo && instagramFormatState ? (
            <VideoPostSection
              campaignId={campaignId}
              platform="instagram"
              platformLabel="Instagram"
              formatState={instagramFormatState}
              readOnly={readOnly}
            />
          ) : instagramIsMedia && instagramFormatState && takesImageOrVideo("instagram", instagramFormatState.post_format) ? (
            <StoryMediaChooser
              campaignId={campaignId}
              platform="instagram"
              platformLabel="Instagram"
              formatState={instagramFormatState}
              readOnly={readOnly}
            />
          ) : instagramIsMedia && instagramFormatState ? (
            <MediaPostSection
              campaignId={campaignId}
              platform="instagram"
              platformLabel="Instagram"
              formatState={instagramFormatState}
              readOnly={readOnly}
            />
          ) : (
            <>
              {!isFormatsLoading && !hasFeaturedImage && (
                <p className="flex items-center gap-1 text-[10px] font-mono text-graphite -mt-1 mb-2">
                  <Info className="size-3 shrink-0" aria-hidden="true" />
                  An Instagram post needs a featured image. Add one, or pick another format.
                </p>
              )}
              <textarea
                id="instagram-caption"
                value={instagramCaption}
                onChange={(e) => {
                  setInstagramCaption(e.target.value);
                  setIsDirty(true);
                }}
                onInput={(e) => autoResize(e.currentTarget)}
                disabled={readOnly}
                aria-label="Instagram post content"
                aria-describedby={!readOnly ? "instagram-caption-counter" : undefined}
                className={textareaBase}
                placeholder="Instagram post..."
              />
              {!readOnly && (
                <span
                  id="instagram-caption-counter"
                  className={`text-xs font-mono mt-1 block ${igOverLimit ? "text-[#8B0000]" : igAtDanger ? "text-danger" : "text-graphite"}`}
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {igCount} / {INSTAGRAM_LIMIT}
                </span>
              )}
            </>
          )}
        </div>
      )}

      {showFacebook && (
        <div id="post-facebook" data-social-section="facebook" className="scroll-mt-24">
          <div className="flex items-center justify-between mb-2">
            <label
              htmlFor={facebookIsMedia || facebookIsVideo ? undefined : "facebook-post"}
              className="flex items-center gap-1.5 text-xs font-mono uppercase tracking-widest text-graphite"
            >
              <PlatformIcon platform="facebook_page" className="size-3" color="mono" aria-hidden="true" />
              Facebook
            </label>
          </div>
          {!readOnly && facebookFormatState && (
            <FormatSelector
              platform="facebook_page"
              platformLabel="Facebook"
              value={facebookFormatState.post_format}
              availableFormats={facebookFormatState.available_formats}
              publishableFormats={facebookFormatState.publishable_formats}
              locked={facebookFormatState.locked}
              publishing={facebookFormatState.publish_activity?.in_flight === true}
              disabled={setPostFormatMutation.isPending}
              onSelect={(format) => handleSelectFormat("facebook_page", format)}
            />
          )}
          {facebookIsVideo && facebookFormatState ? (
            <VideoPostSection
              campaignId={campaignId}
              platform="facebook_page"
              platformLabel="Facebook"
              formatState={facebookFormatState}
              readOnly={readOnly}
              withFeedChoice={false}
            />
          ) : facebookIsMedia && facebookFormatState && takesImageOrVideo("facebook_page", facebookFormatState.post_format) ? (
            <StoryMediaChooser
              campaignId={campaignId}
              platform="facebook_page"
              platformLabel="Facebook"
              formatState={facebookFormatState}
              readOnly={readOnly}
            />
          ) : facebookIsMedia && facebookFormatState ? (
            <MediaPostSection
              campaignId={campaignId}
              platform="facebook_page"
              platformLabel="Facebook"
              formatState={facebookFormatState}
              readOnly={readOnly}
            />
          ) : (
            <>
              <textarea
                id="facebook-post"
                value={facebookPost}
                onChange={(e) => {
                  setFacebookPost(e.target.value);
                  setIsDirty(true);
                }}
                onInput={(e) => autoResize(e.currentTarget)}
                disabled={readOnly}
                aria-label="Facebook post content"
                aria-describedby={!readOnly ? "facebook-post-counter" : undefined}
                className={textareaBase}
                placeholder="Facebook post..."
              />
              {!readOnly && (
                <span
                  id="facebook-post-counter"
                  className={`text-xs font-mono mt-1 block ${fbOverLimit ? "text-[#8B0000]" : fbAtDanger ? "text-danger" : "text-graphite"}`}
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {fbCount} / {FACEBOOK_LIMIT}
                </span>
              )}
            </>
          )}
        </div>
      )}

      {showThreads && (
        <div id="post-threads" data-social-section="threads" className="scroll-mt-24">
          <div className="flex items-center justify-between mb-2">
            <label
              htmlFor={threadsIsVideo || threadsIsMedia ? undefined : "threads-post"}
              className="flex items-center gap-1.5 text-xs font-mono uppercase tracking-widest text-graphite"
            >
              <PlatformIcon platform="threads" className="size-3" color="mono" aria-hidden="true" />
              Threads
            </label>
          </div>
          {!readOnly && threadsFormatState && (
            <FormatSelector
              platform="threads"
              platformLabel="Threads"
              value={threadsFormatState.post_format}
              availableFormats={threadsFormatState.available_formats}
              publishableFormats={threadsFormatState.publishable_formats}
              locked={threadsFormatState.locked}
              publishing={threadsFormatState.publish_activity?.in_flight === true}
              disabled={setPostFormatMutation.isPending}
              onSelect={(format) => handleSelectFormat("threads", format)}
            />
          )}
          {threadsIsVideo && threadsFormatState ? (
            <VideoPostSection
              campaignId={campaignId}
              platform="threads"
              platformLabel="Threads"
              formatState={threadsFormatState}
              readOnly={readOnly}
              withFeedChoice={false}
              captionLabel="Post text"
            />
          ) : threadsIsMedia && threadsFormatState ? (
            <MediaPostSection
              campaignId={campaignId}
              platform="threads"
              platformLabel="Threads"
              formatState={threadsFormatState}
              readOnly={readOnly}
            />
          ) : (
            <>
              <textarea
                id="threads-post"
                value={threadsPost}
                onChange={(e) => {
                  setThreadsPost(e.target.value);
                  setIsDirty(true);
                }}
                onInput={(e) => autoResize(e.currentTarget)}
                disabled={readOnly}
                aria-label="Threads post content"
                aria-describedby={!readOnly ? "threads-post-counter" : undefined}
                className={textareaBase}
                placeholder="Threads post..."
              />
              {!readOnly && (
                <span
                  id="threads-post-counter"
                  className={`text-xs font-mono mt-1 block ${threadsOverLimit ? "text-[#8B0000]" : threadsAtDanger ? "text-danger" : "text-graphite"}`}
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {threadsCount} / {THREADS_LIMIT}
                </span>
              )}
            </>
          )}
        </div>
      )}

    </div>
  );
});

SocialPostEditors.displayName = "SocialPostEditors";
