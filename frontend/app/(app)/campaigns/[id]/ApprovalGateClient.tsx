"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { isJobTerminal, useJobStatus } from "@/hooks/useJobStatus";
import { useStickyBar } from "@/hooks/useStickyFooter";
import { useMeasuredHeightVar } from "@/components/ui/useMeasuredHeightVar";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { BlogHtmlRenderer } from "@/components/ui/BlogHtmlRenderer";
import { MediaTray } from "@/components/campaigns/MediaTray";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import type { SocialSectionKey } from "@/components/campaigns/SocialPostEditors";
import { platformForSection } from "@/lib/destinationCard";
import { VoiceFidelityBadge } from "@/components/campaigns/VoiceFidelityBadge";
import { useRouter } from "next/navigation";
import { ApprovalPanel } from "./approval-panel";
import { platformName, postSectionId } from "@/lib/publishReadiness";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { SaveStatus } from "@/components/ui/SaveStatus";
import { SaveTracker, SaveTrackerProvider } from "@/lib/saveTracker";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { SchedulePicker, getLocalDateTimeString } from "@/components/campaigns/SchedulePicker";
import { PageHeader } from "@/components/ui/PageHeader";
import type { PageHeaderBack } from "@/components/ui/PageHeader";
import { Tabs, tabId } from "@/components/ui/Tabs";
import type { TabItem } from "@/components/ui/Tabs";
import { asUtcDate } from "@/lib/utcDate";
import { SkeletonGroup, SkeletonText } from "@/components/ui/Skeleton";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { campaignDisplayStatus, formatScheduledDetail } from "@/lib/status";
import { BookOpen, ArrowRight, Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";
import { APIError, campaignsApi, publishingApi } from "@/lib/api";
import type { Campaign, CampaignStatus } from "@/lib/types";
import { campaignPageTitle } from "@/lib/campaignTitle";
import { connectedToastMessage } from "@/lib/oauthState";

interface ApprovalGateClientProps {
  campaign: Campaign;
  /** The header's back link. */
  back?: PageHeaderBack;
  /** Notes shown under the header (published note, clip origin). */
  notes?: ReactNode;
  jobErrorDetails?: string | null;
  jobIsActive?: boolean;
}

/** Keys of a publish job result that are not platforms. */
const NON_PLATFORM_RESULT_KEYS = new Set(["general", "error"]);

/** True when error_details parses to a plain object with at least one platform result. */
function hasPlatformResults(raw: string | null | undefined): boolean {
  const parsed: unknown = (() => {
    try {
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  })();
  return (
    typeof parsed === "object" &&
    parsed !== null &&
    !Array.isArray(parsed) &&
    Object.keys(parsed).some((key) => !NON_PLATFORM_RESULT_KEYS.has(key))
  );
}

const noopSubscribe = () => () => {};

// Desktop layout from md up (Kit 6.1). Read for ARIA only: what shows is set by CSS.
const DESKTOP_QUERY = "(min-width: 768px)";
function subscribeDesktop(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(DESKTOP_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}
function isDesktopNow(): boolean {
  return typeof window.matchMedia === "function" ? window.matchMedia(DESKTOP_QUERY).matches : true;
}

type DesktopTab = "article" | "posts";
type MobileTab = "article" | "media" | SocialSectionKey;

const SECTION_LABELS: Record<SocialSectionKey, string> = {
  x: "X",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook: "Facebook",
  threads: "Threads",
};

// A platform tab shows only its own section of the posts pane (static class
// names so Tailwind can detect them).
const SECTION_ONLY_CLASS: Record<SocialSectionKey, string> = {
  x: "max-md:[&_[data-social-section]:not([data-social-section=x])]:hidden",
  linkedin: "max-md:[&_[data-social-section]:not([data-social-section=linkedin])]:hidden",
  instagram: "max-md:[&_[data-social-section]:not([data-social-section=instagram])]:hidden",
  facebook: "max-md:[&_[data-social-section]:not([data-social-section=facebook])]:hidden",
  threads: "max-md:[&_[data-social-section]:not([data-social-section=threads])]:hidden",
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** The post text columns a copy job fills. */
const POST_TEXT_FIELDS = ["x_post", "linkedin_post", "instagram_caption", "facebook_post", "threads_post"] as const;

/** "From a clip", "From media", "From Plan My Week" or "From notes". */
export function campaignSourceLabel(campaign: Pick<Campaign, "origin" | "roadmap_id">): string {
  if (campaign.origin?.type === "clip") return "From a clip";
  if (campaign.origin?.type === "media") return "From media";
  if (campaign.roadmap_id) return "From Plan My Week";
  return "From notes";
}

/** "3 Dec" in the browser's zone. */
function shortDate(iso: string): string | null {
  const date = asUtcDate(iso);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getDate()} ${MONTHS[date.getMonth()]}`;
}

/** The section key of a publish platform ("facebook_page" is "facebook"). */
function sectionKeyOf(platform: string): SocialSectionKey | null {
  const key = platform === "facebook_page" ? "facebook" : platform;
  return Object.hasOwn(SECTION_LABELS, key) ? (key as SocialSectionKey) : null;
}

/**
 * Statuses whose posts and article can change (s24): Needs review, Approved,
 * Scheduled, Failed and Partly published. An edit to an Approved Campaign
 * sends it back to Needs review; there is no Edit toggle.
 */
const POST_EDITABLE_STATUSES: ReadonlySet<CampaignStatus> = new Set<CampaignStatus>([
  "pending_approval",
  "approved",
  "failed",
  "partially_published",
]);

/** Server statuses the page adopts when a refresh brings a new one. */
const ADOPTED_SERVER_STATUSES: ReadonlySet<CampaignStatus> = new Set<CampaignStatus>([
  "pending_approval",
  "approved",
  "failed",
  "published",
  "partially_published",
]);

/** Statuses whose media the server lets change (backend `_EDITABLE_STATUSES`). */
const MEDIA_EDITABLE_STATUSES: ReadonlySet<CampaignStatus> = new Set<CampaignStatus>([
  "pending_approval",
  "approved",
  "failed",
  "partially_published",
]);

const TABS_ID = "campaign";
const CHANGE_TIME_ID = "campaign-change-time";
const MOBILE_TABS_ID = "campaign-mobile";
const ARTICLE_PANE_ID = "campaign-pane-article";
const POSTS_PANE_ID = "campaign-pane-posts";
const MEDIA_PANE_ID = "campaign-pane-media";

export function ApprovalGateClient({
  campaign,
  back,
  notes,
  jobErrorDetails,
  jobIsActive = false,
}: ApprovalGateClientProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  // One autosave tracker for the page (kit 4.13): the header status, the
  // leave prompt and Approve all read it.
  const [saveTracker] = useState(() => new SaveTracker());

  const storeClient = useClientStore((s) => s.clients.find((c) => c.id === campaign.client_id));
  const isLowConfidence = storeClient?.brand_voice_profile?.low_confidence === true;
  const clientName = storeClient?.name ?? campaign.client_name ?? "this client";

  const { data: connections } = useQuery({
    queryKey: ["platform-connections", campaign.client_id],
    queryFn: () => publishingApi.listConnections(campaign.client_id),
    staleTime: 30_000,
  });
  const connectedItems = connections?.items ?? [];
  const metaContext = {
    threads:       connectedItems.some(c => c.platform === "threads"       && c.connected),
    instagram:     connectedItems.some(c => c.platform === "instagram"     && c.connected),
    facebook_page: connectedItems.some(c => c.platform === "facebook_page" && c.connected),
  };

  const [displayStatus, setDisplayStatus] = useState<CampaignStatus>(campaign.status);
  // What the edit that sent an Approved Campaign back to review changed
  // ("the LinkedIn post", "the article"), for the alert at the top (s24).
  const [reReviewSubject, setReReviewSubject] = useState<string | null>(null);
  const addToast = useUIStore((s) => s.addToast);

  // Back from a sign-in started on this page (`?connected=linkedin`): say so
  // once, then drop the value so a reload does not say it again. Read and
  // cleared through window.location and history.replaceState, not the router,
  // so the server components are not refetched (the known re-render loop).
  const connectedHandledRef = useRef(false);
  useEffect(() => {
    if (connectedHandledRef.current) return;
    connectedHandledRef.current = true;
    const url = new URL(window.location.href);
    if (!url.searchParams.has("connected")) return;
    const message = connectedToastMessage(url.searchParams.get("connected"));
    if (message) addToast(message, "success");
    url.searchParams.delete("connected");
    const query = url.searchParams.toString();
    window.history.replaceState(window.history.state, "", `${url.pathname}${query ? `?${query}` : ""}${url.hash}`);
  }, [addToast]);

  // A new server status (router.refresh after a publish, a retry, or an edit
  // that sent the Campaign back to review) replaces the shown one at once.
  const [seenServerStatus, setSeenServerStatus] = useState<CampaignStatus>(campaign.status);
  if (seenServerStatus !== campaign.status) {
    setSeenServerStatus(campaign.status);
    if (ADOPTED_SERVER_STATUSES.has(campaign.status)) setDisplayStatus(campaign.status);
  }

  // An edit to an Approved Campaign sends it back to Needs review (s24): the
  // save answer carries the new status, and the page follows it at once (the
  // badge, the alert and the bar) and says what changed. The schedule stays,
  // held until the next approval.
  const followSavedStatus = useCallback(
    (subject: string, status: CampaignStatus | null | undefined) => {
      if (!status || status === displayStatus) return;
      if (status !== "pending_approval") return;
      if (displayStatus === "approved") setReReviewSubject(subject);
      setDisplayStatus(status);
      void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      router.refresh();
    },
    [displayStatus, queryClient, router],
  );

  // Every server-side status flip goes through here: text, format, Add and
  // Remove, media, a new Document, and tray edits. An answer without a status
  // (a 204 delete, the featured image PATCH) makes the page read the Campaign,
  // only while it is Approved, the one status an edit can change.
  const followStatus = useCallback(
    (subject: string, status: CampaignStatus | null | undefined) => {
      if (status) {
        followSavedStatus(subject, status);
        return;
      }
      if (displayStatus !== "approved") return;
      campaignsApi
        .get(campaign.id)
        .then((fresh) => followSavedStatus(subject, fresh.status))
        .catch(() => undefined);
    },
    [displayStatus, campaign.id, followSavedStatus],
  );

  // The schedule in the header (s24): "Change time" and "Unschedule". After
  // Unschedule the page drops the time at once; new server data resets it.
  const [scheduleCleared, setScheduleCleared] = useState(false);
  const [seenScheduledAt, setSeenScheduledAt] = useState(campaign.scheduled_at);
  if (seenScheduledAt !== campaign.scheduled_at) {
    setSeenScheduledAt(campaign.scheduled_at);
    setScheduleCleared(false);
  }
  const scheduledAt = scheduleCleared ? null : (campaign.scheduled_at ?? null);
  const [showChangeTime, setShowChangeTime] = useState(false);
  const [changeTimeAt, setChangeTimeAt] = useState("");
  const [isChangingTime, setIsChangingTime] = useState(false);
  const [isUnscheduling, setIsUnscheduling] = useState(false);

  const refreshCampaignViews = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["campaign", campaign.id] });
    void queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    router.refresh();
  }, [queryClient, campaign.id, router]);

  async function handleUnschedule() {
    setIsUnscheduling(true);
    try {
      const result = await campaignsApi.cancelSchedule(campaign.id);
      setScheduleCleared(true);
      setShowChangeTime(false);
      // The server answers with the Campaign's real status (a held Campaign
      // stays in Needs review).
      const status = result?.status as CampaignStatus | undefined;
      if (status && POST_EDITABLE_STATUSES.has(status)) setDisplayStatus(status);
      refreshCampaignViews();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "The schedule could not be removed. Try again.", "error");
    } finally {
      setIsUnscheduling(false);
    }
  }

  async function handleChangeTime() {
    setIsChangingTime(true);
    try {
      // No platform list: the backend keeps the one stored with the schedule.
      await campaignsApi.reschedule(campaign.id, new Date(changeTimeAt).toISOString());
      setShowChangeTime(false);
      refreshCampaignViews();
    } catch (err) {
      addToast(err instanceof APIError ? err.message : "The time could not be changed. Try again.", "error");
    } finally {
      setIsChangingTime(false);
    }
  }

  // The sticky mobile tab list sets --sticky-top; the publish bar sets
  // --sticky-bottom. The page's scroll padding (globals.css) reads both, so a
  // focused field is never under either bar (WCAG 2.4.11).
  const mobileTabsBarRef = useStickyBar("top");
  // The bounded mobile scroll box around the blog editor (rendered below).
  const blogScrollRef = useRef<HTMLDivElement>(null);

  // The detail response carries no generation status; an active job means
  // Writing, unless the Campaign already failed (a job id left in the URL).
  const generationFailed = campaign.status === "failed" || displayStatus === "failed";
  // A clip or "Post my media" Campaign has its post text written by a copy job
  // (the origin note watches the same job and refreshes the page when it ends):
  // until then the header and the post cards read Writing.
  const copyJobId = campaign.origin?.copy_job_id ?? null;
  const hasPostText = POST_TEXT_FIELDS.some((f) => !!campaign[f]);
  const { job: copyJob, error: copyJobError } = useJobStatus(copyJobId && !hasPostText ? copyJobId : null);
  const copyWriting = !!copyJobId && !hasPostText && !copyJobError && !isJobTerminal(copyJob);
  const badgeStatus = campaignDisplayStatus({
    ...campaign,
    status: displayStatus,
    scheduled_at: scheduledAt,
    publish_job: scheduleCleared && campaign.publish_job?.status === "scheduled" ? null : campaign.publish_job,
    generation_job_status:
      (jobIsActive || copyWriting) && !generationFailed ? "in_progress" : campaign.generation_job_status,
  });
  // The scheduled time is formatted in the browser's timezone: render it only
  // after hydration so the server and first client render match.
  const hydrated = useSyncExternalStore(noopSubscribe, () => true, () => false);
  const badgeDetail = hydrated ? badgeStatus.detail : undefined;

  // Header schedule actions (s24): a Scheduled Campaign changes its time or
  // unschedules; a held one (sent back to review with its time kept) only
  // unschedules.
  const isHeld = displayStatus === "pending_approval" && badgeStatus.key === "needs_review" && !!scheduledAt;
  const canChangeTime = badgeStatus.key === "scheduled" && !!scheduledAt;
  const canUnschedule = badgeStatus.key === "scheduled" || isHeld;

  // The re-review alert (s24, D5): what changed when this page made the edit,
  // or a held Campaign after a reload. The time is local, so it waits for
  // hydration.
  const heldDetail = hydrated ? formatScheduledDetail(scheduledAt) : undefined;
  const stillScheduled = heldDetail
    ? ` It stays scheduled for ${heldDetail}, but will not go out until you approve it.`
    : "";
  const reReviewText =
    displayStatus !== "pending_approval" || badgeStatus.key !== "needs_review"
      ? null
      : reReviewSubject
        ? `You changed ${reReviewSubject}, so this Campaign needs review again.${stillScheduled}`
        : isHeld && campaign.status === "pending_approval"
          ? `This Campaign changed after approval, so it needs review again.${stillScheduled}`
          : null;
  // The badge never carries the reason; the line under the title does, with
  // the publish job's own reason when it has one.
  const jobReason = campaign.publish_failure_reason?.trim();
  const failureReason =
    badgeStatus.key !== "failed" || campaign.status !== "failed"
      ? null
      : !campaign.publish_job
        ? "Writing failed. Delete this Campaign and start a new one from your notes."
        : `${
            hasPlatformResults(campaign.publish_job.error_details)
              ? "Publishing failed. Each post below says what went wrong, with its Retry."
              : "Publishing failed."
          }${jobReason ? ` ${jobReason}` : ""}`;
  const rawBlogHtml = campaign.blog_html ?? null;
  const isRoadmapSocialPost = !!campaign.roadmap_id && campaign.blog_html === null;
  const isSocialOnly = campaign.campaign_type === "social_only";
  const hideBlogSection = isRoadmapSocialPost || isSocialOnly;
  // Posts and the article change in every status but Rejected and Published,
  // and never while publishing or after writing failed (nothing to edit).
  const writingFailed = campaign.status === "failed" && !campaign.publish_job;
  const socialReadOnly =
    !POST_EDITABLE_STATUSES.has(displayStatus) ||
    !POST_EDITABLE_STATUSES.has(campaign.status) ||
    writingFailed ||
    badgeStatus.key === "publishing";
  const showBlogScroll = !!rawBlogHtml && !socialReadOnly && !campaign.article_id;
  useMeasuredHeightVar(blogScrollRef, "[data-editor-toolbar]", "--editor-toolbar-height", showBlogScroll);
  // The tray changes media wherever the server accepts media writes, Approved
  // and Scheduled included (an edit there sends the Campaign back to review);
  // it is read-only only while publishing, and once published or rejected.
  const publishLocked = badgeStatus.key === "publishing";
  const trayReadOnly =
    !MEDIA_EDITABLE_STATUSES.has(campaign.status) ||
    !MEDIA_EDITABLE_STATUSES.has(displayStatus) ||
    socialReadOnly ||
    publishLocked;
  // X and LinkedIn sections follow their leg, not their drafted text: while the
  // post can still change, a leg with empty text stays visible so its format
  // can be switched (UX review item 8). Shares the editors' query cache.
  // The same query also says which cards are included (s20), so it always runs.
  const { data: postFormatsData } = useCampaignPostFormats(campaign.id);
  const hasLeg = (platform: string) => (postFormatsData?.posts ?? []).some((p) => p.platform === platform);
  const showXSection = hideBlogSection ? !!campaign.x_post || (!socialReadOnly && hasLeg("x")) : true;

  // Shown post sections, in page order, as SocialPostEditors reports them.
  // Until it does, the X and LinkedIn rules above stand in.
  const showLinkedInSection = hideBlogSection
    ? !!campaign.linkedin_post || (!socialReadOnly && hasLeg("linkedin"))
    : true;
  const [reportedSections, setReportedSections] = useState<SocialSectionKey[] | null>(null);
  const visibleSections: SocialSectionKey[] =
    reportedSections ??
    [...(showXSection ? (["x"] as const) : []), ...(showLinkedInSection ? (["linkedin"] as const) : [])];

  // The Media tray always shows (kit 6.2): full width above the tabs on
  // desktop, the Media tab on mobile.
  const showMediaSlot = true;

  // The featured image, kept here so the tray's changes (make featured,
  // generate, replace) reach the posts without a page reload. A new server
  // value (router.refresh) replaces it.
  const [featured, setFeatured] = useState({ url: campaign.image_url, alt: campaign.image_alt ?? null });
  const [featuredFromProps, setFeaturedFromProps] = useState({ url: campaign.image_url, alt: campaign.image_alt });
  if (featuredFromProps.url !== campaign.image_url || featuredFromProps.alt !== campaign.image_alt) {
    setFeaturedFromProps({ url: campaign.image_url, alt: campaign.image_alt });
    setFeatured({ url: campaign.image_url, alt: campaign.image_alt ?? null });
  }
  // Every card has a mobile tab, so "Add {Platform}" stays reachable; "Posts
  // (n)" and the tray count only the platforms in this Campaign (s20).
  const isIncludedSection = (key: SocialSectionKey) =>
    postFormatsData?.posts.find((p) => p.platform === platformForSection(key))?.included !== false;
  const includedPlatforms = visibleSections.filter(isIncludedSection).map(platformForSection);

  // Desktop (md and up): "Article" and "Posts (n)" only when there is an article.
  const [desktopTab, setDesktopTab] = useState<DesktopTab>("article");
  const desktopTabs: TabItem<DesktopTab>[] = [
    { value: "article", label: "Article", panelId: ARTICLE_PANE_ID },
    { value: "posts", label: `Posts (${includedPlatforms.length})`, panelId: POSTS_PANE_ID },
  ];

  // Mobile (below md): "Article", "Media", then one tab per shown platform.
  // Panes are hidden with CSS only (never unmounted) so editor state and
  // imperative refs survive.
  const mobileTabs: TabItem<MobileTab>[] = [
    ...(!hideBlogSection ? [{ value: "article" as const, label: "Article", panelId: ARTICLE_PANE_ID }] : []),
    ...(showMediaSlot ? [{ value: "media" as const, label: "Media", panelId: MEDIA_PANE_ID }] : []),
    ...visibleSections.map((key) => ({ value: key, label: SECTION_LABELS[key], panelId: POSTS_PANE_ID })),
  ];
  // Opens on the article, else on the first post, else on Media.
  const defaultMobileTab: MobileTab | undefined = !hideBlogSection
    ? "article"
    : (visibleSections[0] ?? mobileTabs[0]?.value);
  const [mobileTab, setMobileTab] = useState<MobileTab | null>(null);
  const activeMobileTab: MobileTab | undefined =
    mobileTab && mobileTabs.some((t) => t.value === mobileTab) ? mobileTab : defaultMobileTab;
  const mobileSection = activeMobileTab ? sectionKeyOf(activeMobileTab) : null;

  // Which tab list names the panes, for assistive technology.
  const isDesktop = useSyncExternalStore(subscribeDesktop, isDesktopNow, () => true);

  // Post sections that are on the page and editable, so the publish footer
  // can link a not-ready platform to its post.
  const [editablePostSections, setEditablePostSections] = useState<string[]>([]);
  function goToPost(platform: string) {
    // Show the posts first: the Posts tab on desktop, the platform's tab on mobile.
    setDesktopTab("posts");
    const key = sectionKeyOf(platform);
    const shown = !!key && visibleSections.includes(key);
    // A platform with no tab of its own: the first platform tab on mobile,
    // then the top of the posts.
    if (shown) setMobileTab(key);
    else if (visibleSections[0]) setMobileTab(visibleSections[0]);
    requestAnimationFrame(() => {
      const behavior = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
      const found = document.getElementById(postSectionId(platform));
      // On mobile only a platform with its own tab shows its section.
      const section = found && (shown || isDesktopNow()) ? found : null;
      if (!section) {
        document.getElementById(POSTS_PANE_ID)?.scrollIntoView({ behavior, block: "start" });
        return;
      }
      section.scrollIntoView({ behavior, block: "start" });
      section.querySelector<HTMLElement>("textarea, input, button")?.focus({ preventScroll: true });
    });
  }

  const hasDesktopTabs = !hideBlogSection;
  const articleHidden = { mobile: activeMobileTab !== "article", desktop: desktopTab !== "article" };
  const postsHidden = {
    mobile: !mobileSection,
    desktop: hasDesktopTabs && desktopTab !== "posts",
  };
  const mediaHiddenOnMobile = activeMobileTab !== "media";

  // ARIA for a pane: the tab list in use at this width labels it.
  function paneAria(desktopTabValue: DesktopTab | null, mobileTabValue: MobileTab | null) {
    if (isDesktop) {
      return hasDesktopTabs && desktopTabValue
        ? { role: "tabpanel", "aria-labelledby": tabId(TABS_ID, desktopTabValue) }
        : {};
    }
    return mobileTabValue ? { role: "tabpanel", "aria-labelledby": tabId(MOBILE_TABS_ID, mobileTabValue) } : {};
  }

  const createdOn = hydrated ? shortDate(campaign.created_at) : null;
  const sourceLine = createdOn ? `${campaignSourceLabel(campaign)}, ${createdOn}` : campaignSourceLabel(campaign);
  const showVoiceMeta = !isSocialOnly && (!!campaign.voice_score || isLowConfidence);

  return (
    <SaveTrackerProvider tracker={saveTracker}>
      <PageHeader
        back={back}
        title={campaignPageTitle(campaign)}
        subtitle={sourceLine}
        status={
          <span className="inline-flex flex-wrap items-center gap-3">
            <StatusBadge domain="campaign" status={badgeStatus.key} detail={badgeDetail} size="md" />
            <SaveStatus tracker={saveTracker} />
          </span>
        }
        className={failureReason ? "mb-3" : undefined}
        actions={
          (displayStatus === "approved" && campaign.github_pr_url) || canUnschedule ? (
            <>
              {displayStatus === "approved" && campaign.github_pr_url && (
                <PullRequestLink href={campaign.github_pr_url} />
              )}
              {canChangeTime && (
                <Button
                  variant="secondary"
                  size="sm"
                  aria-expanded={showChangeTime}
                  aria-controls={CHANGE_TIME_ID}
                  disabled={isUnscheduling}
                  onClick={() => {
                    const willOpen = !showChangeTime;
                    setShowChangeTime(willOpen);
                    if (willOpen && scheduledAt) setChangeTimeAt(getLocalDateTimeString(asUtcDate(scheduledAt)));
                  }}
                >
                  Change time
                </Button>
              )}
              {canUnschedule && (
                <Button
                  variant="quiet"
                  size="sm"
                  loading={isUnscheduling}
                  loadingLabel="Unscheduling"
                  disabled={isChangingTime}
                  onClick={() => void handleUnschedule()}
                >
                  Unschedule
                </Button>
              )}
            </>
          ) : undefined
        }
        meta={
          showVoiceMeta ? (
            <>
              {campaign.voice_score && <VoiceFidelityBadge voiceScore={campaign.voice_score} />}
              {isLowConfidence && (
                <Link
                  href={`/clients/${campaign.client_id}/voice`}
                  aria-label={`View voice profile for ${clientName}, accuracy may vary due to limited samples`}
                  className="mt-1 flex items-center gap-1 text-xs text-graphite transition-colors duration-150 hover:text-ink"
                >
                  <Info size={12} aria-hidden="true" />
                  Voice profile built from limited samples, accuracy may vary.
                </Link>
              )}
            </>
          ) : undefined
        }
      />
      {failureReason && <p className="mb-8 text-sm text-danger">{failureReason}</p>}

      {canChangeTime && showChangeTime && (
        <div id={CHANGE_TIME_ID} className="mb-6 border border-border bg-paper">
          <SchedulePicker
            value={changeTimeAt}
            onChange={setChangeTimeAt}
            onConfirm={() => void handleChangeTime()}
            onCancel={() => setShowChangeTime(false)}
            confirmLabel="Change time"
            loadingLabel="Changing time"
            isSubmitting={isChangingTime}
          />
        </div>
      )}

      {reReviewText && (
        <InlineAlert tone="act" live={reReviewSubject !== null} className="mb-6">
          {reReviewText}
        </InlineAlert>
      )}

      {notes}

      {/* Mobile tab list (below md), kept in reach under the 56px top bar. */}
      {mobileTabs.length > 0 && activeMobileTab && (
        <div ref={mobileTabsBarRef} data-sticky-bar="top" className="sticky top-[var(--app-header-height)] z-30 mb-6 bg-paper md:hidden">
          <Tabs
            label="Campaign sections"
            idBase={MOBILE_TABS_ID}
            tabs={mobileTabs}
            value={activeMobileTab}
            onChange={setMobileTab}
          />
        </div>
      )}

      {/* Media slot: full width above the tabs on desktop, the Media tab on mobile. */}
      {showMediaSlot && (
        <div
          id={MEDIA_PANE_ID}
          {...(isDesktop ? {} : { role: "tabpanel", "aria-labelledby": tabId(MOBILE_TABS_ID, "media") })}
          className={cn("mb-8", mediaHiddenOnMobile && "max-md:hidden")}
        >
          <MediaTray
            campaignId={campaign.id}
            hasArticle={!hideBlogSection}
            featuredUrl={featured.url}
            featuredAlt={featured.alt}
            onFeaturedChange={(url, alt) => setFeatured({ url, alt })}
            imageRegenCount={campaign.image_regen_count}
            readOnly={trayReadOnly}
            altEditable={!publishLocked}
            includedPlatforms={includedPlatforms}
            isGenerating={jobIsActive}
            jobErrorDetails={jobErrorDetails ?? null}
            onCampaignChanged={(status) => followStatus("the media", status)}
          />
        </div>
      )}

      {/* Desktop tabs, only when the Campaign has an article. */}
      {hasDesktopTabs && (
        <Tabs
          label="Campaign sections"
          idBase={TABS_ID}
          tabs={desktopTabs}
          value={desktopTab}
          onChange={setDesktopTab}
          className="mb-8 max-md:hidden"
        />
      )}

      {/* Room below the last section for the fixed publish bar: its measured height
          (--sticky-bottom, which grows when the destination chips wrap on a phone)
          plus a gap, never less than the old 6rem, so the last controls can always
          scroll clear of the bar (WCAG 2.4.11). */}
      <div className="space-y-8 pb-[max(6rem,calc(var(--sticky-bottom,0px)+2rem))]">
        {!hideBlogSection && (
          <section
            id={ARTICLE_PANE_ID}
            {...paneAria("article", "article")}
            className={cn(
              "space-y-6",
              articleHidden.mobile && "max-md:hidden",
              articleHidden.desktop && "md:hidden",
            )}
          >
            {campaign.article_id && (
              <div className="flex items-center justify-between gap-3 border border-ink bg-highlighter px-4 py-3">
                <div className="flex items-center gap-2 min-w-0">
                  <BookOpen className="size-4 shrink-0 text-ink" aria-hidden="true" />
                  <p className="font-mono text-xs text-ink truncate">
                    Live in the Blog. Content edits go here.
                  </p>
                </div>
                <Link
                  href={`/articles/${campaign.article_id}`}
                  className={cn(
                    "shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-ink",
                    "bg-ink text-white hover:bg-white hover:text-ink transition-colors duration-150",
                  )}
                >
                  Edit article
                  <ArrowRight className="size-3" aria-hidden="true" />
                </Link>
              </div>
            )}
            <div className="border border-border">
              <div className="px-6 py-4 border-b border-border">
                <h2 className="font-mono text-xs text-graphite uppercase tracking-wider">
                  Article (HTML)
                </h2>
              </div>
              {rawBlogHtml ? (
                (!socialReadOnly && !campaign.article_id) ? (
                  <div
                    ref={blogScrollRef}
                    data-blog-scroll=""
                    // scroll-pt: the editor's sticky mobile toolbar, measured into
                    // --editor-toolbar-height, so focus is never under it (WCAG 2.4.11).
                    className="max-md:max-h-[60dvh] max-md:overflow-y-auto max-md:scroll-pt-[var(--editor-toolbar-height,0px)]"
                  >
                    <BlogEditor
                      initialHtml={rawBlogHtml}
                      campaignId={campaign.id}
                      clientId={campaign.client_id}
                      readOnly={false}
                      onSaved={(saved) => followStatus("the article", saved.status)}
                    />
                  </div>
                ) : (
                  <BlogHtmlRenderer
                    html={rawBlogHtml}
                    className="p-6 prose prose-sm max-w-none font-sans text-ink prose-headings:font-display prose-headings:text-ink prose-a:text-ink prose-a:underline max-md:prose-table:block max-md:prose-table:overflow-x-auto max-md:break-words"
                  />
                )
              ) : (
                <div className="p-6">
                  <GeneratingPlaceholder lines={8} />
                </div>
              )}
            </div>
          </section>
        )}

        <div
          id={POSTS_PANE_ID}
          {...paneAria("posts", mobileSection)}
          className={cn(
            "border border-border",
            // 16px textareas on mobile so iOS does not zoom on focus.
            "max-md:[&_textarea]:text-base",
            postsHidden.mobile && "max-md:hidden",
            postsHidden.desktop && "md:hidden",
            mobileSection && SECTION_ONLY_CLASS[mobileSection],
          )}
        >
          <div className="p-6">
            <SocialPostEditors
              campaignId={campaign.id}
              initialXPost={campaign.x_post ?? null}
              initialLinkedInPost={campaign.linkedin_post ?? null}
              initialInstagramCaption={campaign.instagram_caption ?? null}
              initialFacebookPost={campaign.facebook_post ?? null}
              initialThreadsPost={campaign.threads_post ?? null}
              readOnly={socialReadOnly}
              showXSection={showXSection}
              showLinkedInSection={showLinkedInSection}
              metaContext={(!socialReadOnly || !!(campaign.instagram_caption || campaign.facebook_post || campaign.threads_post)) ? metaContext : undefined}
              hasFeaturedImage={!!featured.url}
              clientId={campaign.client_id}
              campaignStatus={badgeStatus}
              onEditableSectionsChange={setEditablePostSections}
              onVisibleSectionsChange={setReportedSections}
              onPostSaved={(platform, status) => followStatus(`the ${platformName(platform)} post`, status)}
              publishJob={campaign.publish_job ?? null}
              onRetrySettled={refreshCampaignViews}
            />
          </div>
        </div>
      </div>

      <ApprovalPanel
        campaign={{ ...campaign, status: displayStatus }}
        onOptimisticStatus={setDisplayStatus}
        jobIsActive={jobIsActive}
        editablePostSections={editablePostSections}
        onGoToPost={goToPost}
      />
    </SaveTrackerProvider>
  );
}

/** Text still being written: the status line names the work (Writing), not a load. */
function GeneratingPlaceholder({ lines, message = "Writing the article" }: { lines: number; message?: string }) {
  return (
    <SkeletonGroup label="Campaign" message={message}>
      <SkeletonText lines={lines} />
    </SkeletonGroup>
  );
}
