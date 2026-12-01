"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight, ChevronLeft, ChevronRight, ImageOff, Loader2, Map as MapIcon, Plus } from "lucide-react";
import { useCampaigns } from "@/hooks/useCampaigns";
import { usePlatformConnections } from "@/hooks/usePlatformConnections";
import { useClientStore } from "@/lib/stores/useClientStore";
import { useUIStore } from "@/lib/stores/useUIStore";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Skeleton } from "@/components/ui/Skeleton";
import { PlatformIcon } from "@/components/ui/PlatformIcon";
import { extractTitle } from "@/lib/utils";
import type { Campaign } from "@/lib/types";
import { RevoiceButton } from "@/components/campaigns/RevoiceButton";

const FILTER_OPTIONS = [
  { value: "", label: "All" },
  { value: "pending_approval", label: "Pending Approval" },
  { value: "approved", label: "Approved" },
  { value: "published", label: "Published" },
  { value: "rejected", label: "Rejected" },
  { value: "failed", label: "Failed" },
];

const DATE_FORMAT = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" });

function formatDate(dateStr: string): string {
  return DATE_FORMAT.format(new Date(dateStr));
}

export function CampaignList({ basePath = "/dashboard" }: { basePath?: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const clientsFailed = useClientStore((s) => s.loadFailed);
  const isMobileDrawerOpen = useUIStore((s) => s.isMobileDrawerOpen);

  const status = searchParams.get("status") ?? "";
  const page = parseInt(searchParams.get("page") ?? "1", 10) || 1;

  const { data, isLoading: isFetchingFirst, isError } = useCampaigns({ clientId: activeClientId, status: status || undefined, page });
  // Until the active Client is known the query is disabled, which TanStack Query
  // does not call loading: without this the empty state shows for a moment.
  const isLoading = isFetchingFirst || (!activeClientId && !isInitialized);
  const failed = isError || (clientsFailed && !activeClientId);
  const { data: connectionsData } = usePlatformConnections(activeClientId);

  const connectedPlatforms = (connectionsData?.items ?? [])
    .filter((c) => c.connected)
    .map((c) => c.platform);

  const campaigns = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.ceil(total / 20);

  function setFilter(newStatus: string) {
    const params = new URLSearchParams(searchParams.toString());
    if (newStatus) params.set("status", newStatus);
    else params.delete("status");
    params.set("page", "1");
    router.push(`${basePath}?${params.toString()}`);
  }

  function goToPage(n: number) {
    const params = new URLSearchParams(searchParams.toString());
    params.set("page", String(n));
    router.push(`${basePath}?${params.toString()}`);
  }

  return (
    <div>
      {/* Filter tabs */}
      <nav role="tablist" className="flex border-b border-border mb-6 overflow-x-auto">
        {FILTER_OPTIONS.map((opt) => {
          const isActive = opt.value === status;
          return (
            <button
              key={opt.value}
              role="tab"
              aria-selected={isActive}
              onClick={() => setFilter(opt.value)}
              className={`px-4 py-2 text-sm font-body whitespace-nowrap transition-colors max-md:min-h-[44px] ${
                isActive
                  ? "border-b-2 border-ink text-ink font-medium -mb-px"
                  : "text-graphite hover:text-ink"
              }`}
            >
              {opt.label}
            </button>
          );
        })}
      </nav>

      {/* Loading skeletons */}
      {isLoading && (
        <div className="border border-border divide-y divide-border" aria-label="Loading campaigns">
          {Array.from({ length: 20 }).map((_, i) => (
            <div key={i} className="flex flex-col gap-2 p-5 md:flex-row md:items-center md:justify-between">
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-3/5" />
                <Skeleton className="h-3 w-1/4" />
              </div>
              <div className="flex items-center gap-4 md:ml-4">
                <Skeleton className="h-5 w-24" />
                <Skeleton className="h-3 w-20" />
              </div>
            </div>
          ))}
        </div>
      )}

      {!isLoading && failed && campaigns.length === 0 && (
        <p role="alert" className="border border-border p-8 text-center text-sm text-ink">
          Campaigns could not be loaded. Refresh the page to try again.
        </p>
      )}

      {/* Empty state */}
      {!isLoading && !failed && campaigns.length === 0 && (
        <div className="border border-border p-8 md:p-16 text-center">
          <h2 className="font-display text-xl font-bold text-ink mb-2">No campaigns yet.</h2>
          <p className="text-sm text-graphite font-body mb-6">
            Start with a Brain Dump and publish your first post.
          </p>
          <Link
            href="/campaigns/new"
            className="inline-flex items-center gap-2 bg-ink text-paper text-sm font-medium px-6 py-3 hover:bg-graphite transition-colors shadow-[4px_4px_0px_0px_var(--color-ink)] hover:shadow-none"
          >
            New Campaign
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
          {/* Mobile-only floating New Campaign button: only for a truly empty
              account view (not a filtered or out-of-range page), and hidden
              while the mobile nav drawer is open so it never floats above it. */}
          {!status && page === 1 && !isMobileDrawerOpen && (
          <Link
            href="/campaigns/new"
            className="md:hidden fixed bottom-[calc(1.5rem+env(safe-area-inset-bottom))] right-4 z-40 inline-flex items-center justify-center h-11 w-11 min-h-[44px] min-w-[44px] rounded-none bg-ink text-paper hover:bg-graphite active:bg-graphite transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
          >
            <Plus className="size-5" aria-hidden="true" />
            <span className="sr-only">New Campaign</span>
          </Link>
          )}
        </div>
      )}

      {/* Campaign rows */}
      {!isLoading && campaigns.length > 0 && (
        <div className="border border-border divide-y divide-border max-md:border-0 max-md:divide-y-0 max-md:flex max-md:flex-col max-md:gap-3">
          {campaigns.map((campaign: Campaign) => {
            const title = campaign.blog_html
              ? extractTitle(campaign.blog_html)
              : (campaign.origin?.title || null) ??
                (campaign.x_post ? campaign.x_post.slice(0, 60) + (campaign.x_post.length > 60 ? "…" : "") : null) ??
                (campaign.linkedin_post ? campaign.linkedin_post.slice(0, 60) + (campaign.linkedin_post.length > 60 ? "…" : "") : null) ??
                "Untitled post";
            return (
              <div
                key={campaign.id}
                className="flex flex-col gap-2 p-5 hover:bg-ink/5 transition-colors cursor-pointer group md:flex-row md:items-center md:justify-between max-md:w-full max-md:border max-md:border-border max-md:p-4 max-md:gap-0"
                onClick={() => router.push(`/campaigns/${campaign.id}`)}
              >
                <div className="min-w-0 flex-1">
                  <p className="font-medium text-ink text-sm truncate mb-1">{title}</p>
                  <p className="text-xs text-graphite font-mono">{formatDate(campaign.created_at)}</p>
                </div>
                <div
                  data-testid="campaign-card-strip"
                  className="flex items-center gap-2 md:ml-4 max-md:justify-between max-md:border-t max-md:border-[#E5E5E5] max-md:pt-2 max-md:mt-2"
                  onClick={(e) => {
                    // Controls in the strip handle their own clicks; empty
                    // strip space still opens the campaign like the card.
                    if ((e.target as HTMLElement).closest("a,button")) e.stopPropagation();
                  }}
                >
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    {(campaign.generation_job_status === "pending" || campaign.generation_job_status === "in_progress") ? (
                      <span
                        role="status"
                        aria-label="Campaign is being generated"
                        className="inline-flex items-center gap-1.5 border border-ink/25 px-2 py-0.5 font-mono text-xs text-graphite"
                      >
                        <Loader2 className="size-3 animate-spin" aria-hidden="true" />
                        Generating
                      </span>
                    ) : (
                      <StatusBadge status={campaign.status} />
                    )}
                    {campaign.generation_job_status === "complete"
                      && !campaign.image_url
                      && !campaign.skip_image
                      && campaign.campaign_type !== "social_only" && (
                      <span
                        aria-label="Featured image could not be generated"
                        title="Featured image could not be generated"
                        className="inline-flex items-center gap-1 border border-[#E5E5E5] px-1.5 py-0.5 font-mono text-[10px] text-graphite/60"
                      >
                        <ImageOff className="size-3" aria-hidden="true" />
                        No image
                      </span>
                    )}
                    {campaign.roadmap_id && (
                      <Link
                        href={`/roadmap/${campaign.roadmap_id}/review`}
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 font-body text-xs uppercase tracking-[0.08em] text-graphite border border-[#E5E5E5] px-2 py-0.5 hover:text-ink hover:border-ink transition-colors max-md:relative max-md:after:absolute max-md:after:content-[''] max-md:after:inset-x-0 max-md:after:-inset-y-[14px]"
                        aria-label="View source roadmap"
                      >
                        <MapIcon className="size-3" aria-hidden="true" />
                        Roadmap
                      </Link>
                    )}
                    {(campaign.status === "approved" || campaign.status === "published") && (
                      <RevoiceButton
                        campaignId={campaign.id}
                        campaignTitle={extractTitle(campaign.blog_html) ?? "Untitled"}
                      />
                    )}
                    {campaign.status === "published" && (
                      <div className="flex items-center gap-1">
                        {connectedPlatforms.map((p) => (
                          <PlatformIcon key={p} platform={p} className="size-3.5 text-graphite" />
                        ))}
                        <span className="text-xs text-graphite font-mono ml-1">
                          {formatDate(campaign.updated_at)}
                        </span>
                      </div>
                    )}
                  </div>
                  {campaign.status === "failed" ? (
                    <Link
                      href={`/campaigns/${campaign.id}`}
                      onClick={(e) => e.stopPropagation()}
                      className="inline-flex items-center gap-1 text-xs font-mono text-danger underline underline-offset-2 hover:text-ink transition-colors shrink-0 max-md:min-h-[44px] max-md:px-2"
                    >
                      Retry <ArrowRight className="size-3 inline-block" aria-hidden="true" />
                    </Link>
                  ) : (
                    <Link
                      href={`/campaigns/${campaign.id}`}
                      onClick={(e) => e.stopPropagation()}
                      className="md:hidden inline-flex items-center gap-1.5 shrink-0 min-h-[44px] px-4 rounded-none bg-ink text-paper font-mono text-xs uppercase tracking-[0.08em] hover:bg-graphite active:bg-graphite transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                    >
                      Open<span className="sr-only">: {title}</span>
                      <ArrowRight className="size-3.5" aria-hidden="true" />
                    </Link>
                  )}
                  <ArrowRight className="hidden md:inline-block size-3.5 text-graphite opacity-0 group-hover:opacity-100 transition-opacity" aria-hidden="true" />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Pagination */}
      {!isLoading && totalPages > 1 && (
        <div className="flex items-center justify-between border-t border-border px-5 py-4">
          <button
            onClick={() => goToPage(page - 1)}
            disabled={page <= 1}
            className="inline-flex items-center gap-1 text-sm font-mono text-graphite hover:text-ink disabled:opacity-40 disabled:cursor-not-allowed transition-colors max-md:min-h-[44px] max-md:px-2"
          >
            <ChevronLeft className="size-3.5" aria-hidden="true" />
            Previous
          </button>
          <span className="text-xs font-mono text-graphite">
            Page {page} of {totalPages}
          </span>
          <button
            onClick={() => goToPage(page + 1)}
            disabled={page >= totalPages}
            className="inline-flex items-center gap-1 text-sm font-mono text-graphite hover:text-ink disabled:opacity-40 disabled:cursor-not-allowed transition-colors max-md:min-h-[44px] max-md:px-2"
          >
            Next
            <ChevronRight className="size-3.5" aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  );
}
