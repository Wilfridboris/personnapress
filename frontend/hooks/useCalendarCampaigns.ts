"use client";

import { useQuery } from "@tanstack/react-query";
import { articlesApi, campaignsApi } from "@/lib/api";
import { monthParam, monthRange } from "@/lib/calendarEntries";
import type { ArticleListItem, CampaignListItem } from "@/lib/types";

/** The list API's page cap. */
const PER_PAGE = 100;
/** Stops a misbehaving server from looping forever (10,000 Campaigns). */
export const MAX_PAGES = 100;

type ListParams = Omit<Parameters<typeof campaignsApi.listPaginated>[0], "page" | "per_page">;

/** A whole list query: every Campaign once, and whether the page limit cut it short. */
export interface AllCampaigns {
  items: CampaignListItem[];
  /** True when MAX_PAGES was reached with Campaigns left: show that some are missing. */
  truncated: boolean;
}

/** Every page of a Campaign list query, in order, with no 100 cap; each Campaign once. */
export async function fetchAllCampaigns(params: ListParams): Promise<AllCampaigns> {
  const byId = new Map<string, CampaignListItem>();
  let truncated = false;
  for (let page = 1; page <= MAX_PAGES; page++) {
    const res = await campaignsApi.listPaginated({ ...params, page, per_page: PER_PAGE });
    // A Campaign can move between pages while they load: keep the first copy.
    for (const item of res.items) if (!byId.has(item.id)) byId.set(item.id, item);
    const done = res.items.length < PER_PAGE || page * PER_PAGE >= res.total;
    if (done) break;
    if (page === MAX_PAGES) truncated = true;
  }
  return { items: [...byId.values()], truncated };
}

/**
 * Campaigns with a post published or scheduled in the viewer's local month
 * (s27), every page. Keyed by Client and month.
 */
export function useCalendarCampaigns(clientId: string | null, year: number, month: number) {
  return useQuery({
    queryKey: ["calendar-campaigns", clientId, monthParam(year, month)],
    queryFn: () => {
      const { from, to } = monthRange(year, month);
      return fetchAllCampaigns({ client_id: clientId ?? undefined, from, to });
    },
    enabled: !!clientId,
    staleTime: 30_000,
  });
}

/** Every article scheduled or published in the range, each once, with no 100 cap. */
export async function fetchCalendarArticles(
  clientId: string,
  range: { from: string; to: string },
): Promise<{ items: ArticleListItem[]; truncated: boolean }> {
  const byId = new Map<string, ArticleListItem>();
  let truncated = false;
  for (let page = 1; page <= MAX_PAGES; page++) {
    const res = await articlesApi.list(clientId, undefined, page, PER_PAGE, undefined, range);
    for (const item of res.items) if (!byId.has(item.id)) byId.set(item.id, item);
    if (res.items.length < PER_PAGE || page * PER_PAGE >= res.total) break;
    if (page === MAX_PAGES) truncated = true;
  }
  return { items: [...byId.values()], truncated };
}

/**
 * Articles scheduled or published in the viewer's local month, with or without
 * a Campaign. Under the "articles" key, so every article change refreshes it.
 */
export function useCalendarArticles(clientId: string | null, year: number, month: number) {
  return useQuery({
    queryKey: ["articles", clientId, "calendar", monthParam(year, month)],
    queryFn: () => fetchCalendarArticles(clientId!, monthRange(year, month)),
    enabled: !!clientId,
    staleTime: 30_000,
  });
}

/** Every Campaign of the Client in Needs review, Partly published, Failed or with a post that may be live ("Needs your attention"). */
export function useReviewCampaigns(clientId: string | null) {
  return useQuery({
    queryKey: ["calendar-review", clientId],
    queryFn: () =>
      fetchAllCampaigns({
        client_id: clientId ?? undefined,
        status: "needs_review,partially_published,failed,may_be_live",
      }),
    enabled: !!clientId,
    staleTime: 30_000,
  });
}
