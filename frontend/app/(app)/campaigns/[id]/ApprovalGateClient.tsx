"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { BlogHtmlRenderer } from "@/components/ui/BlogHtmlRenderer";
import { MediaTray } from "@/components/campaigns/MediaTray";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import type { SocialSectionKey } from "@/components/campaigns/SocialPostEditors";
import { platformForSection } from "@/lib/destinationCard";
import { VoiceFidelityBadge } from "@/components/campaigns/VoiceFidelityBadge";
import { useRouter } from "next/navigation";
import { ApprovalPanel } from "./approval-panel";
import { RetryPanel } from "@/components/publishing/RetryPanel";
import { isPublishJobOpen } from "@/lib/publishJob";
import { postSectionId } from "@/lib/publishReadiness";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import type { PageHeaderBack } from "@/components/ui/PageHeader";
import { Tabs, tabId } from "@/components/ui/Tabs";
import type { TabItem } from "@/components/ui/Tabs";
import { asUtcDate } from "@/lib/utcDate";
import { SkeletonGroup, SkeletonText } from "@/components/ui/Skeleton";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { campaignDisplayStatus } from "@/lib/status";
import { BookOpen, ArrowRight, Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClientStore } from "@/lib/stores/useClientStore";
import { publishingApi } from "@/lib/api";
import type { Campaign, CampaignStatus } from "@/lib/types";
import type { BlogEditorHandle } from "@/components/campaigns/BlogEditor";
import type { SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";
import { campaignPageTitle } from "@/lib/campaignTitle";

interface ApprovalGateClientProps {
  campaign: Campaign;
  /** The header's back link. */
  back?: PageHeaderBack;
  /** Notes shown under the header (published note, clip origin). */
  notes?: ReactNode;
  jobErrorDetails?: string | null;
  jobIsActive?: boolean;
}

function parseErrorDetails(raw: string | null | undefined): Record<string, string> | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Record<string, string>;
  } catch {
    return null;
  }
}

