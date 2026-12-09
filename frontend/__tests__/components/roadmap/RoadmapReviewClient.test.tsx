// Fixed zone so the summary days and times are known.
process.env.TZ = "UTC";

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { RoadmapCampaignSummary, RoadmapStatusResponse } from "@/lib/types";

const getRoadmap = vi.fn();
const approve = vi.fn();
const reject = vi.fn();
const restore = vi.fn();
const getClient = vi.fn();
const push = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("@/lib/api", () => {
  class APIError extends Error {
    code: string;
    status: number;
    detail: Record<string, unknown> | undefined;
    constructor(message: string, code: string, status = 0, detail?: Record<string, unknown>) {
      super(message);
      this.code = code;
      this.status = status;
      this.detail = detail;
    }
  }
  return {
    APIError,
    roadmapsApi: {
      get: (...args: unknown[]) => getRoadmap(...args),
      approve: (...args: unknown[]) => approve(...args),
    },
    campaignsApi: {
      reject: (...args: unknown[]) => reject(...args),
      restore: (...args: unknown[]) => restore(...args),
    },
    clientsApi: { get: (...args: unknown[]) => getClient(...args) },
  };
});
// The grid is covered by its own tests: render each post as a focusable card
// with a button that sends an image update (as a card upload does), and
// Remove or Restore when the grid would offer it.
vi.mock("@/components/roadmap/WeekGrid", () => ({
  WeekGrid: ({
    campaigns,
    onUpdateCampaign,
    onRemove,
    onRestore,
    pending,
  }: {
    campaigns: RoadmapCampaignSummary[];
    onUpdateCampaign: (id: string, updates: Partial<RoadmapCampaignSummary>) => void;
    onRemove?: (id: string, fromKeyboard: boolean) => void;
    onRestore?: (id: string) => void;
    pending?: ReadonlyMap<string, string>;
  }) => (
    <ul data-removable={onRemove ? "yes" : "no"} data-testid="grid">
      {campaigns.map((c) => (
        <li key={c.id} data-testid="post" data-card-id={c.id} tabIndex={-1} data-status={c.status}>
          {c.id} {c.image_url ?? "no-image"}
          <button type="button" onClick={() => onUpdateCampaign(c.id, { image_url: "https://img/new.png" })}>
            Upload {c.id}
          </button>
          {onRemove && c.status === "pending_approval" && (
            <button
              type="button"
              disabled={pending?.get(c.id) === "removing"}
              onClick={(e) => onRemove(c.id, e.detail === 0)}
            >
              {pending?.get(c.id) === "removing" ? `Removing ${c.id}` : `Remove ${c.id}`}
            </button>
          )}
          {onRestore && c.status === "rejected" && (
            <button type="button" data-action="restore" onClick={() => onRestore(c.id)}>
              Restore {c.id}
            </button>
          )}
        </li>
      ))}
    </ul>
  ),
}));

import { RoadmapReviewClient, buildProgressLines } from "@/components/roadmap/RoadmapReviewClient";
import { ToastContainer } from "@/components/ui/Toast";
import { useUIStore } from "@/lib/stores/useUIStore";
import { resetStickyFootersForTest } from "@/hooks/useStickyFooter";
import { APIError } from "@/lib/api";
import { markClientNavigation, resetNavigationFocus } from "@/lib/navigation-focus";
import {
  scheduleSummary,
  scheduledSummary,
  unscheduledMessage,
} from "@/components/roadmap/StickyApproveFooter";

function campaign(id: string, overrides: Partial<RoadmapCampaignSummary> = {}): RoadmapCampaignSummary {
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
    schedulable: false,
    ...overrides,
  };
}

/** A waiting post of a ready plan: approve would schedule it. */
function waiting(id: string, overrides: Partial<RoadmapCampaignSummary> = {}) {
  return campaign(id, { status: "pending_approval", schedulable: true, ...overrides });
}

/** A post removed from a ready plan (the preview gives it no time). */
function removed(id: string) {
  return campaign(id, { status: "rejected", scheduled_for: null });
}

function roadmap(
  status: RoadmapStatusResponse["status"],
  campaigns?: RoadmapCampaignSummary[]
): RoadmapStatusResponse {
  return {
    id: "r1",
    client_id: "plan-client",
    status,
    error_message: null,
    generate_images: true,
    skip_blog: false,
    week_start_date: "2026-12-07",
    campaigns: campaigns ?? (status === "ready" ? [waiting("c1"), waiting("c2")] : [campaign("c1"), campaign("c2")]),
  };
}

