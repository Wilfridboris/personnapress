"use client";

import { useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useCampaigns } from "@/hooks/useCampaigns";
import { useClientStore } from "@/lib/stores/useClientStore";
import { Button } from "@/components/ui/Button";
import { SkeletonGroup, SkeletonRow } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { CreateChoices } from "@/components/create/CreateChoices";
import { CampaignRow } from "@/components/campaigns/CampaignRow";
import { ContentFilters, type ContentFilterKey } from "@/components/campaigns/ContentFilters";
import {
  FORMAT_FILTERS,
  PLATFORM_FILTERS,
  SOURCE_FILTERS,
  hasActiveFilters,
  optionValue,
  statusFilterValue,
} from "@/lib/contentList";

export const CONTENT_PAGE_SIZE = 20;

// The URL keys the list owns; anything else in the query string is kept.
const FILTER_KEYS: ContentFilterKey[] = ["status", "platform", "post_format", "source", "q"];

export function CampaignList({ basePath = "/campaigns" }: { basePath?: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const activeClientId = useClientStore((s) => s.activeClientId);
  const isInitialized = useClientStore((s) => s.isInitialized);
  const clientsFailed = useClientStore((s) => s.loadFailed);
  const [resetToken, setResetToken] = useState(0);

  const filters = {
    status: statusFilterValue(searchParams.get("status")),
    platform: optionValue(PLATFORM_FILTERS, searchParams.get("platform")),
    postFormat: optionValue(FORMAT_FILTERS, searchParams.get("post_format")),
    source: optionValue(SOURCE_FILTERS, searchParams.get("source")),
    q: (searchParams.get("q") ?? "").trim(),
  };
  const page = Math.max(1, parseInt(searchParams.get("page") ?? "1", 10) || 1);
  const filtered = hasActiveFilters(filters);

  const { data, isLoading: isFetchingFirst, isError, refetch } = useCampaigns({
    clientId: activeClientId,
    status: filters.status || undefined,
    platform: filters.platform || undefined,
    postFormat: filters.postFormat || undefined,
    source: filters.source || undefined,
    q: filters.q || undefined,
    page,
    perPage: CONTENT_PAGE_SIZE,
  });
  // Until the active Client is known the query is disabled, which TanStack Query
  // does not call loading: without this the empty state shows for a moment.
  const isLoading = isFetchingFirst || (!activeClientId && !isInitialized);
  const failed = isError || (clientsFailed && !activeClientId);
  // Clients are known and none is active: nothing to list until one is chosen.
  const noClient = !isLoading && !failed && isInitialized && !activeClientId;
  const campaigns = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.ceil(total / CONTENT_PAGE_SIZE);
  // A page past the end (an old link) never reads "Page 5 of 3".
  const shownPage = Math.min(page, Math.max(totalPages, 1));

  function navigate(params: URLSearchParams, mode: "push" | "replace" = "push") {
    const qs = params.toString();
    const href = qs ? `${basePath}?${qs}` : basePath;
    if (mode === "replace") router.replace(href);
    else router.push(href);
  }

  function setFilter(key: ContentFilterKey, value: string) {
    const params = new URLSearchParams(searchParams.toString());
    if (value) params.set(key, value);
    else params.delete(key);
    // Any change to the filters starts again at page 1.
    params.delete("page");
    // Search updates as the user types: replace, so Back is not one step per term.
    navigate(params, key === "q" ? "replace" : "push");
  }

  function clearFilters() {
    const params = new URLSearchParams(searchParams.toString());
    for (const key of FILTER_KEYS) params.delete(key);
    params.delete("page");
    setResetToken((n) => n + 1);
    navigate(params);
  }

  function goToPage(n: number) {
    const params = new URLSearchParams(searchParams.toString());
    if (n > 1) params.set("page", String(n));
    else params.delete("page");
    navigate(params);
  }

  return (
    <div>
      {!noClient && <ContentFilters values={filters} onChange={setFilter} resetToken={resetToken} />}

      {/* Loading skeletons: the same rows as the route's loading.tsx, so the
          placeholder does not change shape when the page takes over. */}
      {isLoading && (
        <SkeletonGroup label="Content" className="border-t border-border">
          {Array.from({ length: 5 }).map((_, i) => (
            <SkeletonRow key={i} />
          ))}
        </SkeletonGroup>
      )}

      {!isLoading && failed && campaigns.length === 0 && (
        <InlineAlert
          tone="danger"
          title="Campaigns could not be loaded."
          action={isError ? { children: "Try again", onClick: () => void refetch?.() } : undefined}
        >
          Check your connection, then try again.
        </InlineAlert>
      )}

      {noClient && (
        <EmptyState
          title="No client selected."
          body="Choose a client in the sidebar or create one."
          action={{ href: "/clients/new", children: "New client" }}
        />
      )}

      {/* Empty state. Truly empty (no filter, first page): the Create choices
          inline (kit 5.1), the one primary action here. A filtered or paged
          view that is empty only offers the way back to the whole list. */}
      {!isLoading && !failed && !noClient && campaigns.length === 0 && (
        !filtered && page === 1 ? (
          <EmptyState title="No Campaigns yet." body="Start from notes, media, a recording or a week plan.">
            <CreateChoices />
          </EmptyState>
        ) : !filtered ? (
          <EmptyState
            variant="inline"
            title="This page has no Campaigns."
            action={{ children: "Go to page 1", onClick: () => goToPage(1) }}
          />
        ) : (
          <EmptyState
            variant="inline"
            title="No Campaigns match these filters."
            action={{ children: "Clear filters", onClick: clearFilters }}
          />
        )
      )}

      {!isLoading && campaigns.length > 0 && (
        <ul aria-label="Campaigns" className="flex flex-col gap-3">
          {campaigns.map((campaign) => (
            <CampaignRow key={campaign.id} campaign={campaign} />
          ))}
        </ul>
      )}

      {!isLoading && totalPages > 1 && (
        <nav aria-label="Pages" className="mt-6 flex items-center justify-between gap-4 border-t border-border pt-4">
          <Button
            variant="secondary"
            size="sm"
            iconStart={ChevronLeft}
            onClick={() => goToPage(Math.min(page - 1, totalPages))}
            disabled={page <= 1}
          >
            Previous
          </Button>
          <p className="font-body text-sm text-graphite">
            Page {shownPage} of {totalPages}
          </p>
          <Button
            variant="secondary"
            size="sm"
            iconEnd={ChevronRight}
            onClick={() => goToPage(page + 1)}
            disabled={page >= totalPages}
          >
            Next
          </Button>
        </nav>
      )}
    </div>
  );
}
