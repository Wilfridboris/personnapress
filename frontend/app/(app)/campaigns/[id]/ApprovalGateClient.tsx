"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { postFormatsKey, useCampaignPostFormats } from "@/hooks/useCampaignPostFormats";
import { campaignMediaKey } from "@/hooks/useCampaignMedia";
import { BlogEditor } from "@/components/campaigns/BlogEditor";
import { BlogHtmlRenderer } from "@/components/ui/BlogHtmlRenderer";
import { ImagePanel } from "@/components/campaigns/ImagePanel";
import { SocialPostEditors } from "@/components/campaigns/SocialPostEditors";
import { VoiceFidelityBadge } from "@/components/campaigns/VoiceFidelityBadge";
import { useRouter } from "next/navigation";
import { ApprovalPanel } from "./approval-panel";
import { RetryPanel } from "@/components/publishing/RetryPanel";
import { isPublishJobOpen } from "@/lib/publishJob";
import { postSectionId } from "@/lib/publishReadiness";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { PullRequestLink } from "@/components/campaigns/PullRequestLink";
import { campaignDisplayStatus } from "@/lib/status";
import { BookOpen, ArrowRight, Info } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClientStore } from "@/lib/stores/useClientStore";
import { publishingApi } from "@/lib/api";
import type { Campaign, CampaignStatus } from "@/lib/types";
import type { BlogEditorHandle } from "@/components/campaigns/BlogEditor";
import type { SocialPostEditorsHandle } from "@/components/campaigns/SocialPostEditors";