function renderReview() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RoadmapReviewClient roadmapId="r1" />
      <ToastContainer />
    </QueryClientProvider>
  );
  return { queryClient, ...view };
}

function card(id: string): HTMLElement {
  return screen.getAllByTestId("post").find((el) => el.dataset.cardId === id)!;
}

function errorToast(): HTMLElement | undefined {
  return document.querySelector<HTMLElement>('[data-toast-type="error"]') ?? undefined;
}

describe("RoadmapReviewClient", () => {
  beforeEach(() => {
    getRoadmap.mockReset();
    approve.mockReset();
    reject.mockReset();
    restore.mockReset();
    getClient.mockReset();
    getClient.mockResolvedValue({ id: "plan-client", roadmap_config: null });
    push.mockReset();
    useUIStore.setState({ toasts: [] });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("on an approved plan stops polling, lists the posts and shows the scheduled footer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getRoadmap.mockResolvedValue(roadmap("approved"));
    renderReview();
    await waitFor(() => expect(screen.getAllByTestId("post")).toHaveLength(2));
    expect(screen.getByText("Scheduled. 2 posts go out Tue 8 Dec.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open calendar" })).toHaveAttribute("href", "/calendar?month=2026-12");
    expect(screen.queryByRole("button", { name: /^Schedule/ })).not.toBeInTheDocument();
    expect(screen.getByTestId("grid")).toHaveAttribute("data-removable", "no");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(getRoadmap).toHaveBeenCalledTimes(1);
  });

  it("keeps every post listed after an image upload on an approved plan", async () => {
    getRoadmap.mockResolvedValue(roadmap("approved"));
    renderReview();
    await waitFor(() => expect(screen.getAllByTestId("post")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "Upload c1" }));
    await waitFor(() => expect(screen.getAllByTestId("post")[0]).toHaveTextContent("https://img/new.png"));
    expect(screen.getAllByTestId("post")).toHaveLength(2);
    expect(screen.queryByText(/No posts were written/)).not.toBeInTheDocument();
  });

  it("maps the 409 codes of approve to copy", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    const button = await screen.findByRole("button", { name: "Schedule 2 posts" });

    approve.mockRejectedValueOnce(new APIError("raw server text", "ROADMAP_NOT_READY", 409));
    fireEvent.click(button);
    expect(await screen.findByText("This week plan is not ready yet.")).toBeInTheDocument();

    approve.mockRejectedValueOnce(new APIError("raw server text", "ALREADY_APPROVED", 409));
    fireEvent.click(screen.getByRole("button", { name: "Schedule 2 posts" }));
    expect(await screen.findByText("This week plan is already scheduled.")).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("lets posts be removed while the plan is ready", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    await screen.findByRole("button", { name: "Schedule 2 posts" });
    expect(screen.getByTestId("grid")).toHaveAttribute("data-removable", "yes");
  });

  it("refetches on ALREADY_APPROVED and then shows the scheduled footer", async () => {
    getRoadmap.mockResolvedValueOnce(roadmap("ready")).mockResolvedValue(roadmap("approved"));
    renderReview();
    const button = await screen.findByRole("button", { name: "Schedule 2 posts" });
    approve.mockRejectedValueOnce(new APIError("raw", "ALREADY_APPROVED", 409));
    fireEvent.click(button);
    expect(await screen.findByText("Scheduled. 2 posts go out Tue 8 Dec.")).toBeInTheDocument();
    expect(getRoadmap).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: /^Schedule/ })).not.toBeInTheDocument();
  });

  it("stays on the page and explains posts left unscheduled", async () => {
    getRoadmap.mockResolvedValueOnce(roadmap("ready")).mockResolvedValue(roadmap("approved"));
    renderReview();
    const button = await screen.findByRole("button", { name: "Schedule 2 posts" });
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

  it("redirects to the calendar when every post was scheduled, excluding nothing", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    const { queryClient } = renderReview();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const button = await screen.findByRole("button", { name: "Schedule 2 posts" });
    approve.mockResolvedValueOnce({ scheduled_count: 2, excluded_count: 0, unscheduled_count: 0 });
    fireEvent.click(button);
    await waitFor(() => expect(push).toHaveBeenCalledWith("/calendar?month=2026-12"));
    // The Dashboard and the Content list read ["campaigns"].
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
    // Removed posts are rejected on the server: approve excludes nothing.
    expect(approve).toHaveBeenCalledWith("r1", []);
  });

  it("shows the server message for an unmapped API error", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    const button = await screen.findByRole("button", { name: "Schedule 2 posts" });
    approve.mockRejectedValueOnce(new APIError("Your trial has ended.", "TRIAL_EXPIRED", 403));
    fireEvent.click(button);
    // Announced through an InlineAlert danger above the button.
    const message = await screen.findByText("Your trial has ended.");
    const alert = message.closest("[role='alert']") as HTMLElement;
    expect(alert).not.toBeNull();
    expect(alert.className).toContain("bg-danger-muted");
    expect(
      alert.compareDocumentPosition(screen.getByRole("button", { name: "Schedule 2 posts" })) &
        Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it.each([
    ["ready", "Schedule 2 posts"],
    ["approved", "Open calendar"],
  ] as const)("keeps toasts above the %s footer and clears the offset on unmount", async (status, control) => {
    resetStickyFootersForTest();
    getRoadmap.mockResolvedValue(roadmap(status));
    const { unmount } = renderReview();
    await screen.findByRole(status === "ready" ? "button" : "link", { name: control });
    // jsdom has no layout: the footer measures 0, plus the 16px gap.
    expect(document.documentElement.style.getPropertyValue("--toast-bottom")).toBe("16px");
    unmount();
    expect(document.documentElement.style.getPropertyValue("--toast-bottom")).toBe("");
  });

  it("keeps navigation focus on the H1 from loading to the loaded plan", async () => {
    let resolvePlan: (value: RoadmapStatusResponse) => void = () => {};
    getRoadmap.mockReturnValue(new Promise<RoadmapStatusResponse>((resolve) => (resolvePlan = resolve)));
    window.history.pushState({}, "", "/roadmap/r1/review");
    markClientNavigation("/roadmap/r1/review");
    renderReview();
    const loadingHeading = screen.getByRole("heading", { level: 1, name: "Review your week" });
    expect(document.activeElement).toBe(loadingHeading);

    await act(async () => resolvePlan(roadmap("ready")));
    expect(await screen.findByRole("button", { name: "Schedule 2 posts" })).toBeInTheDocument();
    // The same H1 element: one PageHeader at a stable place in every state.
    expect(screen.getByRole("heading", { level: 1, name: "Review your week" })).toBe(loadingHeading);
    expect(document.activeElement).toBe(loadingHeading);
    resetNavigationFocus();
  });

  it("names the review page and its back link, and summarises the plan", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    renderReview();
    expect(await screen.findByRole("button", { name: "Schedule 2 posts" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Review your week" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Plan My Week" })).toHaveAttribute("href", "/roadmap");
    expect(screen.getByText("2 posts: 2 LinkedIn. Tue 8 Dec, first at 9:00 AM.")).toBeInTheDocument();
  });

  it("shows the empty plan copy", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready", []));
    renderReview();
    expect(await screen.findByText("No posts were written for this week plan.")).toBeInTheDocument();
  });

  it("explains a plan where nothing can be scheduled", async () => {
    getRoadmap.mockResolvedValue(
      roadmap("ready", [waiting("c1", { scheduled_for: null }), waiting("c2", { scheduled_for: null })])
    );
    renderReview();
    const button = await screen.findByRole("button", { name: "Schedule" });
    expect(button).toBeDisabled();
    expect(screen.getByText("Connect an account or blog to schedule these posts.")).toBeInTheDocument();
    expect(screen.queryByText(/Schedule 0 posts/)).not.toBeInTheDocument();
  });

  it("removes a post from the keyboard, then Undo restores it and focus returns to its card", async () => {
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValueOnce(roadmap("ready", [removed("c1"), waiting("c2")]))
      .mockResolvedValue(roadmap("ready"));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    restore.mockResolvedValue({ id: "c1", status: "pending_approval" });
    renderReview();

    // A keyboard press of a button is a click with detail 0.
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }), { detail: 0 });
    await waitFor(() => expect(reject).toHaveBeenCalledWith("c1"));
    expect(await screen.findByText("Post removed")).toBeInTheDocument();
    // The preview and the summary come from the refetch.
    await waitFor(() => expect(screen.getByRole("button", { name: "Schedule 1 post" })).toBeInTheDocument());
    const undo = screen.getByRole("button", { name: "Undo" });
    await waitFor(() => expect(undo).toHaveFocus());

    fireEvent.click(undo);
    await waitFor(() => expect(restore).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Schedule 2 posts" })).toBeInTheDocument());
    await waitFor(() => expect(card("c1")).toHaveFocus());
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("leaves focus on the removed card after a mouse remove", async () => {
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }), { detail: 1 });
    expect(await screen.findByText("Post removed")).toBeInTheDocument();
    await waitFor(() => expect(card("c1")).toHaveFocus());
    expect(screen.getByRole("button", { name: "Undo" })).not.toHaveFocus();
  });

  it("shows the card busy and disables Schedule while a remove is in flight", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    let finish: (v: unknown) => void = () => {};
    reject.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }));
    expect(await screen.findByRole("button", { name: "Removing c1" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Schedule 2 posts" })).toBeDisabled();
    await act(async () => finish({ id: "c1", status: "rejected" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Schedule 2 posts" })).toBeEnabled());
  });

  it("lets the Undo toast time out and leaves the post removed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    renderReview();
    // A mouse click: focus stays off the toast, so its timer runs.
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }), { detail: 1 });
    expect(await screen.findByText("Post removed")).toBeInTheDocument();
    // An Undo toast stays 10 s.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000);
    });
    expect(screen.getByText("Post removed")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1100);
    });
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
    expect(restore).not.toHaveBeenCalled();
    expect(card("c1")).toHaveAttribute("data-status", "rejected");
  });

  it("closes the Undo toast when the post is restored from the Removed group", async () => {
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValueOnce(roadmap("ready", [removed("c1"), waiting("c2")]))
      .mockResolvedValue(roadmap("ready"));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    restore.mockResolvedValue({ id: "c1", status: "pending_approval" });
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }));
    expect(await screen.findByText("Post removed")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Restore c1" }));
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
    await waitFor(() => expect(restore).toHaveBeenCalledWith("c1"));
  });

  it("closes the Undo toast when the page is left", async () => {
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <RoadmapReviewClient roadmapId="r1" />
        <ToastContainer />
      </QueryClientProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }));
    expect(await screen.findByText("Post removed")).toBeInTheDocument();
    rerender(
      <QueryClientProvider client={queryClient}>
        <ToastContainer />
      </QueryClientProvider>
    );
    expect(screen.queryByText("Post removed")).not.toBeInTheDocument();
  });

  it("moves focus to the post's Restore when Undo fails", async () => {
    getRoadmap
      .mockResolvedValueOnce(roadmap("ready"))
      .mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    reject.mockResolvedValue({ id: "c1", status: "rejected", rejection_reason: null });
    restore.mockRejectedValue(new Error("network"));
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }), { detail: 0 });
    const undo = await screen.findByRole("button", { name: "Undo" });
    await screen.findByRole("button", { name: "Restore c1" });
    fireEvent.click(undo);
    await waitFor(() => expect(errorToast()).toHaveTextContent("We could not restore this post. Try again."));
    await waitFor(() => expect(screen.getByRole("button", { name: "Restore c1" })).toHaveFocus());
  });

  it("explains a failed remove", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready"));
    reject.mockRejectedValue(new Error("network"));
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }));
    await waitFor(() => expect(errorToast()).toHaveTextContent("We could not remove this post. Try again."));
    expect(screen.getByRole("button", { name: "Remove c1" })).toBeEnabled();
  });

  it("explains a remove refused because the plan is scheduled, then refetches", async () => {
    getRoadmap.mockResolvedValueOnce(roadmap("ready")).mockResolvedValue(roadmap("approved"));
    reject.mockRejectedValue(
      new APIError("This week plan is already scheduled.", "PLAN_NOT_EDITABLE", 409, { plan_status: "approved" })
    );
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Remove c1" }));
    await waitFor(() => expect(errorToast()).toHaveTextContent("This week plan is already scheduled."));
    expect(await screen.findByText("Scheduled. 2 posts go out Tue 8 Dec.")).toBeInTheDocument();
    expect(getRoadmap).toHaveBeenCalledTimes(2);
  });

  it("explains a restore refused by plan state when the server sends other text", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    restore.mockRejectedValue(new APIError("raw", "PLAN_NOT_EDITABLE", 409, { plan_status: "generating" }));
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Restore c1" }));
    await waitFor(() => expect(errorToast()).toHaveTextContent("This week plan is not ready yet."));
  });

  it("keeps a removed post removed after a reload and leaves it out of the summary", async () => {
    getRoadmap.mockResolvedValue(roadmap("ready", [removed("c1"), waiting("c2")]));
    renderReview();
    expect(await screen.findByRole("button", { name: "Restore c1" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Schedule 1 post" })).toBeInTheDocument();
    expect(screen.getByText("1 post: 1 LinkedIn. Tue 8 Dec at 9:00 AM.")).toBeInTheDocument();
  });

  it("shows progress lines from this plan's client settings while writing", async () => {
    getClient.mockResolvedValue({
      id: "plan-client",
      roadmap_config: {
        linkedin_count: 3,
        twitter_count: 0,
        facebook_count: 0,
        instagram_count: 0,
        blog_enabled: true,
        images_enabled: false,
      },
    });
    getRoadmap.mockResolvedValue({
      ...roadmap("generating", [waiting("c1")]),
      generate_images: false,
    });
    renderReview();
    expect(await screen.findByText("Writing 3 LinkedIn posts")).toBeInTheDocument();
    expect(getClient).toHaveBeenCalledWith("plan-client");
    expect(screen.getByText("Writing your blog article")).toBeInTheDocument();
    expect(screen.queryByText(/X post/)).not.toBeInTheDocument();
    expect(screen.queryByText(/image/i)).not.toBeInTheDocument();
    expect(screen.getByRole("status", { name: "" }).getAttribute("aria-atomic")).toBe("false");
  });

  it("offers Retry when the plan cannot be loaded while writing", async () => {
    getRoadmap.mockRejectedValueOnce(new Error("down")).mockResolvedValue(roadmap("ready"));
    renderReview();
    expect(await screen.findByText("We could not load your week plan. Try again.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "Schedule 2 posts" })).toBeInTheDocument();
  });

  it("offers Retry when the plan's client cannot be loaded while writing", async () => {
    getRoadmap.mockResolvedValue(roadmap("generating", []));
    getClient.mockRejectedValue(new Error("down"));
    renderReview();
    expect(await screen.findByText("We could not load your week plan. Try again.")).toBeInTheDocument();
  });
});

describe("buildProgressLines", () => {
  const config = {
    linkedin_count: 3,
    twitter_count: 0,
    facebook_count: 0,
    instagram_count: 0,
    blog_enabled: true,
    images_enabled: false,
  };
  const blog = campaign("b", { platform_hint: "blog_full", linkedin_post: null, blog_title: "Title" });
  // A row is saved before its text: it counts only once it has text.
  const empty = campaign("e", { platform_hint: "x", linkedin_post: null });

  it("has only the lanes of the plan settings", () => {
    const lines = buildProgressLines({ skip_blog: false, generate_images: true, campaigns: [] }, config);
    expect(lines.map((l) => l.label)).toEqual(["Writing your blog article", "Writing 3 LinkedIn posts"]);
    expect(lines.every((l) => !l.done)).toBe(true);
  });

  it("checks a lane when it has that many posts with text in that lane", () => {
    const two = buildProgressLines(
      { skip_blog: false, generate_images: false, campaigns: [blog, empty, campaign("1"), campaign("2")] },
      config
    );
    expect(two).toEqual([
      { label: "Writing your blog article", done: true },
      { label: "Writing 3 LinkedIn posts", done: false },
    ]);
    const three = buildProgressLines(
      { skip_blog: false, generate_images: false, campaigns: [blog, campaign("1"), campaign("2"), campaign("3")] },
      config
    );
    expect(three.every((l) => l.done)).toBe(true);
  });

  it("does not count a row of another lane", () => {
    // LinkedIn text on an X row does not count for LinkedIn.
    const stray = campaign("s", { platform_hint: "x" });
    const lines = buildProgressLines(
      { skip_blog: true, generate_images: false, campaigns: [campaign("1"), campaign("2"), stray] },
      config
    );
    expect(lines).toEqual([{ label: "Writing 3 LinkedIn posts", done: false }]);
  });

  it("leaves the blog line open until the blog has a title", () => {
    const untitled = campaign("b", { platform_hint: "blog_full", linkedin_post: null, blog_title: null });
    const lines = buildProgressLines({ skip_blog: false, generate_images: false, campaigns: [untitled] }, config);
    expect(lines[0]).toEqual({ label: "Writing your blog article", done: false });
  });

  it("orders lanes blog, LinkedIn, X, Facebook, Instagram and adds images when on", () => {
    const lines = buildProgressLines(
      { skip_blog: false, generate_images: true, campaigns: [] },
      { linkedin_count: 1, twitter_count: 2, facebook_count: 1, instagram_count: 2, blog_enabled: true, images_enabled: true }
    );
    expect(lines.map((l) => l.label)).toEqual([
      "Writing your blog article",
      "Writing 1 LinkedIn post",
      "Writing 2 X posts",
      "Writing 1 Facebook post",
      "Writing 2 Instagram posts",
      "Making images",
    ]);
  });

  it("falls back to one line when the settings are not loaded", () => {
    expect(buildProgressLines({ skip_blog: true, generate_images: true, campaigns: [] }, null)).toEqual([
      { label: "Writing your posts", done: false },
    ]);
  });
});

describe("schedule summary", () => {
  const li = (id: string, at: string | null) => waiting(id, { scheduled_for: at });
  const x = (id: string, at: string | null) =>
    waiting(id, { platform_hint: "x", linkedin_post: null, x_post: "Hi", scheduled_for: at });

  const twelve = [
    ...["07", "08", "09", "10", "11"].map((d, i) => li(`l${i}`, `2026-12-${d}T12:00:00`)),
    ...["07", "08", "09", "10", "11", "07", "08"].map((d, i) => x(`x${i}`, `2026-12-${d}T${i === 0 ? "10" : "15"}:00:00`)),
  ];

  it("summarises 5 LinkedIn and 7 X posts", () => {
    expect(scheduleSummary(twelve)).toEqual({
      text: "12 posts: 5 LinkedIn, 7 X. Mon 7 Dec to Fri 11 Dec, first at 10:00 AM.",
      count: 12,
    });
  });

  it("adds the posts with no time", () => {
    const summary = scheduleSummary([...twelve, li("n1", null), x("n2", null)]);
    expect(summary.text).toBe(
      "12 posts: 5 LinkedIn, 7 X. Mon 7 Dec to Fri 11 Dec, first at 10:00 AM. 2 not scheduled."
    );
    expect(summary.count).toBe(12);
  });

  it("counts only schedulable posts", () => {
    const summary = scheduleSummary([
      li("a", "2026-12-07T10:00:00"),
      // Scheduled on its own: approve leaves it alone.
      campaign("own", { status: "approved", scheduled_for: "2026-12-08T10:00:00", schedulable: false }),
      campaign("r", { status: "rejected" }),
      campaign("p", { status: "published" }),
      campaign("f", { status: "failed" }),
    ]);
    expect(summary).toEqual({ text: "1 post: 1 LinkedIn. Mon 7 Dec at 10:00 AM.", count: 1 });
  });

  it("asks for a connection when no schedulable post has a time", () => {
    expect(scheduleSummary([li("a", null)])).toEqual({
      text: "Connect an account or blog to schedule these posts.",
      count: 0,
    });
  });

  it("states the scheduled plan, counting approved posts with a time only", () => {
    const scheduled = twelve.map((c) => ({ ...c, status: "approved", schedulable: false }));
    const extra = [
      campaign("pub", { status: "published", scheduled_for: "2026-12-12T10:00:00" }),
      campaign("none", { status: "approved", scheduled_for: null }),
    ];
    expect(scheduledSummary([...scheduled, ...extra])).toBe(
      "Scheduled. 12 posts go out Mon 7 Dec to Fri 11 Dec."
    );
  });

  it("states a scheduled plan of one post", () => {
    expect(scheduledSummary([campaign("a")])).toBe("Scheduled. 1 post goes out Tue 8 Dec.");
  });

  it("states a scheduled plan on one day", () => {
    expect(
      scheduledSummary([campaign("a"), campaign("b", { scheduled_for: "2026-12-08T15:00:00" })])
    ).toBe("Scheduled. 2 posts go out Tue 8 Dec.");
  });
});

describe("unscheduledMessage", () => {
  it("uses singular forms for one post", () => {
    expect(unscheduledMessage(1, 1)).toBe(
      "1 post scheduled. 1 post was not scheduled because its account or blog is not connected."
    );
  });
});
