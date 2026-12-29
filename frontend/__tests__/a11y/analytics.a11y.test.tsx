import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { expectNoSeriousViolations } from "./axe";
import { A11Y_TIMEOUT } from "./timeouts";
import { HOUR, activeClient, ago, bestPost, noNumbers, post, query, summary } from "../components/analytics/fixtures";

vi.mock("@/hooks/usePostMetrics", () => ({ useAnalyticsSummary: vi.fn(), usePostMetrics: vi.fn() }));

import { useAnalyticsSummary, usePostMetrics } from "@/hooks/usePostMetrics";
import AnalyticsPage from "@/app/(app)/analytics/page";
import AnalyticsLoading from "@/app/(app)/analytics/loading";
import { AppMain } from "@/components/layout/AppShell";

// WCAG 2.2 AA axe check for Analytics in its main states (Story 36-5c).

vi.mock("@/hooks/useSubscription", () => ({ useSubscription: () => ({ data: undefined }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/analytics",
}));

function show(totals: unknown, posts: unknown) {
  (useAnalyticsSummary as ReturnType<typeof vi.fn>).mockReturnValue(totals);
  (usePostMetrics as ReturnType<typeof vi.fn>).mockReturnValue(posts);
  return render(<AppMain><AnalyticsPage /></AppMain>);
}

beforeEach(activeClient);

describe("Analytics a11y", { timeout: A11Y_TIMEOUT }, () => {
  it("with posts, a problem and an ended Story", async () => {
    const items = [
      post({ post_format: "reel", trial: "manual" }),
      post({ published_post_id: "p2", platform: "threads", unavailable_reason: "token_expired" }),
      post({ ...noNumbers, published_post_id: "p3", post_format: "story", published_at: ago(30 * HOUR), unavailable_reason: "story_ended" }),
    ];
    const { container } = show(query.loaded(summary({ best_post: bestPost() })), query.loaded({ items }));
    expect(screen.getAllByRole("heading").map((h) => `${h.tagName} ${h.textContent}`)).toEqual([
      "H1 Analytics", "H2 All platforms", "H2 Posts",
    ]);
    await expectNoSeriousViolations(container);
  });

  it("without posts", async () => {
    const { container } = show(query.loaded(summary({ posts_tracked: 0 })), query.loaded({ items: [] }));
    expect(screen.getByRole("heading", { name: "No numbers yet." })).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("when the numbers did not load", async () => {
    const { container } = show(query.failed(), query.failed());
    expect(screen.getByRole("alert")).toBeInTheDocument();
    await expectNoSeriousViolations(container);
  });

  it("while it loads", async () => {
    const { container } = render(<AppMain><AnalyticsLoading /></AppMain>);
    await expectNoSeriousViolations(container);
  });
});
