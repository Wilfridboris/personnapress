"use client";

import { useQuery } from "@tanstack/react-query";
import { campaignsApi } from "@/lib/api";

export interface UseCampaignsParams {
  clientId: string | null;
  /** Display status key (needs_review, scheduled, ...); stored statuses still work. */
  status?: string;
  platform?: string;
  postFormat?: string;
  source?: string;
  /** Search over the blog text, notes and every post text. */
  q?: string;
  page?: number;
  perPage?: number;
}

/** One page of the Content list (GET /campaigns) for the active Client. */
export function useCampaigns({
  clientId,
  status,
  platform,
  postFormat,
  source,
  q,
  page = 1,
  perPage = 20,
}: UseCampaignsParams) {
  const search = q?.trim() || undefined;
  return useQuery({
    queryKey: ["campaigns", clientId, { status, platform, postFormat, source, q: search, page, perPage }],
    queryFn: () =>
      campaignsApi.listPaginated({
        client_id: clientId ?? undefined,
        status,
        platform,
        post_format: postFormat,
        source,
        q: search,
        page,
        per_page: perPage,
      }),
    enabled: !!clientId,
    staleTime: 30_000,
    placeholderData: (prev) => prev,
  });
}
