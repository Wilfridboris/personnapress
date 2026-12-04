import { describe, it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { PostMetricsTable } from "@/components/analytics/PostMetricsTable";
import type { PostMetricItem } from "@/hooks/usePostMetrics";

function item(overrides: Partial<PostMetricItem> = {}): PostMetricItem {
  return {
    published_post_id: "p1",
    platform: "linkedin",
    campaign_title: "Spring launch",
    campaign_excerpt: null,
    latest_impressions: 100,
    latest_engagements: 10,
    latest_likes: 5,
    latest_comments: 3,
    latest_shares: 2,
    engagement_rate: 0.1,
    permalink: null,
    captured_at: "2026-06-01T00:00:00Z",
    series: [],
    unavailable_reason: null,
    ...overrides,
  };
}

describe("PostMetricsTable empty filter", () => {
  it("shows an inline empty line with Clear filters that resets to all", () => {
    render(<PostMetricsTable items={[item()]} isLoading={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Instagram" }));

    expect(screen.getByText("No posts match this filter.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /No posts/ })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.queryByText("No posts match this filter.")).toBeNull();
    const all = screen.getByRole("button", { name: "All" });
    expect(all).toHaveAttribute("aria-pressed", "true");
    expect(all).toHaveFocus();
    expect(screen.getByText("Spring launch")).toBeInTheDocument();
  });

  it("offers no Clear filters when nothing is filtered", () => {
    render(<PostMetricsTable items={[]} isLoading={false} />);
    expect(screen.getByText("No posts to show yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
  });
});
