import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { ReviewList, reviewTime } from "@/components/calendar/ReviewList";
import type { CampaignListItem, CampaignListPost } from "@/lib/types";

const NOW = new Date(2026, 5, 17, 12, 0);
const at = (day: number) => new Date(2026, 5, day, 9, 0).toISOString();
const post = (scheduled_at: string | null) =>
  ({ platform: "x", post_format: "feed", status: "pending", permalink: null, published_at: null, scheduled_at }) as CampaignListPost;

function held(overrides: Partial<CampaignListItem> = {}): CampaignListItem {
  return {
    id: "c1",
    title: "Spring launch",
    status: "pending_approval",
    generation_job_status: null,
    scheduled_at: null,
    article_scheduled_at: null,
    posts: [],
    ...overrides,
  } as CampaignListItem;
}

describe("reviewTime", () => {
  it("gives the Blog's time when only the Blog has one", () => {
    expect(reviewTime(held({ posts: [post(null)], article_scheduled_at: at(18) }))).toBe(at(18));
  });

  it("gives the earliest of both, whichever that is", () => {
    expect(reviewTime(held({ posts: [post(at(19))], article_scheduled_at: at(18) }))).toBe(at(18));
    expect(reviewTime(held({ posts: [post(at(18))], article_scheduled_at: at(19) }))).toBe(at(18));
    // A naive server time is UTC, next to one with its zone.
    expect(
      reviewTime(held({ posts: [post("2026-06-18T09:00:00Z")], article_scheduled_at: "2026-06-18T08:59:00" })),
    ).toBe("2026-06-18T08:59:00");
  });

  it("falls back to the Campaign's own time only without posts, and is null without any", () => {
    expect(reviewTime(held({ scheduled_at: at(18) }))).toBe(at(18));
    expect(reviewTime(held({ scheduled_at: at(18), posts: [post(null)] }))).toBeNull();
    expect(reviewTime(held())).toBeNull();
  });
});

describe("ReviewList", () => {
  const show = (campaign: CampaignListItem) =>
    render(<ReviewList campaigns={[campaign]} isLoading={false} isError={false} platform={null} onRetry={vi.fn()} now={NOW} />);

  it("says a time ahead is held until approved", () => {
    show(held({ article_scheduled_at: at(18) }));
    expect(screen.getByRole("listitem").textContent).toMatch(/Scheduled .*Held until approved\./);
  });

  it("asks for a new time once it has passed: approving does not publish", () => {
    show(held({ article_scheduled_at: at(16) }));
    expect(screen.getByRole("listitem").textContent).toMatch(/Was due .*It needs a new time\./);
    expect(screen.queryByText(/Held until approved/)).toBeNull();
  });

  it("says which post may be live and opens it", () => {
    show(held({ status: "partially_published", unknown_result_platforms: ["linkedin"] }));
    expect(screen.getByText("The LinkedIn post may be live. Check it.")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/campaigns/c1#post-linkedin");
  });

  it.each(["approved", "partially_published"] as const)("says which post failed while the others wait: %s", (status) => {
    const failed = { ...post(null), platform: "facebook_page", status: "failed" } as CampaignListPost;
    show(held({ status, scheduled_at: at(18), posts: [failed, post(at(18))], failed_platforms: ["facebook_page"] }));
    const line = screen.getByText("Facebook Post failed");
    expect(line).toHaveClass("text-danger");
    expect(screen.queryByText("Nothing needs your attention.")).toBeNull();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/campaigns/c1#post-facebook");
  });

  it("names the failed post of a partly published Campaign also when only the post says it", () => {
    const failed = { ...post(null), platform: "linkedin", status: "failed" } as CampaignListPost;
    const out = { ...post(null), status: "published", published_at: at(16) } as CampaignListPost;
    show(held({ status: "partially_published", posts: [failed, out], published_platforms: ["x"] }));
    expect(screen.getByText("LinkedIn Post failed")).toHaveClass("text-danger");
    expect(screen.getByRole("link")).toHaveAttribute("href", "/campaigns/c1#post-linkedin");
  });

  it("names the failed posts of a Failed Campaign, and not one that was never sent", () => {
    const failed = { ...post(null), platform: "linkedin", status: "failed" } as CampaignListPost;
    const never = { ...post(null), platform: "threads" } as CampaignListPost;
    show(held({ status: "failed", posts: [failed, post(null), never], failed_platforms: ["x"] }));
    expect(screen.getByText("X Post and LinkedIn Post failed")).toHaveClass("text-danger");
    expect(screen.getByRole("listitem").querySelector("[data-family]")).toHaveTextContent("Failed");
  });

  it("names several, and leaves out a removed platform", () => {
    show(
      held({
        status: "partially_published",
        unknown_result_platforms: ["linkedin", "wordpress", "x"],
        excluded_platforms: ["x"],
      }),
    );
    expect(screen.getByText("These posts may be live: LinkedIn, WordPress. Check each one.")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/campaigns/c1");
  });

  it("has a name that is true for a Campaign past review, and never calls an unknown result Failed", () => {
    render(
      <ReviewList
        campaigns={[held({ status: "failed", unknown_result_platforms: ["linkedin"] })]}
        isLoading={false}
        isError={false}
        platform={null}
        onRetry={() => {}}
        now={NOW}
      />,
    );
    expect(screen.getByRole("region", { name: "Needs your attention" })).toBeInTheDocument();
    expect(screen.getByText("May be live")).toBeInTheDocument();
    expect(screen.queryByText("Failed")).toBeNull();
  });
});