interface ApprovalGateClientProps {
  campaign: Campaign;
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

type MobileTab = "blog" | "x" | "linkedin" | "image";

const MOBILE_TAB_LABELS: Record<MobileTab, string> = {
  blog: "Blog",
  x: "X",
  linkedin: "LinkedIn",
  image: "Image",
};

// Panes each tab reveals on mobile. X and LinkedIn share the social pane.
const MOBILE_TAB_PANE: Record<MobileTab, string> = {
  blog: "approval-pane-blog",
  x: "approval-pane-social",
  linkedin: "approval-pane-social",
  image: "approval-pane-image",
};

// Static class names so Tailwind can detect them.
const MOBILE_TAB_GRID_COLS: Record<number, string> = {
  1: "grid-cols-1",
  2: "grid-cols-2",
  3: "grid-cols-3",
  4: "grid-cols-4",
};

function getCampaignTitle(campaign: Campaign): string {
  if (campaign.blog_html) return "Campaign";
  if (campaign.roadmap_id || campaign.campaign_type === "social_only") {
    return "Social Campaign";
  }
  return "Generating...";
}

export function ApprovalGateClient({ campaign, jobErrorDetails, jobIsActive = false }: ApprovalGateClientProps) {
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
  // X and LinkedIn sections follow their leg, not their drafted text: while the
  // post can still change, a leg with empty text stays visible so its format
  // can be switched (UX review item 8). Shares the editors' query cache.
  // Only read when that rule applies (a social campaign whose posts can change).
  const { data: postFormatsData } = useCampaignPostFormats(campaign.id, hideBlogSection && !socialReadOnly);
  const hasLeg = (platform: string) => (postFormatsData?.posts ?? []).some((p) => p.platform === platform);
  const showXSection = hideBlogSection ? !!campaign.x_post || (!socialReadOnly && hasLeg("x")) : true;

  // Mobile (< md) tab strip: one pane visible at a time. Panes are hidden with
  // CSS only (never unmounted) so editor state and imperative refs survive.
  const mobileTabs: MobileTab[] = [
    ...(!hideBlogSection ? (["blog"] as const) : []),
    ...(showXSection ? (["x"] as const) : []),
    "linkedin" as const,
    ...(!isRoadmapSocialPost ? (["image"] as const) : []),
  ];
  // The second social tab hosts LinkedIn plus the Meta sections; when the
  // campaign has no LinkedIn section it is labelled "Social" instead.
  const showLinkedInSection = hideBlogSection
    ? !!campaign.linkedin_post || (!socialReadOnly && hasLeg("linkedin"))
    : true;
  const linkedInTabLabel = showLinkedInSection ? MOBILE_TAB_LABELS.linkedin : "Social";
  const [mobileTab, setMobileTab] = useState<MobileTab>(mobileTabs[0]);
  const activeMobileTab: MobileTab = mobileTabs.includes(mobileTab) ? mobileTab : mobileTabs[0];
  const mobileTabRefs = useRef<Partial<Record<MobileTab, HTMLButtonElement | null>>>({});

  function handleMobileTabKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>) {
    const currentIndex = mobileTabs.indexOf(activeMobileTab);
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % mobileTabs.length;
    else if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + mobileTabs.length) % mobileTabs.length;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = mobileTabs.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    const nextTab = mobileTabs[nextIndex];
    setMobileTab(nextTab);
    mobileTabRefs.current[nextTab]?.focus();
  }

  // Post sections that are on the page and editable, so the publish footer
  // can link a not-ready platform to its post.
  const [editablePostSections, setEditablePostSections] = useState<string[]>([]);
  function goToPost(platform: string) {
    // On mobile the section lives in a tab pane: show that pane first.
    setMobileTab(platform === "x" && mobileTabs.includes("x") ? "x" : "linkedin");
    requestAnimationFrame(() => {
      const section = document.getElementById(postSectionId(platform));
      section?.scrollIntoView({ behavior: "smooth", block: "start" });
      section?.querySelector<HTMLElement>("textarea, input, button")?.focus({ preventScroll: true });
    });
  }

  const blogPaneHidden = activeMobileTab !== "blog";
  const imagePaneHidden = activeMobileTab !== "image";
  const socialPaneHidden = activeMobileTab !== "x" && activeMobileTab !== "linkedin";

  return (
    <>
      {/* Header with optimistic status badge */}
      <header className="mb-8">
        <div className="flex items-start justify-between gap-4 mb-3">
          <h1 className="font-display text-3xl font-bold text-ink text-balance leading-tight">
            {getCampaignTitle(campaign)}
          </h1>
          <div className="flex items-center gap-2 shrink-0 mt-1">
            {displayStatus === "approved" && campaign.github_pr_url && (
              <PullRequestLink href={campaign.github_pr_url} />
            )}
            {isEditableApproved && (
              <button
                type="button"
                onClick={() => setIsEditing((v) => !v)}
                className="inline-flex items-center px-3 py-1 text-xs font-mono uppercase tracking-wider border border-ink bg-paper text-ink shadow-[2px_2px_0px_#111111] hover:bg-ink hover:text-paper transition-colors focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                {isEditing ? "Done editing" : "Edit"}
              </button>
            )}
            <StatusBadge domain="campaign" status={badgeStatus.key} detail={badgeDetail} size="md" />
          </div>
        </div>
        {failureReason && <p className="text-sm text-danger mb-2">{failureReason}</p>}
        <p className="text-sm text-graphite font-mono">
          Created{" "}
          {new Date(campaign.created_at).toLocaleDateString("en-US", {
            month: "long",
            day: "numeric",
            year: "numeric",
          })}
        </p>
        {!isSocialOnly && (campaign.voice_score || isLowConfidence) && (
          <div className="mt-3">
            {campaign.voice_score && (
              <VoiceFidelityBadge voiceScore={campaign.voice_score} />
            )}
            {isLowConfidence && (
              <Link
                href={`/clients/${campaign.client_id}/voice`}
                aria-label={`View voice profile for ${clientName}, accuracy may vary due to limited samples`}
                className="flex items-center gap-1 text-xs text-[#555555] hover:text-[#111111] transition-colors duration-150 mt-1 focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-1"
              >
                <Info size={12} aria-hidden="true" />
                Voice profile built from limited samples, accuracy may vary.
              </Link>
            )}
          </div>
        )}
      </header>

      {/* Mobile tab strip (< md only) */}
      <div
        role="tablist"
        aria-label="Campaign sections"
        className={cn(
          "md:hidden grid border-b border-[#111111] mb-6",
          // Stays reachable under the 56px mobile top bar while panes scroll.
          "sticky top-14 z-30 bg-[#FFFFFF]",
          MOBILE_TAB_GRID_COLS[mobileTabs.length],
        )}
      >
        {mobileTabs.map((tab) => {
          const selected = tab === activeMobileTab;
          return (
            <button
              key={tab}
              ref={(el) => {
                mobileTabRefs.current[tab] = el;
              }}
              type="button"
              role="tab"
              id={`approval-tab-${tab}`}
              aria-selected={selected}
              aria-controls={MOBILE_TAB_PANE[tab]}
              tabIndex={selected ? 0 : -1}
              onClick={() => setMobileTab(tab)}
              onKeyDown={handleMobileTabKeyDown}
              className={cn(
                "min-h-[44px] rounded-none px-2 font-mono text-xs uppercase tracking-wider transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset",
                selected
                  ? "bg-[#111111] text-white focus-visible:ring-white"
                  : "bg-[#FFFFFF] text-[#111111] focus-visible:ring-[#111111]",
              )}
            >
              {tab === "linkedin" ? linkedInTabLabel : MOBILE_TAB_LABELS[tab]}
            </button>
          );
        })}
      </div>

      {/* Content grid */}
      <div className={
        hideBlogSection
          ? "grid grid-cols-1 lg:grid-cols-2 gap-8 pb-24"
          : "grid grid-cols-1 lg:grid-cols-5 gap-8 pb-24"
      }>
        {!hideBlogSection && (
          <section
            id="approval-pane-blog"
            role="tabpanel"
            aria-labelledby="approval-tab-blog"
            className={cn("lg:col-span-3 space-y-6", blogPaneHidden && "max-md:hidden")}
          >
            {campaign.article_id && (
              <div className="flex items-center justify-between gap-3 border border-[#111111] bg-[#FFF1B8] px-4 py-3">
                <div className="flex items-center gap-2 min-w-0">
                  <BookOpen className="size-4 shrink-0 text-[#111111]" aria-hidden="true" />
                  <p className="font-mono text-xs text-[#111111] truncate">
                    Live in headless blog. Content edits go here.
                  </p>
                </div>
                <Link
                  href={`/articles/${campaign.article_id}`}
                  className={cn(
                    "shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium border border-[#111111]",
                    "bg-[#111111] text-white hover:bg-white hover:text-[#111111] transition-colors duration-150",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-1"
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
                  Blog Post (HTML)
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

        <aside
          className={cn(
            "lg:col-span-2 space-y-8",
            imagePaneHidden && socialPaneHidden && "max-md:hidden",
          )}
        >
          {!isRoadmapSocialPost && (
            <div
              id="approval-pane-image"
              role="tabpanel"
              aria-labelledby="approval-tab-image"
              className={cn(imagePaneHidden && "max-md:hidden")}
            >
              <ImagePanel
                campaignId={campaign.id}
                clientId={campaign.client_id}
                imageUrl={campaign.image_url}
                imageAlt={campaign.image_alt ?? undefined}
                imageRegenCount={campaign.image_regen_count}
                jobErrorDetails={jobErrorDetails ?? null}
                isGenerating={jobIsActive}
              />
            </div>
          )}
          <div
            id="approval-pane-social"
            role="tabpanel"
            aria-labelledby={activeMobileTab === "x" ? "approval-tab-x" : "approval-tab-linkedin"}
            className={cn(
              "border border-border",
              // 16px textareas on mobile so iOS does not zoom on focus.
              "max-md:[&_textarea]:text-base",
              socialPaneHidden && "max-md:hidden",
              activeMobileTab === "x" &&
                "max-md:[&_[data-social-section]:not([data-social-section=x])]:hidden",
              // Only hide X here when it has its own tab; otherwise (e.g. a
              // non-feed X draft on a social-only campaign) it stays reachable.
              activeMobileTab === "linkedin" && showXSection &&
                "max-md:[&_[data-social-section=x]]:hidden",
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
                imageUrl={isRoadmapSocialPost ? (campaign.image_url ?? null) : null}
                hasFeaturedImage={!!campaign.image_url}
                onEditableSectionsChange={setEditablePostSections}
              />
            </div>
          </div>
        </aside>
      </div>

      {(displayStatus === "failed" || displayStatus === "partially_published") && campaign.publish_job && (
        <RetryPanel
          campaign={campaign}
          jobId={campaign.publish_job.id}
          publishRunning={isPublishJobOpen(campaign.publish_job)}
          jobErrorDetails={parseErrorDetails(campaign.publish_job.error_details)}
          attemptCount={campaign.publish_job.attempt_count}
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

function GeneratingPlaceholder({ lines }: { lines: number }) {
  return (
    <div className="space-y-2 animate-pulse">
      {Array.from({ length: lines }).map((_, i) => (
        <div
          key={i}
          className="relative overflow-hidden h-3 bg-border rounded-none"
          style={{ width: `${60 + (i % 3) * 15}%` }}
        >
          <div className="absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-paper/60 to-transparent animate-[shimmer_2s_infinite]" />
        </div>
      ))}
    </div>
  );
}