/** True when error_details parses to a non-empty plain object (per-platform results). */
function hasErrorDetails(raw: string | null | undefined): boolean {
  const parsed: unknown = (() => {
    try {
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  })();
  return (
    typeof parsed === "object" && parsed !== null && !Array.isArray(parsed) && Object.keys(parsed).length > 0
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

/** "From a clip", "From Plan My Week" or "From notes". */
export function campaignSourceLabel(campaign: Pick<Campaign, "origin" | "roadmap_id">): string {
  if (campaign.origin?.type === "clip") return "From a clip";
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

/** Statuses whose media the server lets change (backend `_EDITABLE_STATUSES`). */
const MEDIA_EDITABLE_STATUSES: ReadonlySet<CampaignStatus> = new Set<CampaignStatus>([
  "pending_approval",
  "approved",
  "failed",
  "partially_published",
]);

const TABS_ID = "campaign";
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
  const blogEditorRef = useRef<BlogEditorHandle>(null);
  const socialEditorsRef = useRef<SocialPostEditorsHandle>(null);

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
  const [isEditing, setIsEditing] = useState(false);

  // Sync to server ground truth for terminal states so router.refresh() propagates
  // without requiring a full page reload (e.g. failed publish, successful retry).
  useEffect(() => {
    if (
      campaign.status === "failed" ||
      campaign.status === "published" ||
      campaign.status === "partially_published"
    ) {
      setDisplayStatus(campaign.status);
    }
  }, [campaign.status]);

  // The detail response carries no generation status; an active job means
  // Writing, unless the Campaign already failed (a job id left in the URL).
  const generationFailed = campaign.status === "failed" || displayStatus === "failed";
  const badgeStatus = campaignDisplayStatus({
    ...campaign,
    status: displayStatus,
    generation_job_status: jobIsActive && !generationFailed ? "in_progress" : campaign.generation_job_status,
  });
  // The scheduled time is formatted in the browser's timezone: render it only
  // after hydration so the server and first client render match.
  const hydrated = useSyncExternalStore(noopSubscribe, () => true, () => false);
  const badgeDetail = hydrated ? badgeStatus.detail : undefined;
  // The badge never carries the reason; the line under the title does.
  const failureReason =
    badgeStatus.key !== "failed" || campaign.status !== "failed"
      ? null
      : !campaign.publish_job
        ? "Writing failed. Delete this Campaign and start a new one from your notes."
        : hasErrorDetails(campaign.publish_job.error_details)
          ? "Publishing failed. See what went wrong and retry below."
          : "Publishing failed.";
  const isPending = displayStatus === "pending_approval" && campaign.status === "pending_approval";
  const isEditableApproved = displayStatus === "approved" && campaign.status !== "published";
  const rawBlogHtml = campaign.blog_html ?? null;
  const isRoadmapSocialPost = !!campaign.roadmap_id && campaign.blog_html === null;
  const isSocialOnly = campaign.campaign_type === "social_only";
  const hideBlogSection = isRoadmapSocialPost || isSocialOnly;
  const socialReadOnly = !isPending && !isEditing;
  // The tray changes media only where the server accepts media writes and the
  // posts can change now; Generate and Make featured have no server status
  // check, so a scheduled or publishing Campaign stays read-only here too.
  const publishLocked = badgeStatus.key === "publishing" || badgeStatus.key === "scheduled";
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
    <>
      <PageHeader
        back={back}
        title={campaignPageTitle(campaign)}
        subtitle={sourceLine}
        status={<StatusBadge domain="campaign" status={badgeStatus.key} detail={badgeDetail} size="md" />}
        className={failureReason ? "mb-3" : undefined}
        actions={
          (displayStatus === "approved" && campaign.github_pr_url) || isEditableApproved ? (
            <>
              {displayStatus === "approved" && campaign.github_pr_url && (
                <PullRequestLink href={campaign.github_pr_url} />
              )}
              {isEditableApproved && (
                <Button variant="secondary" size="sm" onClick={() => setIsEditing((v) => !v)}>
                  {isEditing ? "Done editing" : "Edit"}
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

      {notes}

      {/* Mobile tab list (below md), kept in reach under the 56px top bar. */}
      {mobileTabs.length > 0 && activeMobileTab && (
        <Tabs
          label="Campaign sections"
          idBase={MOBILE_TABS_ID}
          tabs={mobileTabs}
          value={activeMobileTab}
          onChange={setMobileTab}
          className="sticky top-14 z-30 mb-6 bg-paper md:hidden"
        />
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

      <div className="space-y-8 pb-24">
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
                ((isPending || isEditing) && !campaign.article_id) ? (
                  <div className="max-md:max-h-[60dvh] max-md:overflow-y-auto">
                    <BlogEditor
                      ref={blogEditorRef}
                      initialHtml={rawBlogHtml}
                      campaignId={campaign.id}
                      clientId={campaign.client_id}
                      readOnly={false}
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
              ref={socialEditorsRef}
              campaignId={campaign.id}
              initialXPost={campaign.x_post ?? null}
              initialLinkedInPost={campaign.linkedin_post ?? null}
              initialInstagramCaption={campaign.instagram_caption ?? null}
              initialFacebookPost={campaign.facebook_post ?? null}
              initialThreadsPost={campaign.threads_post ?? null}
              readOnly={socialReadOnly}
              showXSection={showXSection}
              showLinkedInSection={showLinkedInSection}
              metaContext={(isPending || isEditing || !!(campaign.instagram_caption || campaign.facebook_post || campaign.threads_post)) ? metaContext : undefined}
              hasFeaturedImage={!!featured.url}
              clientId={campaign.client_id}
              campaignStatus={badgeStatus}
              onEditableSectionsChange={setEditablePostSections}
              onVisibleSectionsChange={setReportedSections}
            />
          </div>
        </div>
      </div>

      {(displayStatus === "failed" || displayStatus === "partially_published") && campaign.publish_job && (
        <RetryPanel
          campaign={campaign}
          jobId={campaign.publish_job.id}
          publishRunning={isPublishJobOpen(campaign.publish_job)}
          jobErrorDetails={parseErrorDetails(campaign.publish_job.error_details)}
          attemptCount={campaign.publish_job.attempt_count}
          excludedPlatforms={
            postFormatsData
              ? postFormatsData.posts.filter((p) => p.included === false).map((p) => p.platform)
              : (campaign.excluded_platforms ?? [])
          }
          onRetryActive={() => {
            // Story 29.11 (29.3 deferral): refresh the leg states as the retry
            // starts and while it runs, so the video status line shows at once.
            void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
          }}
          onRetrySuccess={() => {
            // FN-7: a settled retry also refreshes the readiness verdict and media pool.
            void queryClient.invalidateQueries({ queryKey: postFormatsKey(campaign.id) });
            void queryClient.invalidateQueries({ queryKey: campaignMediaKey(campaign.id) });
            router.refresh();
          }}
        />
      )}

      <ApprovalPanel
        campaign={{ ...campaign, status: displayStatus }}
        blogEditorRef={blogEditorRef}
        socialEditorsRef={socialEditorsRef}
        onOptimisticStatus={setDisplayStatus}
        jobIsActive={jobIsActive}
        editablePostSections={editablePostSections}
        onGoToPost={goToPost}
      />
    </>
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
