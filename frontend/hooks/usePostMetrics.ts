"use client";

import { useQuery } from "@tanstack/react-query";
import { fetchAPI } from "@/lib/api";

export interface SeriesPoint {
  captured_at: string;
  impressions: number | null;
  engagements: number | null;
}

// The fields with a `?` came with the end of Story 36-5: an API from before it
// leaves them out for the moment of a release.
export interface BestPost {
  published_post_id: string;
  campaign_id?: string;
  platform: string;
  post_format: string | null;
  trial?: "manual" | "auto" | null;
  published_at?: string | null;
  campaign_title: string;
  engagements: number | null;
  permalink: string | null;
}

export interface ClientSummary {
  client_id: string;
  total_impressions: number | null;
  total_engagements: number | null;
  total_likes: number | null;
  total_comments: number | null;
  total_shares: number | null;
  /** Over the posts that have both engagements and impressions. */
  engagement_rate: number | null;
  /** With a reading, with numbers or without. */
  posts_tracked: number;
  /** Every published post on these platforms. */
  posts_total?: number;
  posts_with_impressions?: number;
  /** Null when no post has engagements. */
  best_post: BestPost | null;
  /** The newest reading with numbers. */
  freshest_captured_at: string | null;
  /** The newest reading, with numbers or without. */
  last_checked_at: string | null;
}

/** One published post. A null number means "not given"; 0 is a real 0. */
export interface PostMetricItem {
  published_post_id: string;
  campaign_id?: string;
  platform: string;
  post_format: string | null;
  /** An Instagram Trial Reel. */
  trial?: "manual" | "auto" | null;
  published_at: string | null;
  campaign_title: string;
  campaign_excerpt: string | null;
  latest_impressions: number | null;
  latest_engagements: number | null;
  latest_likes: number | null;
  latest_comments: number | null;
  /** On Threads reposts and shares together. */
  latest_shares: number | null;
  latest_reach: number | null;
  /** Milliseconds. On LinkedIn it can be longer than the video: loops count. */
  latest_avg_watch_ms: number | null;
  engagement_rate: number | null;
  permalink: string | null;
  /** The newest reading with numbers. */
  captured_at: string | null;
  /** The newest reading, with numbers or without. */
  last_checked_at: string | null;
  series: SeriesPoint[];
  /** Of the newest reading, so it can stand next to older numbers. */
  unavailable_reason: string | null;
  /** Only with `story_ended`: the reason of the Story's last reading. */
  last_reason?: string | null;
}

export interface ClientPostMetrics {
  client_id: string;
  items: PostMetricItem[];
  freshest_captured_at: string | null;
  last_checked_at: string | null;
}

export function useAnalyticsSummary(clientId: string | null) {
  return useQuery<ClientSummary>({
    queryKey: ["analytics", clientId, "summary"],
    queryFn: () => fetchAPI<ClientSummary>(`/analytics/clients/${clientId}/summary`),
    enabled: !!clientId,
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  });
}

export function usePostMetrics(clientId: string | null) {
  return useQuery<ClientPostMetrics>({
    queryKey: ["analytics", clientId, "posts"],
    queryFn: () => fetchAPI<ClientPostMetrics>(`/analytics/clients/${clientId}/posts`),
    enabled: !!clientId,
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  });
}
