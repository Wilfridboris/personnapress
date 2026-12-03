import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { RoadmapCampaignSummary, RoadmapStatusResponse } from "@/lib/types";

const getRoadmap = vi.fn();
const approve = vi.fn();
const push = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/components/campaigns/TypewriterAnimation", () => ({ TypewriterAnimation: () => null }));
vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  }
  return {
    APIError,
    roadmapsApi: {
      get: (...args: unknown[]) => getRoadmap(...args),
      approve: (...args: unknown[]) => approve(...args),
    },
  };
});
// The grid is covered by its own tests: render each post with a button that
// sends an image update, as a card upload does.
vi.mock("@/components/roadmap/WeekGrid", () => ({
  WeekGrid: ({
    campaigns,
    onUpdateCampaign,
    onRemove,
  }: {
    campaigns: RoadmapCampaignSummary[];
    onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
    onRemove?: (id: string) => void;
  }) => (
    <ul data-removable={onRemove ? "yes" : "no"} data-testid="grid">
      {campaigns.map((c) => (
        <li key={c.id} data-testid="post">
          {c.id} {c.image_url ?? "no-image"}
          <button type="button" onClick={() => onUpdateCampaign(c.id, { image_url: "https://img/new.png" })}>
            Upload {c.id}
          </button>
        </li>
      ))}
    </ul>
  ),
}));

import { RoadmapReviewClient } from "@/components/roadmap/RoadmapReviewClient";
import { APIError } from "@/lib/api";
import { unscheduledMessage } from "@/components/roadmap/StickyApproveFooter";

function campaign(id: string): RoadmapCampaignSummary {
  return {
    id,
    campaign_type: "linkedin",
    platform_hint: "linkedin",
    x_post: null,
    linkedin_post: `Post ${id}`,
    facebook_post: null,
    instagram_caption: null,
    blog_title: null,
    image_url: null,
    status: "approved",
    scheduled_for: "2026-12-08T09:00:00",
  };
}

function roadmap(status: RoadmapStatusResponse["status"]): RoadmapStatusResponse {
  return {
    id: "r1",
    status,
    error_message: null,
    generate_images: true,
    skip_blog: false,
    week_start_date: "2026-12-07",
    campaigns: [campaign("c1"), campaign("c2")],
  };
}

function renderReview() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <RoadmapReviewClient roadmapId="r1" />
    </QueryClientProvider>
  );
}

describe("RoadmapReviewClient", () => {
  beforeEach(() => {
    getRoadmap.mockReset();
    approve.mockReset();
    push.mockReset();
  });

  it("on an approved plan stops polling, lists the posts and shows the scheduled footer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      getRoadmap.mockResolvedValue(roadmap("approved"));
      renderReview();
      await waitFor(() => expect(screen.getAllByTestId("post")).toHaveLength(2));
      expect(screen.getByText("This plan is scheduled.")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Open calendar" })).toHaveAttribute("href", "/calendar?month=2026-12");
      expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
      expect(screen.getByTestId("grid")).toHaveAttribute("data-removable", "no");

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(getRoadmap).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps every post listed after an image upload on an approved plan", async () => {
    getRoadmap.mockResolvedValue(roadmap("approved"));
    renderReview();
    await waitFor(() => expect(screen.getAllByTestId("post")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Upload c1" }));
    const posts = screen.getAllByTestId("post");
    expect(posts).toHaveLength(2);
    expect(posts[0]).toHaveTextContent("https://img/new.png");
    expect(screen.queryByText(/No posts were generated/)).not.toBeInTheDocument();
  });

  it("maps the 409 codes of approve to copy", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    const button = await screen.findByRole("button", { name: /Approve/ });

    approve.mockRejectedValueOnce(new APIError("raw server text", "ROADMAP_NOT_READY", 409));
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("This plan is not ready yet.");

    approve.mockRejectedValueOnce(new APIError("raw server text", "ALREADY_APPROVED", 409));
    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("This plan is already scheduled."));
    expect(push).not.toHaveBeenCalled();
  });

  it("lets posts be removed while the plan is ready", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    await screen.findByRole("button", { name: /Approve/ });
    expect(screen.getByTestId("grid")).toHaveAttribute("data-removable", "yes");
  });

  it("refetches on ALREADY_APPROVED and then shows the scheduled footer", async () => {
    getRoadmap.mockResolvedValueOnce(roadmap("ready")).mockResolvedValue(roadmap("approved"));
    renderReview();
    const button = await screen.findByRole("button", { name: /Approve/ });
    approve.mockRejectedValueOnce(new APIError("raw", "ALREADY_APPROVED", 409));
    fireEvent.click(button);
    expect(await screen.findByText("This plan is scheduled.")).toBeInTheDocument();
    expect(getRoadmap).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
  });

  it("stays on the page and explains posts left unscheduled", async () => {
    getRoadmap.mockResolvedValueOnce(roadmap("ready")).mockResolvedValue(roadmap("approved"));
    renderReview();
    const button = await screen.findByRole("button", { name: /Approve/ });
    approve.mockResolvedValueOnce({ scheduled_count: 3, excluded_count: 0, unscheduled_count: 2 });
    fireEvent.click(button);
    expect(
      await screen.findByText(
        "3 posts scheduled. 2 posts were not scheduled because their account or blog is not connected."
      )
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open calendar" })).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("redirects to the calendar when every post was scheduled", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    const button = await screen.findByRole("button", { name: /Approve/ });
    approve.mockResolvedValueOnce({ scheduled_count: 2, excluded_count: 0, unscheduled_count: 0 });
    fireEvent.click(button);
    await waitFor(() => expect(push).toHaveBeenCalledWith("/calendar?month=2026-12"));
  });

  it("shows the server message for an unmapped API error", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    const button = await screen.findByRole("button", { name: /Approve/ });
    approve.mockRejectedValueOnce(new APIError("Your trial has ended.", "TRIAL_EXPIRED", 403));
    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Your trial has ended.");
  });
});

describe("unscheduledMessage", () => {
  it("uses singular forms for one post", () => {
    expect(unscheduledMessage(1, 1)).toBe(
      "1 post scheduled. 1 post was not scheduled because its account or blog is not connected."
    );
  });
});
