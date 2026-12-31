"use client";

import { Fragment, useState, useEffect, useRef, forwardRef, useImperativeHandle, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignsApi, publishingApi, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { DestinationCard } from "@/components/campaigns/DestinationCard";
import { DestinationCardBody } from "@/components/campaigns/DestinationCardBody";
import { PostMediaSavedContext } from "@/components/campaigns/DestinationCardMedia";
import { PostFailureAlert } from "@/components/campaigns/PostFailureAlert";
import { UnknownResultAlert, postAgainState } from "@/components/campaigns/UnknownResult";
import { PublishedLine, ReadyLine } from "@/components/campaigns/ReadyLine";
import { VideoPublishStatus, phaseAnnouncement } from "@/components/campaigns/VideoPublishStatus";
import {
  postFormatsKey,
  readPostFormats,
  useCampaignPostFormats,
  useSetCampaignPostFormat,
  useSetPostInclusion,
} from "@/hooks/useCampaignPostFormats";
import { useAutosave } from "@/hooks/useAutosave";
import { usePostMediaLookup } from "@/hooks/usePostMediaLookup";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { usePostFormatDrafts } from "@/hooks/usePostFormatDrafts";
import { useConfirmLive } from "@/hooks/useConfirmLive";
import { usePublishRetry } from "@/hooks/usePublishRetry";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { accountLink } from "@/lib/accountLink";
import { isPublishJobOpen } from "@/lib/publishJob";
import {
  DESTINATION_NAMES,
  DESTINATION_PLATFORMS,
  accountLine,
  joinWithOr,
  missingPlatforms,
  sectionKeyFor,
  type DestinationPlatform,
  type SocialSectionKey,
} from "@/lib/destinationCard";
import { postToastKey } from "@/lib/publishReadiness";
import { isPostReady, readyLine } from "@/lib/readyLine";
import { YOUTUBE_NOT_AVAILABLE, YOUTUBE_STUDIO_URL, publishedNotes, refusedOnPost, type ChannelAnswer } from "@/lib/shortPost";
import { switchLoses } from "@/lib/videoCover";
import { connectionsHref } from "@/lib/oauthState";
import { SAVE_FIRST, useSaveTracker, type SaveTracker } from "@/lib/saveTracker";
import { postWaits, runsAreKnown, waitingTime } from "@/lib/campaignRuns";
import { formatScheduledDetail, nextServerTime, postDisplayStatus, type DisplayStatus } from "@/lib/status";
import { isMediaPostFormat, isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, CampaignStatus, PostFormat, PublishJobInfo, ScheduleRun } from "@/lib/types";

interface MetaContext {
  threads?: boolean;
  instagram?: boolean;
  facebook_page?: boolean;
  youtube?: boolean;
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
  /** The Client, for each card's account line and the Connections link. */
  clientId?: string;
  /** The Campaign's display status: a pending post shows the same label. */
  campaignStatus?: DisplayStatus;
  /** Told which platforms have an editable post section on the page now. */
  onEditableSectionsChange?: (platforms: string[]) => void;
  /**
   * Told which post sections are shown, in page order, by their
   * `data-social-section` key. Read-only sections count too.
   */
  onVisibleSectionsChange?: (sections: SocialSectionKey[]) => void;
  /**
   * Told after any change to a post the server saved (s22, s24): its text,
   * format, format text, media, Add or Remove, or a new Document. It carries
   * the Campaign status the server returned; null when the answer had none,
   * so the page reads the Campaign again. An edit to an Approved Campaign
   * returns it to review. `coverPosts` is how many posts one cover save
   * changed, when more than one.
   */
  onPostSaved?: (platform: string, campaignStatus: CampaignStatus | null, coverPosts?: number) => void;
  /**
   * The Campaign's last publish job (s23): a failed post's card offers its
   * retry with the attempt count.
   */
  publishJob?: PublishJobInfo | null;
  /**
   * Platforms whose post is out, as the Campaign knows it: a plain Post can be
   * live with no state of its own. Those cards are Published, with no Retry
   * and no Remove.
   */
  publishedPlatforms?: string[];
  /**
   * Platforms whose post was sent with no answer, on any publish: their cards
   * offer "It is live" and "Post again anyway". Absent from an older server.
   */
  unknownResultPlatforms?: string[];
  /** Platforms whose post failed, also while others still wait for their time. */
  failedPlatforms?: string[];
  /** The posts that are being sent now; empty or left out when nobody says which. */
  publishingPlatforms?: string[];
  /** The times posts still go out at, the next first: each card shows its own. Left out when they are not known. */
  scheduleRuns?: ScheduleRun[];
  /** A retry from a card ended, or a post was marked as live: the page reloads its data. */
  onRetrySettled?: () => void;
  /** Asked after waiting saves: true when one of them sent the Campaign back to review. */
  isBackInReview?: () => boolean;
}

export { SOCIAL_SECTION_KEYS, type SocialSectionKey } from "@/lib/destinationCard";

export interface SocialPostEditorsHandle {
  /** True when any post text, format text, Thread or Poll edit is not saved yet. */
  isDirty: boolean;
  /**
   * Saves every waiting edit now (autosave would in 800 ms). True when all
   * saved or nothing was waiting; false leaves the errors at the fields.
   */
  flush: () => Promise<boolean>;
}

type FeedField = "x_post" | "linkedin_post" | "instagram_caption" | "facebook_post" | "threads_post";

/** Each platform's Campaign text column and its field id. YouTube has no Post, so it has none. */
const FEED_FIELDS: Partial<Record<DestinationPlatform, { field: FeedField; id: string }>> = {
  x: { field: "x_post", id: "x-post" },
  linkedin: { field: "linkedin_post", id: "linkedin-post" },
  instagram: { field: "instagram_caption", id: "instagram-caption" },
  facebook_page: { field: "facebook_post", id: "facebook-post" },
  threads: { field: "threads_post", id: "threads-post" },
};

/**
 * The text a Post publishes when its own is empty, as the publisher's fallback
 * chain does (`resolve_platform_text`): Instagram and Facebook use the LinkedIn
 * text, Threads the X text.
 */
const FEED_FALLBACKS: Partial<Record<DestinationPlatform, { field: FeedField; name: string }>> = {
  instagram: { field: "linkedin_post", name: "LinkedIn" },
  facebook_page: { field: "linkedin_post", name: "LinkedIn" },
  threads: { field: "x_post", name: "X" },
};

/** "Empty, so the LinkedIn post text is published." while an empty Post falls back to other text. */
export function feedFallbackHint(
  platform: DestinationPlatform,
  texts: Readonly<Record<FeedField, string>>,
): string | undefined {
  const fallback = FEED_FALLBACKS[platform];
  const own = FEED_FIELDS[platform];
  if (!fallback || !own || texts[own.field].trim()) return undefined;
  if (!texts[fallback.field].trim()) return undefined;
  return `Empty, so the ${fallback.name} post text is published.`;
}

const hasContent = (state: CampaignPostFormatState | undefined) =>
  !!state?.content && Object.keys(state.content).length > 0;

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
  clientId,
  campaignStatus,
  onEditableSectionsChange,
  onVisibleSectionsChange,
  onPostSaved,
  publishJob,
  publishedPlatforms,
  unknownResultPlatforms,
  failedPlatforms,
  publishingPlatforms,
  scheduleRuns: givenRuns,
  onRetrySettled,
  isBackInReview,
}, ref) => {
  const startTexts = (): Record<FeedField, string> => ({
    x_post: initialXPost ?? "",
    linkedin_post: initialLinkedInPost ?? "",
    instagram_caption: initialInstagramCaption ?? "",
    facebook_post: initialFacebookPost ?? "",
    threads_post: initialThreadsPost ?? "",
  });
  const [texts, setTexts] = useState<Record<FeedField, string>>(startTexts);
  // The last values saved (or loaded) per field: a field is unsaved while its
  // text differs, so a change on one platform never hides another's edit.
  const [savedTexts, setSavedTexts] = useState<Record<FeedField, string>>(startTexts);
  // A refused feed text save, shown at its field until the next save.
  const [feedErrors, setFeedErrors] = useState<Partial<Record<FeedField, string>>>({});
  const setText = (field: FeedField, value: string) => setTexts((prev) => ({ ...prev, [field]: value }));
  const changedFields = (Object.keys(texts) as FeedField[]).filter((field) => texts[field] !== savedTexts[field]);
  const isDirty = changedFields.length > 0;
  const tracker = useSaveTracker();

  // Sync state when props arrive post-generation (null -> value transition only)
  const initials: Record<FeedField, string | null | undefined> = {
    x_post: initialXPost,
    linkedin_post: initialLinkedInPost,
    instagram_caption: initialInstagramCaption,
    facebook_post: initialFacebookPost,
    threads_post: initialThreadsPost,
  };
  const initialsKey = JSON.stringify(initials);
  // Adjusted while rendering (not in an effect): a field still empty takes
  // the arriving text as both its text and its saved value.
  const [seenInitialsKey, setSeenInitialsKey] = useState(initialsKey);
  if (seenInitialsKey !== initialsKey) {
    setSeenInitialsKey(initialsKey);
    const filled = (Object.keys(initials) as FeedField[]).filter((field) => !!initials[field] && texts[field] === "");
    if (filled.length > 0) {
      const take = (prev: Record<FeedField, string>) => {
        const next = { ...prev };
        for (const field of filled) next[field] = initials[field] as string;
        return next;
      };
      setTexts(take);
      setSavedTexts(take);
    }
  }

  const addToast = useUIStore((s) => s.addToast);
  const router = useRouter();

  // Per-platform Post Format state, fetched in editable and read-only modes.
  const queryClient = useQueryClient();
  const {
    data: postFormatsData,
    isLoading: isFormatsLoading,
    isError: formatsFailed,
    refetch: refetchFormats,
  } = useCampaignPostFormats(campaignId, true);
  // While they load again the failure stays, with its button busy.
  const [reloadingFormats, setReloadingFormats] = useState(false);
  const isFormatsError = formatsFailed || reloadingFormats;
  async function reloadFormats(platform: DestinationPlatform) {
    setReloadingFormats(true);
    const { isSuccess } = await refetchFormats();
    if (isSuccess) focusCardHeading(platform);
    setReloadingFormats(false);
  }
  /** A button of the card goes away: go on from its heading, unless the person is somewhere else by now. */
  function focusCardHeading(platform: DestinationPlatform) {
    const card = document.getElementById(`post-${sectionKeyFor(platform)}`);
    const active = document.activeElement;
    if (card && (active === document.body || card.contains(active))) card.querySelector("h3")?.focus();
  }
  const setPostFormatMutation = useSetCampaignPostFormat(campaignId);
  const savedStates = postFormatsData?.posts ?? [];
  // A post the Campaign knows is out reads as published everywhere below.
  const formatStates = savedStates.map((state) =>
    state.status !== "published" &&
    state.included !== false &&
    state.publish_activity?.in_flight !== true &&
    publishedPlatforms?.includes(state.platform) &&
    !unknownResultPlatforms?.includes(state.platform)
      ? { ...state, status: "published" as const, locked: true, publish_error: null }
      : state,
  );
  // One card per connected social platform comes from the post-format states
  // (s20). Until they load, or when they fail, the older rules stand in so the
  // feed text stays editable.
  const formatsReady = postFormatsData !== undefined;
  const setInclusionMutation = useSetPostInclusion(campaignId);
  const drafts = usePostFormatDrafts(campaignId, savedStates, (saved) =>
    onPostSaved?.(saved.platform, saved.campaign_status ?? null),
  );
  const mediaLookup = usePostMediaLookup(campaignId);
  // A failed post's card retries it (s23, was the Retry panel). The post
  // states refresh while it runs, and the page once it ends.
  const publishRetry = usePublishRetry({
    campaignId,
    onActive: () => void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
      void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaignId) });
      onRetrySettled?.();
    },
  });
  /** Its retry waits for the last edits, on their way to the server. */
  const [savingBeforeRetry, setSavingBeforeRetry] = useState<Record<string, boolean>>({});
  /** What goes out is what is on screen: a failed save stops the retry, like Approve. */
  async function retryPost(platform: string, postAgainAnyway = false) {
    if (savingBeforeRetry[platform]) return;
    if (tracker.hasUnsaved()) {
      setSavingBeforeRetry((prev) => ({ ...prev, [platform]: true }));
      const saved = await tracker.flushAll();
      setSavingBeforeRetry((prev) => ({ ...prev, [platform]: false }));
      if (!saved) {
        addToast(SAVE_FIRST, "error", { about: [postToastKey(campaignId, platform)] });
        return;
      }
      // The page says that the edit needs a new review.
      if (isBackInReview?.()) return;
    }
    await publishRetry.retry(platform, postAgainAnyway);
  }
  const confirmLive = useConfirmLive({
    campaignId,
    unknownPlatforms: unknownResultPlatforms,
    // The alert goes away with its buttons.
    onLeaving: (platform) => focusCardHeading(platform as DestinationPlatform),
    onChanged: () => onRetrySettled?.(),
  });
  const publishRunning = isPublishJobOpen(publishJob);
  // Retry is offered only where the server takes it.
  const canRetry = campaignStatus?.key === "failed" || campaignStatus?.key === "partly_published";
  const scheduleRuns = givenRuns ?? [];
  const waitsKnown = runsAreKnown(scheduleRuns);
  const waits = (platform: string) => waitingTime(scheduleRuns, platform) !== null;
  /** Its own publish ended with a failure, whether or not other posts still wait. */
  const canRetryPost = (platform: string) =>
    canRetry ||
    ((campaignStatus?.key === "approved" || campaignStatus?.key === "scheduled") &&
      !!failedPlatforms?.includes(platform) &&
      waitsKnown &&
      !waits(platform));
  /** It failed, and nothing of it waits or is being sent, while the Campaign goes on with the others. */
  const failedHere = (platform: string) =>
    ["approved", "scheduled", "publishing"].includes(campaignStatus?.key ?? "") &&
    !!failedPlatforms?.includes(platform) &&
    !waits(platform) &&
    !publishingPlatforms?.includes(platform);
  /** The Campaign's status as it is for this one post: its own time, or Approved without one. */
  const statusForPost = (platform: string): DisplayStatus | undefined => {
    // Another post is being sent: this one waits for its own time, or has none.
    const whileOthersGo =
      campaignStatus?.key === "publishing" && !!publishingPlatforms?.length && !publishingPlatforms.includes(platform);
    if (!whileOthersGo && (campaignStatus?.key !== "scheduled" || scheduleRuns.length === 0)) return campaignStatus;
    if (!waitsKnown) return campaignStatus;
    const at = waitingTime(scheduleRuns, platform);
    if (!at) return { key: "approved" };
    return { key: "scheduled", detail: formatScheduledDetail(nextServerTime([at])) };
  };
  const { data: connectionsData, isError: connectionsFailed } = useQuery({
    queryKey: ["platform-connections", clientId],
    queryFn: () => publishingApi.listConnections(clientId as string),
    enabled: !!clientId,
    staleTime: 30_000,
  });
  const channel = connectionsData?.items.find((c) => c.platform === "youtube" && c.connected);
  const channelAnswer: ChannelAnswer = channel
    ? (channel.made_for_kids ?? null)
    : connectionsData
      ? connectionsData.youtube_available
        ? "not_connected"
        : "not_available"
      : connectionsFailed
        ? "failed"
        : "loading";
  const { data: videosData } = useCampaignVideos(campaignId);
  const formatStateFor = (platform: string) => formatStates.find((p) => p.platform === platform);

  // Active drafting job per platform. Seeded from the PATCH result and, on
  // reload, from the GET response's job_id for an in-flight draft.
  const [draftJobs, setDraftJobs] = useState<Record<string, string>>({});
  const invalidatePostFormats = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ["campaign-post-formats", campaignId] });
  }, [queryClient, campaignId]);
  const clearJob = (platform: string) =>
    setDraftJobs((prev) => {
      const next = { ...prev };
      delete next[platform];
      return next;
    });

  // A format switch asks first when it would drop this card's unsaved format
  // edits, or the cover and the Trial Reel choice of a video post.
  const [pendingSwitch, setPendingSwitch] = useState<{
    platform: DestinationPlatform;
    format: PostFormat;
    /** Edits that could not save. */
    unsaved: boolean;
    /** What else the switch removes, as a sentence. */
    loses: string | null;
  } | null>(null);

  async function handleSelectFormat(platform: DestinationPlatform, format: PostFormat) {
    // Waiting edits save first; only edits that could not save are dropped,
    // and only after asking.
    const saved = readOnly ? true : await tracker.flushAll();
    const unsaved =
      tracker.status(`post-format-${platform}`) !== null || tracker.status(`post-text-${platform}`) !== null;
    const dropsEdits = !saved && unsaved;
    let current = formatStateFor(platform);
    if (current && isSingleVideoPostFormat(current.post_format)) {
      // As the server has the post now: its cover may have been chosen in another tab.
      const shown = current;
      current = await readPostFormats(queryClient, campaignId).then(
        ({ posts }) => posts.find((post) => post.platform === platform),
        () => shown,
      );
    }
    const loses = switchLoses(current);
    if (dropsEdits || loses) {
      setPendingSwitch({ platform, format, unsaved: dropsEdits, loses });
      return;
    }
    // Everything waiting just saved (or nothing was): no second save.
    void switchFormat(platform, format, saved ? "saved" : "save");
  }

  /**
   * `edits`: "saved" when the flush before the switch saved everything,
   * "drop" when the person chose to drop what could not save, "save" otherwise.
   */
  async function switchFormat(
    platform: DestinationPlatform,
    format: PostFormat,
    edits: "save" | "saved" | "drop" = "save",
  ) {
    // A switch into a media format seeds its caption from the saved feed text,
    // so persist this platform's unsaved feed text first (only that text).
    const field = FEED_FIELDS[platform]?.field;
    if (field && edits === "drop") {
      // Asked first: the Post text that could not save goes back to the saved one.
      setTexts((prev) => ({ ...prev, [field]: savedTexts[field] }));
      setFeedErrors((prev) => {
        const next = { ...prev };
        delete next[field];
        return next;
      });
    } else if (
      field &&
      edits === "save" &&
      (isMediaPostFormat(format) || isSingleVideoPostFormat(format)) &&
      !readOnly &&
      texts[field] !== savedTexts[field]
    ) {
      const saved = await saveFeedTexts([field]);
      if (!saved) return;
    }
    setPostFormatMutation.mutate(
      { platform, postFormat: format },
      {
        onSuccess: (data) => {
          onPostSaved?.(platform, data.campaign_status ?? null);
          setDraftJobs((prev) => {
            const next = { ...prev };
            if (data.job_id) next[platform] = data.job_id;
            else delete next[platform];
            return next;
          });
        },
        onError: (err) => {
          const message = err instanceof APIError ? err.message : "Failed to update post format.";
          addToast(message, "error");
        },
      },
    );
  }

  function handleSetIncluded(platform: DestinationPlatform, included: boolean) {
    setInclusionMutation.mutate(
      { platform, included },
      {
        // The scheduled platforms line and the publish footer read the Campaign.
        onSuccess: (data) => {
          onPostSaved?.(platform, data?.campaign_status ?? null);
          void queryClient.invalidateQueries({ queryKey: ["campaign", campaignId] });
          void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
          router.refresh();
        },
        onError: (err) => {
          const name = DESTINATION_NAMES[platform];
          const message =
            err instanceof APIError ? err.message : `${name} could not be ${included ? "added" : "removed"}. Try again.`;
          addToast(message, "error", { about: [postToastKey(campaignId, platform)] });
          // Refused for what is true now (the post is live, a publish runs): show that.
          if (err instanceof APIError && err.status === 409) {
            invalidatePostFormats();
            router.refresh();
          }
        },
      },
    );
  }

  const videoIds = new Set((videosData?.items ?? []).map((video) => video.id));
  const pendingVideoIds = new Set(
    (videosData?.items ?? []).filter((video) => video.status === "pending").map((video) => video.id),
  );
  const jobFor = (platform: string) => draftJobs[platform] ?? formatStateFor(platform)?.job_id ?? null;

  /** A Thread or Poll is being written for this post. */
  function isDrafting(platform: string, state: CampaignPostFormatState | undefined) {
    const format = state?.post_format;
    return !readOnly && (format === "thread" || format === "poll") && !!jobFor(platform) && !hasContent(state);
  }

  // A video upload waiting in a card's picker locks that card's format.
  const [videoWaiting, setVideoWaiting] = useState<Record<string, boolean>>({});
  const reportVideoWaiting = useCallback((platform: string, waiting: boolean) => {
    setVideoWaiting((prev) => (!!prev[platform] === waiting ? prev : { ...prev, [platform]: waiting }));
  }, []);

  // While any Add or Remove saves, every card's Add and Remove waits for it.
  const inclusionPending = setInclusionMutation.isPending ? setInclusionMutation.variables : undefined;
  const inclusionBusyReason = inclusionPending
    ? `${inclusionPending.included ? "Adding" : "Removing"} ${
        DESTINATION_NAMES[inclusionPending.platform as DestinationPlatform] ?? inclusionPending.platform
      }.`
    : undefined;

  /** This post is being sent now: its own video publish, or its retry. */
  const isPublishingPost = (platform: string, state: CampaignPostFormatState | undefined) =>
    state?.publish_activity?.in_flight === true || !!publishRetry.retrying[platform];
  /**
   * A post that cannot change now: the page is read-only, the post is being
   * sent, or it is published (s23).
   */
  const cardReadOnly = (platform: string, state: CampaignPostFormatState | undefined) =>
    readOnly || isPublishingPost(platform, state) || state?.locked === true || state?.status === "published";

  /** Props shared by every destination card. */
  function cardProps(platform: DestinationPlatform, state: CampaignPostFormatState | undefined) {
    const videoProcessing = (state?.media_refs ?? []).some((id) => pendingVideoIds.has(id));
    return {
      platform,
      formatState: state,
      account: accountLine(connectionsData?.items.find((c) => c.platform === platform)),
      status: publishRetry.retrying[platform]
        ? { key: "publishing" }
        : postDisplayStatus({
            // A failed post with a new time waits again.
            status:
              state?.status === "failed" && waits(platform)
                ? "pending"
                : failedHere(platform) && state?.status !== "published"
                  ? "failed"
                  : state?.status,
            included: state?.included !== false,
            unknownResult: confirmLive.unknown.includes(platform),
            videoReady: !videoProcessing,
            draftWriting: isDrafting(platform, state),
            campaign: statusForPost(platform),
          }),
      // The card locks its own format and inclusion while the post is sent,
      // with the reason; its body (below) goes read-only.
      readOnly,
      videoProcessing: videoProcessing || !!videoWaiting[platform],
      resultUnknown: confirmLive.unknown.includes(platform),
      formatSaving: setPostFormatMutation.isPending && setPostFormatMutation.variables?.platform === platform,
      inclusionSaving: inclusionPending?.platform === platform,
      inclusionBusyReason,
      onSelectFormat: (format: PostFormat) => void handleSelectFormat(platform, format),
      onSetIncluded: (included: boolean) => handleSetIncluded(platform, included),
    };
  }

  // Clear the local X feed text when X switches away from a Post, so stale
  // feed text is never re-patched to `x_post` on approve. Switching back
  // restores the server value.
  const xIsNonFeed = (formatStateFor("x")?.post_format ?? "feed") !== "feed";
  const prevXIsNonFeedRef = useRef<boolean | null>(null);
  useEffect(() => {
    const prev = prevXIsNonFeedRef.current;
    prevXIsNonFeedRef.current = xIsNonFeed;
    if (prev === null || prev === xIsNonFeed) return;
    // Only the X field changes: other platforms' unsaved text stays unsaved.
    const xText = xIsNonFeed ? "" : (initialXPost ?? "");
    setTexts((t) => ({ ...t, x_post: xText }));
    setSavedTexts((t) => ({ ...t, x_post: xText }));
  }, [xIsNonFeed, initialXPost]);

  const anyDirty = isDirty || drafts.isDirty;

  // The page's save tracker holds every field's autosave; its provider shows
  // the browser's leave prompt while any of them is unsaved.
  useImperativeHandle(
    ref,
    () => ({
      isDirty: anyDirty,
      flush: () => tracker.flushAll(),
    }),
    [anyDirty, tracker],
  );

  /** A Short whose fields made way for its preview: what is typed waits there, and is not saved. */
  const showsShortPreview = (platform: string, state: CampaignPostFormatState | undefined) =>
    state?.post_format === "short" && (cardReadOnly(platform, state) || confirmLive.unknown.includes(platform));

  /** The Campaign has a Short, as far as anybody told; without its channel there is no post state. */
  const youtubeState = formatStateFor("youtube");
  const hasShort = youtubeState
    ? youtubeState.included !== false
    : [publishedPlatforms, unknownResultPlatforms, failedPlatforms, publishingPlatforms, ...scheduleRuns.map((run) => run.platforms)].some(
        (platforms) => platforms?.includes("youtube"),
      );

  /** A Campaign that cannot change now does not say that YouTube is not in it: it cannot be added there. */
  const showsYouTube = (state: CampaignPostFormatState | undefined) =>
    !!state && (state.included !== false || !readOnly || confirmLive.unknown.includes("youtube"));

  // Which cards show. Once the states load, one per connected platform;
  // before that (or when they fail), the page's older rules.
  const shown: Record<DestinationPlatform, boolean> = formatsReady
    ? {
        x: !!formatStateFor("x"),
        linkedin: !!formatStateFor("linkedin"),
        instagram: !!formatStateFor("instagram"),
        facebook_page: !!formatStateFor("facebook_page"),
        threads: !!formatStateFor("threads"),
        youtube: showsYouTube(formatStateFor("youtube")),
      }
    : {
        x: showXSection !== false,
        linkedin: showLinkedInSection !== false,
        instagram: metaContext?.instagram === true,
        facebook_page: metaContext?.facebook_page === true,
        threads: metaContext?.threads === true,
        youtube: metaContext?.youtube === true && (!readOnly || isFormatsError || hasShort),
      };
  const shownPlatforms = DESTINATION_PLATFORMS.filter((p) => shown[p]);

  // The publish footer links a not-ready platform to its post section only
  // when that section is here, included and editable.
  const editableSectionsKey = readOnly
    ? ""
    : shownPlatforms.filter((p) => formatStateFor(p)?.included !== false).join(",");
  useEffect(() => {
    onEditableSectionsChange?.(editableSectionsKey ? editableSectionsKey.split(",") : []);
  }, [editableSectionsKey, onEditableSectionsChange]);

  // The Campaign page builds one mobile tab per shown section.
  const visibleSectionsKey = shownPlatforms.map(sectionKeyFor).join(",");
  useEffect(() => {
    onVisibleSectionsChange?.(
      visibleSectionsKey ? (visibleSectionsKey.split(",") as SocialSectionKey[]) : [],
    );
  }, [visibleSectionsKey, onVisibleSectionsChange]);

  // Platforms the Client has not connected get no card, only this line (kit 6.3).
  const missing = formatsReady && !isFormatsError ? missingPlatforms(formatStates, connectionsData?.youtube_available) : [];
  const notConnectedLine =
    missing.length > 0 && clientId ? (
      <p className="text-sm text-graphite">
        <Link
          href={connectionsHref(clientId, "campaign", campaignId)}
          className="text-ink underline underline-offset-4 hover:no-underline"
        >
          Connect
        </Link>{" "}
        {joinWithOr(missing.map((p) => DESTINATION_NAMES[p]))} to post there.
      </p>
    ) : null;

  const notAvailableLine =
    channelAnswer === "not_available" && hasShort ? (
      <p className="text-sm text-graphite">{YOUTUBE_NOT_AVAILABLE}</p>
    ) : null;

  /**
   * Patches the given feed fields that differ from their saved text (only
   * the changed columns); true when saved. The ready lines read the new
   * validation, so the post states refresh.
   */
  async function saveFeedTexts(fields: FeedField[]): Promise<boolean> {
    const sent = Object.fromEntries(
      fields.filter((field) => texts[field] !== savedTexts[field]).map((field) => [field, texts[field]]),
    ) as Partial<Record<FeedField, string>>;
    const sentFields = Object.keys(sent) as FeedField[];
    if (sentFields.length === 0) return true;
    try {
      const campaign = await campaignsApi.patch(campaignId, sent);
      setSavedTexts((prev) => ({ ...prev, ...sent }));
      setFeedErrors((prev) => {
        const next = { ...prev };
        for (const field of sentFields) delete next[field];
        return next;
      });
      void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaignId) });
      for (const platform of DESTINATION_PLATFORMS) {
        const own = FEED_FIELDS[platform];
        if (own && sentFields.includes(own.field)) onPostSaved?.(platform, campaign?.status ?? null);
      }
      return true;
    } catch (err) {
      const message = err instanceof APIError ? err.message : "This post text was not saved. Try again.";
      setFeedErrors((prev) => {
        const next = { ...prev };
        for (const field of sentFields) next[field] = message;
        return next;
      });
      return false;
    }
  }

  // Single-video posts shown as a preview carry their own publish line.
  const previewed = (state: CampaignPostFormatState) =>
    (readOnly || state.locked || (state.post_format === "short" && isPublishingPost(state.platform, state))) &&
    isSingleVideoPostFormat(state.post_format);
  /** The card's alert has the reason of a failed Short, so no line repeats it. */
  const saidByAlert = (state: CampaignPostFormatState) =>
    state.post_format === "short" && state.publish_activity?.phase === "failed" && !!state.publish_error;

  /**
   * The card's foot: the ready line (s22); "Publishing to Instagram" while it
   * is sent; "Published Thu 18 Jun, 9:02 AM." with "View live" once it went
   * out (s23).
   */
  function footerFor(platform: DestinationPlatform, state: CampaignPostFormatState | undefined) {
    if (!state || state.included === false) return undefined;
    // Its alert asks whether it is live: "Ready" under it would be wrong.
    if (confirmLive.unknown.includes(platform) && !isPublishingPost(platform, state)) return undefined;
    const name = DESTINATION_NAMES[platform];
    if (state.locked || state.status === "published") {
      return (
        <PublishedLine
          at={formatScheduledDetail(state.published_at)}
          permalink={state.permalink}
          storyPostedAt={state.post_format === "story" ? state.published_at : undefined}
          platformName={name}
          notes={platform === "youtube" ? publishedNotes(state) : undefined}
        />
      );
    }
    if (isPublishingPost(platform, state) || (statusForPost(platform)?.key === "publishing" && readOnly)) {
      return <ReadyLine line={{ tone: "waiting", text: `Publishing to ${name}` }} />;
    }
    return <ReadyLine line={readyLine(state, { media: mediaLookup, hasFeaturedImage })} />;
  }

  /**
   * At the top of a card (s23): a failed post's reason with its Retry, or the
   * two answers for a post whose result nobody knows.
   */
  function alertFor(platform: DestinationPlatform, state: CampaignPostFormatState | undefined) {
    if (!state || isPublishingPost(platform, state)) return undefined;
    if (confirmLive.unknown.includes(platform)) {
      const removed = state.included === false;
      return (
        <UnknownResultAlert
          platform={platform}
          platformName={DESTINATION_NAMES[platform]}
          message={state.publish_error}
          removed={removed}
          account={accountLink(platform, connectionsData?.items)}
          again={postAgainState({
            statusKey: campaignStatus?.key,
            attemptCount: publishJob?.attempt_count,
            removed,
            waits: postWaits(givenRuns, platform),
          })}
          confirming={!!confirmLive.confirming[platform]}
          retrying={!!savingBeforeRetry[platform]}
          onConfirm={() => void confirmLive.confirm(platform)}
          onPostAgain={() => void retryPost(platform, true)}
        />
      );
    }
    const refusedVideo = state.refused_video;
    const reason = refusedVideo?.on_post ? refusedVideo.reason : state.publish_error;
    if (state.included === false || state.status === "published" || !reason) return undefined;
    // It has a new time: what went wrong before is over, unless the refused video is still on the post.
    if (waits(platform) && !refusedVideo?.on_post) return undefined;
    return (
      <PostFailureAlert
        platformName={DESTINATION_NAMES[platform]}
        message={reason}
        // A job that still waits says nothing about how often this post was tried.
        attemptCount={publishJob?.status === "scheduled" ? null : (publishJob?.attempt_count ?? 0)}
        canRetry={canRetryPost(platform) && !!publishJob}
        publishRunning={publishRunning}
        retrying={!!publishRetry.retrying[platform] || !!savingBeforeRetry[platform]}
        onRetry={() => void retryPost(platform)}
        // Another video that can go out makes a retry worth it.
        refused={refusedOnPost(state) || (!!refusedVideo && ((state.media_refs ?? []).length === 0 || !isPostReady(state)))}
        studioHref={refusedVideo ? YOUTUBE_STUDIO_URL : undefined}
      />
    );
  }

  return (
    // Leaving a field saves what it holds at once (kit 4.13: flush on blur).
    <PostMediaSavedContext.Provider value={onPostSaved ?? null}>
    <div className="space-y-8" onBlur={readOnly ? undefined : () => void tracker.flushAll()}>
      {!readOnly && isFormatsError ? (
        <InlineAlert tone="info">
          Post formats did not load. Post text can still be edited. Refresh the page to try again.
        </InlineAlert>
      ) : null}
      {/* Story 29.3: per-post durable video publish status (uploading, processing, result). */}
      <VideoPublishStatus
        formatStates={formatStates.filter((state) => state.included !== false && !previewed(state) && !saidByAlert(state))}
      />
      {/* Here before the first phase, so that one is announced too. */}
      {shown.youtube ? (
        <p className="sr-only" role="status" aria-live="polite" aria-atomic="true" data-youtube-phase>
          {phaseAnnouncement("youtube", youtubeState?.publish_activity)}
        </p>
      ) : null}
      {shownPlatforms.map((platform) => {
        const state = formatStateFor(platform);
        const own = FEED_FIELDS[platform];
        return (
          <Fragment key={platform}>
            {/* Outside the card, so a card that redraws never restarts its saves. */}
            <PostAutosave
              platform={platform}
              readOnly={cardReadOnly(platform, state)}
              tracker={tracker}
              feed={
                own && {
                  dirty: texts[own.field] !== savedTexts[own.field],
                  version: texts[own.field],
                  save: () => saveFeedTexts([own.field]),
                }
              }
              format={{
                dirty: drafts.dirtyPlatforms.includes(platform) && !showsShortPreview(platform, state),
                version: drafts.drafts[platform],
                save: () => drafts.savePlatform(platform),
              }}
            />
            <DestinationCard
              {...cardProps(platform, state)}
              footer={footerFor(platform, state)}
              alert={alertFor(platform, state)}
            >
              <DestinationCardBody
                campaignId={campaignId}
                platform={platform}
                platformName={DESTINATION_NAMES[platform]}
                state={state}
                readOnly={cardReadOnly(platform, state)}
                resultUnknown={confirmLive.unknown.includes(platform)}
                loadFailed={isFormatsError}
                onReload={() => void reloadFormats(platform)}
                reloading={reloadingFormats}
                channelAnswer={channelAnswer}
                feed={
                  own && {
                    id: own.id,
                    value: texts[own.field],
                    onChange: (value) => setText(own.field, value),
                    error: feedErrors[own.field],
                    hint: feedFallbackHint(platform, texts),
                  }
                }
                needsFeaturedImage={platform === "instagram" && !isFormatsLoading && !hasFeaturedImage}
                draft={drafts.drafts[platform]}
                errors={drafts.errors[platform]}
                onDraft={(patch, changedField, removed) => drafts.update(platform, patch, changedField, removed)}
                onVideoWaitingChange={(waiting) => reportVideoWaiting(platform, waiting)}
                videoIds={videoIds}
                jobId={jobFor(platform)}
                onJobStarted={(jobId) => {
                  setDraftJobs((prev) => ({ ...prev, [platform]: jobId }));
                  // A new Document: its answer is not passed up, so the page reads the status.
                  onPostSaved?.(platform, null);
                }}
                onJobSettled={(message) => {
                  clearJob(platform);
                  if (message) addToast(message, "error");
                  invalidatePostFormats();
                }}
              />
            </DestinationCard>
          </Fragment>
        );
      })}

      {notConnectedLine}
      {notAvailableLine}

      <ConfirmDialog
        isOpen={pendingSwitch !== null}
        onClose={() => setPendingSwitch(null)}
        onConfirm={() => {
          const target = pendingSwitch;
          setPendingSwitch(null);
          if (target) void switchFormat(target.platform, target.format, target.unsaved ? "drop" : "save");
        }}
        title={
          !pendingSwitch
            ? "Switch format"
            : pendingSwitch.unsaved
              ? `Switch format and drop the unsaved ${DESTINATION_NAMES[pendingSwitch.platform]} edits?`
              : `Switch the ${DESTINATION_NAMES[pendingSwitch.platform]} format?`
        }
        description={pendingSwitch?.loses ?? undefined}
        confirmLabel="Switch format"
        cancelLabel={pendingSwitch?.unsaved ? "Keep editing" : "Cancel"}
      />
    </div>
    </PostMediaSavedContext.Provider>
  );
});

SocialPostEditors.displayName = "SocialPostEditors";

interface AutosaveField {
  dirty: boolean;
  version: unknown;
  save: () => Promise<boolean>;
}

const NOTHING_TO_SAVE: AutosaveField = { dirty: false, version: null, save: async () => true };

/**
 * One card's autosave (s22): its Post text (Campaign column) and its format
 * text (caption, alt text, Thread or Poll), each saved 800 ms after typing
 * stops through the page's save tracker.
 */
function PostAutosave({
  platform,
  readOnly,
  feed,
  format,
  tracker,
}: {
  platform: string;
  readOnly: boolean;
  /** Left out for YouTube: its title and description are its post text. */
  feed?: AutosaveField;
  format: AutosaveField;
  /** The editors' tracker, so the card saves through it even without a provider. */
  tracker: SaveTracker;
}) {
  useAutosave({ id: `post-text-${platform}`, enabled: !readOnly, tracker, ...(feed ?? format) });
  useAutosave({ id: `post-format-${platform}`, enabled: !readOnly, tracker, ...(feed ? format : NOTHING_TO_SAVE) });
  return null;
}
