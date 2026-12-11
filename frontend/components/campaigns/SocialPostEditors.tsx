"use client";

import { useState, useEffect, useRef, forwardRef, useImperativeHandle, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { campaignsApi, publishingApi, APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { DestinationCard } from "@/components/campaigns/DestinationCard";
import { DestinationCardBody } from "@/components/campaigns/DestinationCardBody";
import { VideoPublishStatus } from "@/components/campaigns/VideoPublishStatus";
import {
  useCampaignPostFormats,
  useSetCampaignPostFormat,
  useSetPostInclusion,
} from "@/hooks/useCampaignPostFormats";
import { useCampaignVideos } from "@/hooks/useCampaignVideos";
import { usePostFormatDrafts } from "@/hooks/usePostFormatDrafts";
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
import { postDisplayStatus, type DisplayStatus } from "@/lib/status";
import { isMediaPostFormat, isSingleVideoPostFormat } from "@/lib/types";
import type { CampaignPostFormatState, PostFormat } from "@/lib/types";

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
}

export { SOCIAL_SECTION_KEYS, type SocialSectionKey } from "@/lib/destinationCard";

export interface SocialPostEditorsHandle {
  /** True when any post text, format text, Thread or Poll edit is not saved. */
  isDirty: boolean;
  getCurrentValues: () => {
    x_post: string;
    linkedin_post: string;
    instagram_caption: string;
    facebook_post: string;
    threads_post: string;
  };
  /**
   * Saves the unsaved format captions, alt text, Thread and Poll edits (not
   * the Campaign texts, which `getCurrentValues` gives the caller). True when
   * everything saved or nothing was waiting; false leaves the errors at the fields.
   */
  saveFormatEdits: () => Promise<boolean>;
}

type FeedField = "x_post" | "linkedin_post" | "instagram_caption" | "facebook_post" | "threads_post";

/** Each platform's Campaign text column and its field id. */
const FEED_FIELDS: Record<DestinationPlatform, { field: FeedField; id: string }> = {
  x: { field: "x_post", id: "x-post" },
  linkedin: { field: "linkedin_post", id: "linkedin-post" },
  instagram: { field: "instagram_caption", id: "instagram-caption" },
  facebook_page: { field: "facebook_post", id: "facebook-post" },
  threads: { field: "threads_post", id: "threads-post" },
};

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
  const [isSaving, setIsSaving] = useState(false);
  const setText = (field: FeedField, value: string) => setTexts((prev) => ({ ...prev, [field]: value }));
  const changedFields = (Object.keys(texts) as FeedField[]).filter((field) => texts[field] !== savedTexts[field]);
  const isDirty = changedFields.length > 0;

  // Sync state when props arrive post-generation (null -> value transition only)
  const initials: Record<FeedField, string | null | undefined> = {
    x_post: initialXPost,
    linkedin_post: initialLinkedInPost,
    instagram_caption: initialInstagramCaption,
    facebook_post: initialFacebookPost,
    threads_post: initialThreadsPost,
  };
  const initialsKey = JSON.stringify(initials);
  useEffect(() => {
    // A field still empty takes the arriving text as both its text and its saved value.
    const filled = (Object.keys(initials) as FeedField[]).filter((field) => !!initials[field] && texts[field] === "");
    if (filled.length === 0) return;
    const take = (prev: Record<FeedField, string>) => {
      const next = { ...prev };
      for (const field of filled) next[field] = initials[field] as string;
      return next;
    };
    setTexts(take);
    setSavedTexts(take);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialsKey]);

  const addToast = useUIStore((s) => s.addToast);
  const router = useRouter();

  // Per-platform Post Format state, fetched in editable and read-only modes.
  const queryClient = useQueryClient();
  const {
    data: postFormatsData,
    isLoading: isFormatsLoading,
    isError: isFormatsError,
  } = useCampaignPostFormats(campaignId, true);
  const setPostFormatMutation = useSetCampaignPostFormat(campaignId);
  const formatStates = postFormatsData?.posts ?? [];
  // One card per connected social platform comes from the post-format states
  // (s20). Until they load, or when they fail, the older rules stand in so the
  // feed text stays editable.
  const formatsReady = postFormatsData !== undefined;
  const setInclusionMutation = useSetPostInclusion(campaignId);
  const drafts = usePostFormatDrafts(campaignId, formatStates);
  const { data: connectionsData } = useQuery({
    queryKey: ["platform-connections", clientId],
    queryFn: () => publishingApi.listConnections(clientId as string),
    enabled: !!clientId,
    staleTime: 30_000,
  });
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

  // A format switch that would drop this card's unsaved format edits asks first.
  const [pendingSwitch, setPendingSwitch] = useState<{ platform: DestinationPlatform; format: PostFormat } | null>(null);

  function handleSelectFormat(platform: DestinationPlatform, format: PostFormat) {
    if (!readOnly && drafts.dirtyPlatforms.includes(platform)) {
      setPendingSwitch({ platform, format });
      return;
    }
    void switchFormat(platform, format);
  }

  async function switchFormat(platform: DestinationPlatform, format: PostFormat) {
    // A switch into a media format seeds its caption from the saved feed text,
    // so persist this platform's unsaved feed text first (only that text).
    const { field } = FEED_FIELDS[platform];
    if ((isMediaPostFormat(format) || isSingleVideoPostFormat(format)) && !readOnly && texts[field] !== savedTexts[field]) {
      const saved = await saveFeedTexts([field]);
      if (!saved) return;
    }
    setPostFormatMutation.mutate(
      { platform, postFormat: format },
      {
        onSuccess: (data) => {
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
        onSuccess: () => {
          void queryClient.invalidateQueries({ queryKey: ["campaign", campaignId] });
          void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
          router.refresh();
        },
        onError: (err) => {
          const name = DESTINATION_NAMES[platform];
          const message =
            err instanceof APIError ? err.message : `${name} could not be ${included ? "added" : "removed"}. Try again.`;
          addToast(message, "error");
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

  /** Props shared by every destination card. */
  function cardProps(platform: DestinationPlatform, state: CampaignPostFormatState | undefined) {
    const videoProcessing = (state?.media_refs ?? []).some((id) => pendingVideoIds.has(id));
    return {
      platform,
      formatState: state,
      account: accountLine(connectionsData?.items.find((c) => c.platform === platform)),
      status: postDisplayStatus({
        status: state?.status,
        included: state?.included !== false,
        videoReady: !videoProcessing,
        draftWriting: isDrafting(platform, state),
        campaign: campaignStatus,
      }),
      readOnly,
      videoProcessing: videoProcessing || !!videoWaiting[platform],
      formatSaving: setPostFormatMutation.isPending && setPostFormatMutation.variables?.platform === platform,
      inclusionSaving: inclusionPending?.platform === platform,
      inclusionBusyReason,
      onSelectFormat: (format: PostFormat) => handleSelectFormat(platform, format),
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

  // Any unsaved post text or format edit asks before the page is left.
  useEffect(() => {
    if (!anyDirty || readOnly) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [anyDirty, readOnly]);

  useImperativeHandle(
    ref,
    () => ({
      isDirty: anyDirty,
      getCurrentValues: () => ({ ...texts }),
      saveFormatEdits: () => (drafts.isDirty ? drafts.saveAll() : Promise.resolve(true)),
    }),
    [anyDirty, texts, drafts],
  );

  // Which cards show. Once the states load, one per connected platform;
  // before that (or when they fail), the page's older rules.
  const shown: Record<DestinationPlatform, boolean> = formatsReady
    ? {
        x: !!formatStateFor("x"),
        linkedin: !!formatStateFor("linkedin"),
        instagram: !!formatStateFor("instagram"),
        facebook_page: !!formatStateFor("facebook_page"),
        threads: !!formatStateFor("threads"),
      }
    : {
        x: showXSection !== false,
        linkedin: showLinkedInSection !== false,
        instagram: metaContext?.instagram === true,
        facebook_page: metaContext?.facebook_page === true,
        threads: metaContext?.threads === true,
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
  const missing = formatsReady && !isFormatsError ? missingPlatforms(formatStates) : [];
  const notConnectedLine =
    missing.length > 0 && clientId ? (
      <p className="text-sm text-graphite">
        <Link
          href={`/clients/${clientId}/connections`}
          className="text-ink underline underline-offset-4 hover:no-underline"
        >
          Connect
        </Link>{" "}
        {joinWithOr(missing.map((p) => DESTINATION_NAMES[p]))} to post there.
      </p>
    ) : null;

  /** Patches the given feed fields that differ from their saved text; true when saved. */
  async function saveFeedTexts(fields: FeedField[]): Promise<boolean> {
    const sent = Object.fromEntries(
      fields.filter((field) => texts[field] !== savedTexts[field]).map((field) => [field, texts[field]]),
    ) as Partial<Record<FeedField, string>>;
    if (Object.keys(sent).length === 0) return true;
    try {
      await campaignsApi.patch(campaignId, sent);
      setSavedTexts((prev) => ({ ...prev, ...sent }));
      return true;
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "Failed to save posts.", "error");
      return false;
    }
  }

  async function handleSave(): Promise<boolean> {
    setIsSaving(true);
    try {
      if (isDirty && !(await saveFeedTexts(changedFields))) return false;
      if (drafts.isDirty && !(await drafts.saveAll())) {
        addToast("Some posts were not saved. Fix the marked fields, then save again.", "error");
        return false;
      }
      addToast("Posts saved.", "success");
      return true;
    } finally {
      setIsSaving(false);
    }
  }

  // Single-video posts shown as a preview carry their own publish line.
  const previewed = (state: CampaignPostFormatState) =>
    (readOnly || state.locked) && isSingleVideoPostFormat(state.post_format);

  return (
    <div className="space-y-8">
      {!readOnly && (
        <Button
          variant="secondary"
          onClick={handleSave}
          disabled={!anyDirty}
          loading={isSaving}
          loadingLabel="Saving"
        >
          Save posts
        </Button>
      )}
      {!readOnly && isFormatsError ? (
        <InlineAlert tone="info">
          Post formats did not load. Post text can still be edited. Refresh the page to try again.
        </InlineAlert>
      ) : null}
      {/* Story 29.3: per-post durable video publish status (uploading, processing, result). */}
      <VideoPublishStatus
        formatStates={formatStates.filter((state) => state.included !== false && !previewed(state))}
      />
      {shownPlatforms.map((platform) => {
        const state = formatStateFor(platform);
        const { field, id } = FEED_FIELDS[platform];
        return (
          <DestinationCard key={platform} {...cardProps(platform, state)}>
            <DestinationCardBody
              campaignId={campaignId}
              platform={platform}
              platformName={DESTINATION_NAMES[platform]}
              state={state}
              readOnly={readOnly}
              feed={{
                id,
                value: texts[field],
                onChange: (value) => setText(field, value),
              }}
              needsFeaturedImage={platform === "instagram" && !isFormatsLoading && !hasFeaturedImage}
              draft={drafts.drafts[platform]}
              errors={drafts.errors[platform]}
              onDraft={(patch, changedField, removed) => drafts.update(platform, patch, changedField, removed)}
              onVideoWaitingChange={(waiting) => reportVideoWaiting(platform, waiting)}
              videoIds={videoIds}
              jobId={jobFor(platform)}
              onJobStarted={(jobId) => setDraftJobs((prev) => ({ ...prev, [platform]: jobId }))}
              onJobSettled={(message) => {
                clearJob(platform);
                if (message) addToast(message, "error");
                invalidatePostFormats();
              }}
            />
          </DestinationCard>
        );
      })}

      {notConnectedLine}

      <ConfirmDialog
        isOpen={pendingSwitch !== null}
        onClose={() => setPendingSwitch(null)}
        onConfirm={() => {
          const target = pendingSwitch;
          setPendingSwitch(null);
          if (target) void switchFormat(target.platform, target.format);
        }}
        title={
          pendingSwitch
            ? `Switch format and drop the unsaved ${DESTINATION_NAMES[pendingSwitch.platform]} edits?`
            : "Switch format"
        }
        confirmLabel="Switch format"
        cancelLabel="Keep editing"
      />
    </div>
  );
});

SocialPostEditors.displayName = "SocialPostEditors";
