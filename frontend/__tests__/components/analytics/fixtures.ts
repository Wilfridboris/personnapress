import type { BestPost, ClientSummary, PostMetricItem } from "@/hooks/usePostMetrics";
import { useClientStore } from "@/lib/stores/useClientStore";
import type { ClientListItem } from "@/lib/types";

export const HOUR = 3_600_000;
export const ago = (ms: number) => new Date(Date.now() - ms).toISOString();

/** The Clients are loaded and "client-a" is the active one. */
export function activeClient() {
  useClientStore.setState({
    activeClientId: "client-a",
    clients: [{ id: "client-a" } as ClientListItem],
    isInitialized: true,
    loadFailed: false,
  });
}

/** What a query gives in each state; `isPending` is also true without a connection. */
export const query = {
  loaded: (data: unknown) => ({ data, isPending: false, isError: false, isFetching: false, refetch: () => {} }),
  pending: () => ({ data: undefined, isPending: true, isError: false, isFetching: true, refetch: () => {} }),
  failed: (refetch: () => void = () => {}, data?: unknown) => ({ data, isPending: false, isError: true, isFetching: false, refetch }),
};

/** A post with every number; `noNumbers` takes them away. */
export function post(overrides: Partial<PostMetricItem> = {}): PostMetricItem {
  return {
    published_post_id: "p1",
    campaign_id: "c1",
    platform: "instagram",
    post_format: "feed",
    trial: null,
    published_at: ago(48 * HOUR),
    campaign_title: "Spring launch",
    campaign_excerpt: null,
    latest_impressions: 5_000,
    latest_engagements: 200,
    latest_likes: 150,
    latest_comments: 30,
    latest_shares: 20,
    latest_reach: 4_100,
    latest_avg_watch_ms: null,
    engagement_rate: 0.04,
    permalink: "https://example.com/p/1",
    captured_at: ago(HOUR),
    last_checked_at: ago(HOUR),
    series: [
      { captured_at: ago(24 * HOUR), impressions: 4_500, engagements: 180 },
      { captured_at: ago(HOUR), impressions: 5_000, engagements: 200 },
    ],
    unavailable_reason: null,
    last_reason: null,
    ...overrides,
  };
}

export const noNumbers: Partial<PostMetricItem> = {
  latest_impressions: null,
  latest_engagements: null,
  latest_likes: null,
  latest_comments: null,
  latest_shares: null,
  latest_reach: null,
  latest_avg_watch_ms: null,
  engagement_rate: null,
  captured_at: null,
  series: [],
};

export function bestPost(overrides: Partial<BestPost> = {}): BestPost {
  return {
    published_post_id: "p1",
    campaign_id: "c1",
    platform: "instagram",
    post_format: "reel",
    trial: null,
    published_at: ago(48 * HOUR),
    campaign_title: "Spring launch",
    engagements: 200,
    permalink: "https://example.com/p/1",
    ...overrides,
  };
}

export function summary(overrides: Partial<ClientSummary> = {}): ClientSummary {
  return {
    client_id: "client-a",
    total_impressions: 12_000,
    total_engagements: 450,
    total_likes: 300,
    total_comments: 80,
    total_shares: 40,
    engagement_rate: 0.0375,
    posts_tracked: 3,
    posts_total: 3,
    posts_with_impressions: 3,
    best_post: null,
    freshest_captured_at: ago(HOUR),
    last_checked_at: ago(HOUR),
    ...overrides,
  };
}
