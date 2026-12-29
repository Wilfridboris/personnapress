import type { QueryClient } from "@tanstack/react-query";

/**
 * Everything that shows Campaigns or articles by time or status: the Content
 * and Blog lists, the Calendar with its "Needs your attention", and the
 * Dashboard (its key starts with "campaigns").
 */
const LISTS = ["campaigns", "articles", "calendar-campaigns", "calendar-review"] as const;

/** Reads every list again after an article or Campaign changed, and the named ones themselves. */
export function refreshContent(
  qc: QueryClient,
  { campaignId, articleId }: { campaignId?: string | null; articleId?: string | null } = {},
): void {
  for (const key of LISTS) void qc.invalidateQueries({ queryKey: [key] });
  if (campaignId) void qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
  if (articleId) void qc.invalidateQueries({ queryKey: ["article", articleId] });
}
