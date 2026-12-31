import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalPanel } from "@/app/(app)/campaigns/[id]/approval-panel";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import { SaveTracker, SaveTrackerProvider } from "@/lib/saveTracker";
import { fetchAPI } from "@/lib/api";
import { formatScheduledDetail } from "@/lib/status";
import type { Campaign, CampaignPostFormatState } from "@/lib/types";

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

/** A wrapper whose client records invalidations, for the Dashboard refresh checks. */
function spiedWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  function Spied({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  }
  return { Spied, invalidate };
}

const mockPush = vi.fn();
const mockRefresh = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush, refresh: mockRefresh }),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

const mockApprove = vi.fn();
const mockReject = vi.fn();
const mockRegenerate = vi.fn();
const mockPatch = vi.fn();
const mockPublishNow = vi.fn();
const mockPublishHeadless = vi.fn();
const mockJobGet = vi.fn();
const mockSchedule = vi.fn();
const mockCancelSchedule = vi.fn();
const mockReschedule = vi.fn();
const mockGetPostFormats = vi.fn().mockResolvedValue({ posts: [] });
const mockRetryPublish = vi.fn();
const mockConfirmLive = vi.fn();
const mockListConnections = vi.fn().mockResolvedValue({ items: [] });
const mockPublishGitHub = vi.fn();

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    approve: (...args: unknown[]) => mockApprove(...args),
    reject: (...args: unknown[]) => mockReject(...args),
    regenerate: (...args: unknown[]) => mockRegenerate(...args),
    patch: (...args: unknown[]) => mockPatch(...args),
    publishNow: (...args: unknown[]) => mockPublishNow(...args),
    publishHeadless: (...args: unknown[]) => mockPublishHeadless(...args),
    schedule: (...args: unknown[]) => mockSchedule(...args),
    cancelSchedule: (...args: unknown[]) => mockCancelSchedule(...args),
    reschedule: (...args: unknown[]) => mockReschedule(...args),
    getPostFormats: (...args: unknown[]) => mockGetPostFormats(...args),
    retryPublish: (...args: unknown[]) => mockRetryPublish(...args),
    confirmLive: (...args: unknown[]) => mockConfirmLive(...args),
  },
  publishingApi: {
    publishGitHub: (...args: unknown[]) => mockPublishGitHub(...args),
    listConnections: (...args: unknown[]) => mockListConnections(...args),
  },
  clientsApi: {
    get: vi.fn().mockResolvedValue({ id: "client-456", name: "Test Client" }),
  },
  jobsApi: {
    get: (...args: unknown[]) => mockJobGet(...args),
  },
  fetchAPI: vi.fn().mockResolvedValue({ items: [{ platform: "wordpress", connected: true }] }),
  APIError: class APIError extends Error {
    code: string;
    status: number;
    constructor(message: string, code: string, status = 0) {
      super(message);
      this.code = code;
      this.status = status;
    }
  },
}));

// s37: the plan's blocked reason; null (not blocked) unless a test sets it.
const plan = vi.hoisted(() => ({ blocked: null as string | null }));
vi.mock("@/hooks/useSubscription", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useSubscription")>()),
  usePlanBlockedReason: () => plan.blocked,
}));

const mockAddToast = vi.fn();
const mockShowUpgradePrompt = vi.fn();

const mockSettleToasts = vi.fn();
vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({ addToast: mockAddToast, settleToasts: mockSettleToasts, showUpgradePrompt: mockShowUpgradePrompt }),
}));

// s22: the publish bar's primary action is always "Publish now".
const PUBLISH = /^publish now$/i;

/** Kit Button: a button with a reason stays focusable and is aria-disabled. */
// A test that seeds post states never leaks them into the next one.
beforeEach(() => {
  mockGetPostFormats.mockResolvedValue({ posts: [] });
});

function expectBlocked(button: HTMLElement) {
  expect(button.getAttribute("aria-disabled") === "true" || (button as HTMLButtonElement).disabled).toBe(true);
}

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "campaign-123",
    client_id: "client-456",
    brain_dump: "test brain dump",
    blog_html: "<p>blog</p>",
    x_post: "x post",
    linkedin_post: "linkedin post",
    image_url: null,
    image_alt: null,
    status: "pending_approval",
    voice_score: null,
    rejection_reason: null,
    scheduled_at: null,
    image_regen_count: 0,
    campaign_type: "blog_full",
    skip_image: false,
    github_pr_url: null,
    roadmap_id: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
    generation_job_status: null,
    instagram_caption: null,
    facebook_post: null,
    threads_post: null,
    ...overrides,
  };
}

/**
 * One Publish results chip (s23), found by its label: "WordPress Failed", plus
 * ": reason" when the chip opens one. Null when absent.
 */
function rowText(results: HTMLElement, platform: string): string | null {
  const row = within(results)
    .queryAllByRole("listitem")
    .find((li) => li.querySelector("[data-chip-label]")?.textContent === platform);
  if (!row) return null;
  const state = row.querySelector("[data-chip-state-text]")?.textContent ?? "";
  const chip = `${platform} ${state}`.trim();
  const controls = row.querySelector("[aria-controls]")?.getAttribute("aria-controls");
  const panel = controls ? document.getElementById(controls) : null;
  const reason = panel?.textContent?.slice(platform.length + 1).trim();
  return reason ? `${chip}: ${reason}` : chip;
}

describe("ApprovalPanel — pending_approval state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders Approve and Reject buttons", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });

  it("calls campaignsApi.approve on Approve click and triggers optimistic status", async () => {
    const onOptimisticStatus = vi.fn();
    mockApprove.mockResolvedValueOnce({ id: "campaign-123", status: "approved", client_id: "client-456" });

    const { Spied, invalidate } = spiedWrapper();
    render(<ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />, { wrapper: Spied });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(onOptimisticStatus).toHaveBeenCalledWith("approved"));
    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
    // The Dashboard and the Content list read ["campaigns"].
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] }));
  });

  it("reverts optimistic status and shows error toast on approve failure", async () => {
    const onOptimisticStatus = vi.fn();
    const { APIError } = await import("@/lib/api");
    mockApprove.mockRejectedValueOnce(new APIError("Approve failed", "INVALID_STATUS_TRANSITION"));

    render(<ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Approve failed", "error"));
    expect(onOptimisticStatus).toHaveBeenCalledWith("pending_approval");
  });

  it("opens reject dialog when Reject is clicked", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("Reject this Campaign?")).toBeInTheDocument();
  });

  it("calls campaignsApi.reject with reason when confirmed", async () => {
    mockReject.mockResolvedValueOnce({ id: "campaign-123", status: "rejected", rejection_reason: "Too vague" });

    const { Spied, invalidate } = spiedWrapper();
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper: Spied });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));

    const textarea = screen.getByPlaceholderText(/reason \(optional\)/i);
    fireEvent.change(textarea, { target: { value: "Too vague" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Reject Campaign" }));

    await waitFor(() => expect(mockReject).toHaveBeenCalledWith("campaign-123", "Too vague"));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
  });

  it("calls campaignsApi.reject with undefined when no reason provided", async () => {
    mockReject.mockResolvedValueOnce({ id: "campaign-123", status: "rejected", rejection_reason: null });

    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Reject Campaign" }));

    await waitFor(() => expect(mockReject).toHaveBeenCalledWith("campaign-123", undefined));
  });

  it("closes reject dialog on Cancel", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("renders the pending actions in the sticky publish bar, full width on mobile (s22)", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    const bar = screen.getByRole("region", { name: "Publish" });
    expect(bar).toHaveClass("fixed", "bottom-0", "border-t", "max-md:z-40");
    const approve = within(bar).getByRole("button", { name: "Approve" });
    const reject = within(bar).getByRole("button", { name: "Reject" });
    expect(approve.parentElement).toBe(reject.parentElement);
    expect(approve.parentElement).toHaveClass("max-md:w-full");
  });
});

describe("ApprovalPanel — pre-publish format validation (Story 27.8)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // s22: Approve reads the verdict fresh from the backend after the saves.
  function makeSeededWrapper(posts: Partial<CampaignPostFormatState>[]) {
    mockGetPostFormats.mockResolvedValue({ posts });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    return function SeededWrapper({ children }: { children: React.ReactNode }) {
      return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    };
  }

  it("blocks approve and shows a toast when a cached leg fails format validation", async () => {
    const onOptimisticStatus = vi.fn();
    const seeded = makeSeededWrapper([
      {
        platform: "x",
        post_format: "poll",
        validation: { valid: false, messages: ["A poll needs a duration."] },
      },
    ]);

    render(
      <ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />,
      { wrapper: seeded },
    );
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith("A poll needs a duration.", "error"),
    );
    // Fast-fail: approval is neither optimistically applied nor sent to the API.
    expect(mockApprove).not.toHaveBeenCalled();
    expect(onOptimisticStatus).not.toHaveBeenCalled();
  });

  it("allows approve when all cached legs are valid", async () => {
    mockApprove.mockResolvedValueOnce({
      id: "campaign-123",
      status: "approved",
      client_id: "client-456",
    });
    const seeded = makeSeededWrapper([
      { platform: "x", post_format: "poll", validation: { valid: true, messages: [] } },
    ]);

    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper: seeded });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));

    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
  });
});

describe("ApprovalPanel, autosave before Approve (s22)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
  });

  function renderWithTracker(tracker: SaveTracker, onOptimisticStatus = vi.fn()) {
    render(
      <SaveTrackerProvider tracker={tracker}>
        <ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />
      </SaveTrackerProvider>,
      { wrapper },
    );
    return onOptimisticStatus;
  }

  it("holds Approve with Saving changes while an edit is waiting", () => {
    const tracker = new SaveTracker();
    tracker.set("post-text-x", { status: "dirty", flush: vi.fn().mockResolvedValue(true) });
    renderWithTracker(tracker);
    expectBlocked(screen.getByRole("button", { name: "Approve" }));
    // Reject waits too, so no save lands on a rejected Campaign (s24).
    expectBlocked(screen.getByRole("button", { name: "Reject" }));
    expect(screen.getAllByText("Saving changes").length).toBeGreaterThan(0);
    expect(mockPatch).not.toHaveBeenCalled();
  });

  it("finishes the waiting saves before approving, and patches nothing itself", async () => {
    mockApprove.mockResolvedValueOnce({ id: "campaign-123", status: "approved", client_id: "client-456" });
    const tracker = new SaveTracker();
    renderWithTracker(tracker);
    const flush = vi.fn().mockResolvedValue(true);
    // A field fails, then is retried by the flush Approve runs.
    act(() => tracker.set("post-text-x", { status: "error", flush }));
    act(() => tracker.set("post-text-x", null));
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
    expect(mockPatch).not.toHaveBeenCalled();
  });

  it("does not approve while a change is not saved", () => {
    const onOptimisticStatus = vi.fn();
    const tracker = new SaveTracker();
    tracker.set("post-text-x", { status: "error", flush: vi.fn().mockResolvedValue(false) });
    renderWithTracker(tracker, onOptimisticStatus);
    const approve = screen.getByRole("button", { name: "Approve" });
    expectBlocked(approve);
    fireEvent.click(approve);
    expect(mockApprove).not.toHaveBeenCalled();
    expect(onOptimisticStatus).not.toHaveBeenCalled();
  });
});

describe("ApprovalPanel — rejected state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the Rewrite from the same notes button", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "rejected" })} />, { wrapper });
    expect(screen.getByRole("button", { name: /rewrite from the same notes/i })).toBeInTheDocument();
  });

  it("calls campaignsApi.regenerate and navigates to new campaign", async () => {
    mockRegenerate.mockResolvedValueOnce({ campaign_id: "new-camp-999", job_id: "job-888" });

    render(<ApprovalPanel campaign={makeCampaign({ status: "rejected" })} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /rewrite from the same notes/i }));

    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith("/campaigns/new-camp-999?job_id=job-888")
    );
  });
});

describe("ApprovalPanel — approved state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the publish bar loading its options while connections load", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    const bar = screen.getByRole("region", { name: "Publish" });
    expect(within(bar).getByRole("status")).toBeInTheDocument();
  });

  it("shows a Pull request open link beside the approved label when a PR is open", () => {
    const url = "https://github.com/acme/blog/pull/7";
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved", github_pr_url: url })} />, { wrapper });
    const link = screen.getByRole("link", { name: /Pull request open/ });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("target", "_blank");
    expect(screen.queryByText("PR OPEN")).not.toBeInTheDocument();
  });

  it("with no connections, a blog Campaign can still publish to the Blog (review item 7)", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items: [] });
    mockPublishHeadless.mockResolvedValueOnce({ article_id: "art-1", slug: "s", status: "published" });

    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });

    const headless = await screen.findByRole("button", { name: "Blog" });
    expect(headless).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/no social accounts connected yet/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Connect a platform" })).toHaveAttribute(
      "href",
      "/clients/client-456/connections",
    );
    const publish = screen.getByRole("button", { name: PUBLISH });
    fireEvent.click(publish);
    await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalledWith("campaign-123"));
    expect(mockPublishNow).not.toHaveBeenCalled();
    // Stays on the Campaign page.
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("with no connections, a social-only Campaign shows only the Connect a platform CTA", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items: [] });

    render(
      <ApprovalPanel campaign={makeCampaign({ status: "approved", campaign_type: "social_only", blog_html: null })} />,
      { wrapper },
    );

    expect(await screen.findByText(/connect a platform to publish/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Blog" })).not.toBeInTheDocument();
    // "campaign-123" is not a UUID, so the link carries no way back.
    expect(screen.getByRole("link", { name: "Connect a platform" })).toHaveAttribute(
      "href",
      "/clients/client-456/connections",
    );
    expect(screen.queryByRole("button", { name: PUBLISH })).not.toBeInTheDocument();
  });
});

describe("ApprovalPanel — Connect comes back here (s32)", () => {
  it("passes the Campaign return with its id on Connect a platform", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items: [] });
    const id = "33333333-4444-4555-8666-777777777777";
    render(
      <ApprovalPanel campaign={makeCampaign({ id, status: "approved", campaign_type: "social_only", blog_html: null })} />,
      { wrapper },
    );
    expect(await screen.findByRole("link", { name: "Connect a platform" })).toHaveAttribute(
      "href",
      `/clients/client-456/connections?return_to=campaign&campaign_id=${id}`,
    );
  });
});

describe("ApprovalPanel — publish now", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // Headless is always selected by default so this is called on every Publish Now
    mockPublishHeadless.mockResolvedValue({ article_id: "art-1", slug: "test-article", status: "published" });
  });

  async function renderApprovedWithPlatforms() {
    const utils = render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    // Wait for platforms to load (fetchAPI returns items with wordpress)
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
    return utils;
  }

  it("Publish now button calls campaignsApi.publishNow (and publishHeadless since headless selected by default)", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-111" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalledWith("campaign-123"));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: true }));
  });

  it("shows Publishing... state while job is in-flight", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-222" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    // The bar lists each sent post while the job runs.
    const results = await screen.findByRole("list", { name: "Publish results" });
    await waitFor(() => expect(results).toHaveTextContent(/WordPress\s*Publishing/));
  });

  it("stays on the Campaign and lists each sent platform when the job completes", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-333" });
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"wordpress":"success"}' });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    // Polling fires every 2s; on a complete job the panel refreshes in place.
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled(), { timeout: 6000 });
    expect(mockPush).not.toHaveBeenCalled();
    const results = screen.getByRole("list", { name: "Publish results" });
    expect(rowText(results, "WordPress")).toBe("WordPress Published");
    expect(rowText(results, "Blog")).toBe("Blog Published");
    expect(mockAddToast).toHaveBeenCalledWith("Published to 2 platforms.", "success");
  }, 10000);

  it("shows a skipped platform with its reason and keeps the skipped toast", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        { platform: "linkedin", connected: true },
      ],
    });
    mockGetPostFormats.mockResolvedValue({ posts: [{ platform: "linkedin", post_format: "feed" }] });
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-skip" });
    mockJobGet.mockResolvedValue({
      status: "complete",
      error_details: '{"wordpress":"success","linkedin":"skipped"}',
    });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    const results = await screen.findByRole("list", { name: "Publish results" }, { timeout: 6000 });
    await waitFor(
      () => expect(rowText(results, "LinkedIn Post")).toBe("LinkedIn Post Skipped: Nothing to post for this format"),
      { timeout: 6000 },
    );
    expect(mockAddToast).toHaveBeenCalledWith(
      "Published to 2 platforms. LinkedIn skipped: nothing to post for that format.",
      "success",
    );
  }, 10000);

  it("shows error toast when polling detects job failure", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-444" });
    mockJobGet.mockResolvedValue({ status: "failed", error_details: '{"wordpress":"auth failed"}' });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(
      expect.stringContaining("platforms failed"),
      "error",
      { about: ["campaign-123:wordpress"] },
    ), { timeout: 6000 });
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled(), { timeout: 6000 });
  });

  it("shows error toast when publishNow API call fails", async () => {
    const { APIError } = await import("@/lib/api");
    mockPublishNow.mockRejectedValueOnce(new APIError("No platform connections", "NO_PLATFORM_CONNECTIONS"));

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("No platform connections", "error"));
  });
});

describe("ApprovalPanel — published state", () => {
  it("shows Published footer with date", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "published", updated_at: "2026-07-03T14:30:00Z" })} />, { wrapper });
    expect(screen.getByText("Published")).toBeInTheDocument();
  });

  it("does not show Approve/Reject buttons in published state", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "published" })} />, { wrapper });
    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reject/i })).not.toBeInTheDocument();
  });
});

describe("ApprovalPanel — schedule picker", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // Headless is selected by default; schedule handler calls publishHeadless with scheduled_at
    mockPublishHeadless.mockResolvedValue({ article_id: "art-1", slug: "test-article", status: "scheduled" });
  });

  async function renderApprovedWithPlatforms() {
    const utils = render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
    return utils;
  }

  it("Schedule button click shows datetime picker with presets and timezone note", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    // Presets are always shown in picker
    expect(screen.getByRole("button", { name: /tomorrow 9 am/i })).toBeInTheDocument();
    expect(screen.getByText(/^Times are in /)).toBeInTheDocument();
  });

  it("Confirm schedule button is disabled when no datetime selected", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    expectBlocked(screen.getByRole("button", { name: /^schedule 2 platforms$/i }));
  });

  it("selecting a preset chip enables the Confirm button", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Click a preset (any future date)
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));

    expect(screen.getByRole("button", { name: /^schedule 2 platforms$/i })).not.toHaveAttribute("aria-disabled", "true");
  });

  it("shows past-time error and disables Confirm when custom past datetime is selected", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Reveal the custom input
    fireEvent.click(screen.getByRole("button", { name: /^custom$/i }));
    const input = screen.getByLabelText(/schedule date/i);
    // Set a past date
    fireEvent.change(input, { target: { value: "2020-01-01T00:00" } });

    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getAllByText("Choose a time in the future")).toHaveLength(1);
    expectBlocked(screen.getByRole("button", { name: /^schedule 2 platforms$/i }));
  });

  it("calls campaignsApi.schedule with ISO UTC string on Confirm click via custom input", async () => {
    mockSchedule.mockResolvedValueOnce({ job_id: "job-555", scheduled_at: "2099-01-01T12:00:00Z" });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Use Custom chip to type a date
    fireEvent.click(screen.getByRole("button", { name: /^custom$/i }));
    const input = screen.getByLabelText(/schedule date/i);
    fireEvent.change(input, { target: { value: "2099-01-01T12:00" } });

    fireEvent.click(screen.getByRole("button", { name: /^schedule 2 platforms$/i }));

    await waitFor(() =>
      expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.stringContaining("2099"), ["wordpress"], { withBlog: true }),
    );
    // Stays on the Campaign page.
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockPush).not.toHaveBeenCalled();
  });

  it("shows error toast when scheduling API call fails", async () => {
    const { APIError } = await import("@/lib/api");
    mockSchedule.mockRejectedValueOnce(new APIError("Scheduling failed.", "SCHEDULED_TIME_IN_PAST"));

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Use a preset to get a valid future time
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));

    fireEvent.click(screen.getByRole("button", { name: /^schedule 2 platforms$/i }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Scheduling failed.", "error"));
  });

  it("Cancel in picker hides the picker", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    // Picker is open: preset chips and Confirm/Cancel are visible
    expect(screen.getByRole("button", { name: /^schedule 2 platforms$/i })).toBeInTheDocument();

    // The Cancel button inside the picker
    const cancelBtns = screen.getAllByRole("button", { name: /^cancel$/i });
    fireEvent.click(cancelBtns[cancelBtns.length - 1]);

    expect(screen.queryByRole("button", { name: /^schedule 2 platforms$/i })).not.toBeInTheDocument();
  });
});

describe("ApprovalPanel — scheduled state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows scheduled footer when campaign.status=approved and scheduled_at is set", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );
    expect(screen.getByRole("list", { name: "What goes out when" })).toHaveTextContent(/^Posts: Scheduled for .*2099/);
    // Change time and Unschedule moved to the page header (s24).
    expect(screen.queryByRole("button", { name: /cancel schedule|reschedule|unschedule/i })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View in calendar" })).toHaveAttribute("href", "/calendar");
  });

  it("lists the scheduled platforms with their formats", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), {
      posts: [
        { platform: "instagram", post_format: "reel", available_formats: ["feed", "reel"], locked: false },
        { platform: "linkedin", post_format: "video", available_formats: ["feed", "video"], locked: false },
      ],
    });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({
            status: "approved",
            scheduled_at: "2099-07-10T13:00:00Z",
            scheduled_platforms: ["instagram", "linkedin"],
          })}
        />
      </QueryClientProvider>,
    );
    expect(screen.getByText("Instagram Reel, LinkedIn Video:")).toBeInTheDocument();
  });

  it("says All connected platforms for an empty stored list", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z", scheduled_platforms: [] })}
      />,
      { wrapper },
    );
    expect(screen.getByText("All connected platforms:")).toBeInTheDocument();
  });

  describe("with only the Blog scheduled", () => {
    const AT = "2099-07-10T13:00:00Z";
    const blogOnly = (overrides: Partial<Campaign> = {}) =>
      makeCampaign({
        status: "approved",
        article_id: "a1",
        article_slug: "a-post",
        article_status: "hidden",
        article_scheduled_at: AT,
        ...overrides,
      });

    beforeEach(() => {
      vi.mocked(fetchAPI).mockResolvedValue({ items: [{ platform: "wordpress", connected: true }] });
      mockPublishNow.mockResolvedValue({ job_id: "job-1" });
      mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
    });
    afterEach(() => {
      vi.mocked(fetchAPI).mockResolvedValue({ items: [{ platform: "wordpress", connected: true }] });
    });

    it("keeps the posts' own controls, and says when the Blog goes out", async () => {
      render(<ApprovalPanel campaign={blogOnly()} />, { wrapper });
      expect(await screen.findByRole("button", { name: PUBLISH })).toBeEnabled();
      expect(screen.getByRole("button", { name: /^schedule$/i })).toBeInTheDocument();
      expect(screen.getByText(`Blog scheduled for ${formatScheduledDetail(AT)}.`)).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "View in calendar" })).toBeInTheDocument();
    });

    it("does not let the Blog chip be chosen, and never sends the Blog again", async () => {
      render(<ApprovalPanel campaign={blogOnly()} />, { wrapper });
      const chip = await screen.findByRole("button", { name: "Blog, already scheduled" });
      expect(chip).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(chip);
      expect(chip).toHaveAttribute("aria-pressed", "false");
      fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
      await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: true }));
      expect(mockPublishHeadless).not.toHaveBeenCalled();
    });

    it("offers nothing to publish when the Blog is the only place to go", async () => {
      vi.mocked(fetchAPI).mockResolvedValue({ items: [] });
      render(<ApprovalPanel campaign={blogOnly()} />, { wrapper });
      await screen.findByRole("button", { name: "Blog, already scheduled" });
      expect(screen.queryByRole("button", { name: PUBLISH })).toBeNull();
      expect(screen.queryByRole("button", { name: /^schedule$/i })).toBeNull();
    });

    it("says a passed time is still tried, never Scheduled for a past time", async () => {
      render(<ApprovalPanel campaign={blogOnly({ article_scheduled_at: "2026-01-05T09:00:00" })} />, { wrapper });
      expect(await screen.findByText(/^The Blog was due .+ and has not gone out yet\. We keep trying\.$/)).toBeInTheDocument();
      expect(screen.queryByText(/scheduled for/i)).toBeNull();
    });

    it("follows newer server data after a Publish now here", async () => {
      mockPublishHeadless.mockResolvedValue({ article_id: "a1", slug: "a-post", status: "published" });
      vi.mocked(fetchAPI).mockResolvedValue({ items: [] });
      const before = blogOnly({ article_scheduled_at: null });
      const { rerender } = render(<ApprovalPanel campaign={before} />, { wrapper });
      fireEvent.click(await screen.findByRole("button", { name: PUBLISH }));
      await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalled());
      const line = () => screen.getByText("Blog:").closest("li")!;
      // The page still has the old article: what was done here counts.
      rerender(<ApprovalPanel campaign={{ ...before, status: "published" }} />);
      await waitFor(() => expect(line()).toHaveTextContent("Published."));
      // The server's own answer takes over, also when it was hidden since.
      rerender(<ApprovalPanel campaign={{ ...before, status: "published", article_status: "published" }} />);
      expect(line()).toHaveTextContent("Published.");
      rerender(<ApprovalPanel campaign={{ ...before, status: "published", article_status: "hidden" }} />);
      expect(line()).toHaveTextContent("Hidden.");
    });
  });

  it("does not read a stored list with only the Blog as All connected platforms", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "approved",
          scheduled_at: "2099-07-10T13:00:00Z",
          scheduled_platforms: ["headless"],
        })}
      />,
      { wrapper },
    );
    expect(screen.queryByText("All connected platforms:")).toBeNull();
    expect(screen.getByText("Blog:")).toBeInTheDocument();
  });

  it("calls an article hidden without a time Hidden", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "published", article_id: "a1", article_slug: "a-post", article_status: "hidden" })}
      />,
      { wrapper },
    );
    expect(screen.getByText("Blog:").closest("li")).toHaveTextContent(/^Blog: Hidden\./);
  });

  it("adds the Blog to the posts at the same time, and gives it its own line at another", () => {
    const posts = { status: "approved" as const, scheduled_at: "2099-07-10T13:00:00Z", scheduled_platforms: ["x"] };
    const times = () => screen.getAllByRole("listitem").map((li) => li.textContent);
    const { unmount } = render(
      <ApprovalPanel campaign={makeCampaign({ ...posts, article_scheduled_at: "2099-07-10T13:00:00Z" })} />,
      { wrapper },
    );
    expect(times()).toEqual([`X Post, Blog: Scheduled for ${formatScheduledDetail("2099-07-10T13:00:00Z")}.`]);
    unmount();

    render(
      <ApprovalPanel campaign={makeCampaign({ ...posts, article_scheduled_at: "2099-07-12T13:00:00Z" })} />,
      { wrapper },
    );
    expect(times()).toEqual([
      `X Post: Scheduled for ${formatScheduledDetail("2099-07-10T13:00:00Z")}.`,
      `Blog: Scheduled for ${formatScheduledDetail("2099-07-12T13:00:00Z")}.`,
    ]);
  });

  it("does not call a Blog that still waits Published", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "published",
          article_id: "a1",
          article_slug: "a-post",
          article_status: "hidden",
          article_scheduled_at: "2099-07-10T13:00:00Z",
        })}
      />,
      { wrapper },
    );
    const line = screen.getByText("Blog:").closest("li")!;
    expect(line).toHaveTextContent(/Scheduled for .*10 Jul 2099/);
    expect(line).not.toHaveTextContent("Published");
  });

  it("shows the date only when the list is not known", () => {
    const { container } = render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z", scheduled_platforms: null })}
      />,
      { wrapper },
    );
    expect(container.querySelector("[data-scheduled-platforms]")).toBeNull();
  });

  it("does not show Publish now button in scheduled state", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: PUBLISH })).not.toBeInTheDocument();
  });

  it("failed campaign whose writing failed: no bar (no Approve/Reject buttons shown)", () => {
    render(
      <ApprovalPanel campaign={makeCampaign({ status: "failed" })} />,
      { wrapper },
    );

    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reject/i })).not.toBeInTheDocument();
  });

});

describe("ApprovalPanel — destination chips", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPublishHeadless.mockResolvedValue({ article_id: "art-1", slug: "test-slug", status: "published" });
    mockPublishNow.mockResolvedValue({ job_id: "job-chip-1" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
  });

  async function renderApprovedWithPlatforms() {
    const utils = render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
    return utils;
  }

  it("renders WordPress and Blog chips after connections load", async () => {
    await renderApprovedWithPlatforms();
    expect(screen.getByRole("button", { name: /wordpress/i, hidden: false })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Blog", hidden: false })).toBeInTheDocument();
  });

  it("all chips are selected by default (aria-pressed=true)", async () => {
    await renderApprovedWithPlatforms();
    const chips = screen.getAllByRole("button").filter((btn) => btn.getAttribute("aria-pressed") !== null);
    chips.forEach((chip) => expect(chip).toHaveAttribute("aria-pressed", "true"));
  });

  it("toggling a chip deselects it (aria-pressed becomes false)", async () => {
    await renderApprovedWithPlatforms();
    const wpChip = screen.getByRole("button", { name: /wordpress/i });
    fireEvent.click(wpChip);
    expect(wpChip).toHaveAttribute("aria-pressed", "false");
  });

  it("Publish now is disabled when all chips are deselected", async () => {
    await renderApprovedWithPlatforms();
    // Deselect all
    const chips = screen.getAllByRole("button").filter((btn) => btn.getAttribute("aria-pressed") !== null);
    chips.forEach((chip) => fireEvent.click(chip));
    expectBlocked(screen.getByRole("button", { name: PUBLISH }));
  });

  it("says Choose at least one post when nothing is ticked", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /wordpress/i }));
    fireEvent.click(screen.getByRole("button", { name: "Blog" }));
    expectBlocked(screen.getByRole("button", { name: PUBLISH }));
    expect(screen.getAllByText("Choose at least one post").length).toBeGreaterThan(0);
  });

  it("says Published to YouTube when only the Short went out", async () => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({ items: [{ platform: "youtube", connected: true }] });
    mockGetPostFormats.mockResolvedValue({
      posts: [
        {
          platform: "youtube",
          post_format: "short",
          available_formats: ["short"],
          locked: false,
          included: true,
          publish_ready: true,
          media_refs: ["v1"],
          validation: { valid: true, messages: [] },
          content: { title: "T", visibility: "public" },
        },
      ],
    });
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-yt" });
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"youtube":"success"}' });
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved", campaign_type: "social_only", blog_html: null })} />, { wrapper });
    await screen.findByRole("button", { name: /YouTube Short/ });
    await waitFor(() => expect(screen.getByRole("button", { name: PUBLISH })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["youtube"], expect.anything()));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Published to YouTube.", "success"), { timeout: 5000 });
  });

  describe("a save on its way", () => {
    const NOT_SAVED = "Some changes are not saved. Retry them first.";
    async function withSave(isBackInReview?: () => boolean) {
      const tracker = new SaveTracker();
      let settle: (ok: boolean) => void = () => undefined;
      const save = new Promise<boolean>((resolve) => (settle = resolve));
      render(
        <SaveTrackerProvider tracker={tracker}>
          <ApprovalPanel campaign={makeCampaign({ status: "approved" })} isBackInReview={isBackInReview} />
        </SaveTrackerProvider>,
        { wrapper },
      );
      await screen.findByRole("button", { name: "WordPress" });
      act(() => tracker.set("post-choice-youtube-visibility", { status: "saving", flush: () => save }));
      return (ok: boolean) => act(async () => settle(ok));
    }
    const schedule = () => {
      fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
      fireEvent.click(screen.getByRole("button", { name: /custom/i }));
      fireEvent.change(document.querySelector('input[type="datetime-local"]')!, { target: { value: "2099-01-01T12:00" } });
      fireEvent.click(screen.getByRole("button", { name: /^Schedule (WordPress|\d)/ }));
    };
    const publish = () => fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    const nothingSent = () => {
      expect(mockPublishHeadless).not.toHaveBeenCalled();
      expect(mockPublishNow).not.toHaveBeenCalled();
      expect(mockSchedule).not.toHaveBeenCalled();
    };

    it("Publish now waits for it, then sends", async () => {
      mockPublishNow.mockResolvedValueOnce({ job_id: "job-1" });
      mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
      const settle = await withSave();
      publish();
      await act(async () => undefined);
      nothingSent();
      await settle(true);
      await waitFor(() => expect(mockPublishNow).toHaveBeenCalledTimes(1));
    });

    it("Schedule waits for it, then sends", async () => {
      mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
      const settle = await withSave();
      schedule();
      await act(async () => undefined);
      nothingSent();
      await settle(true);
      await waitFor(() => expect(mockSchedule).toHaveBeenCalledTimes(1));
    });

    it.each([["Publish now", publish], ["Schedule", schedule]])("%s stops when it fails, and says so", async (_name, press) => {
      const settle = await withSave();
      press();
      await settle(false);
      await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(NOT_SAVED, "error"));
      nothingSent();
      // Ready for another press.
      expect(screen.getByRole("button", { name: /^(Publish now|Schedule (WordPress|\d).*)$/ })).toBeEnabled();
    });

    it.each([["Publish now", publish], ["Schedule", schedule]])("%s stops when the edit needs a new review", async (_name, press) => {
      const settle = await withSave(() => true);
      press();
      await settle(true);
      await act(async () => undefined);
      nothingSent();
      expect(mockAddToast).not.toHaveBeenCalled();
    });
  });

  it("publishNow with only connected platform selected skips publishHeadless", async () => {
    await renderApprovedWithPlatforms();
    // Deselect Blog chip
    const headlessChip = screen.getByRole("button", { name: "Blog" });
    fireEvent.click(headlessChip);
    expect(headlessChip).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: false }));
    expect(mockPublishHeadless).not.toHaveBeenCalled();
  });

  const STAYS_HIDDEN = "The Blog is not ticked, so the article stays hidden.";

  it("says what happens to the Blog when it is unticked, and tells the schedule", async () => {
    mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
    await renderApprovedWithPlatforms();
    expect(screen.queryByText(STAYS_HIDDEN)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Blog" }));
    expect(screen.getByText(STAYS_HIDDEN)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    fireEvent.click(screen.getByRole("button", { name: /custom/i }));
    fireEvent.change(document.querySelector('input[type="datetime-local"]')!, { target: { value: "2099-01-01T12:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule WordPress" }));
    await waitFor(() =>
      expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.any(String), ["wordpress"], { withBlog: false }),
    );
    expect(mockPublishHeadless).not.toHaveBeenCalled();
  });

  it("never sends or offers a Blog that is already live, and promises nothing about it", async () => {
    mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "approved",
          article_id: "a1",
          article_slug: "a-post",
          article_status: "published",
          article_scheduled_at: null,
        })}
      />,
      { wrapper },
    );
    const chip = await screen.findByRole("button", { name: "Blog, already published" });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(screen.queryByText(STAYS_HIDDEN)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Schedule" }));
    fireEvent.click(screen.getByRole("button", { name: /custom/i }));
    fireEvent.change(document.querySelector('input[type="datetime-local"]')!, { target: { value: "2099-01-01T12:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule WordPress" }));
    await waitFor(() => expect(mockSchedule).toHaveBeenCalled());
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockPublishHeadless).not.toHaveBeenCalled();
    expect(mockAddToast).toHaveBeenCalledTimes(1);
    expect(mockAddToast).toHaveBeenCalledWith(expect.stringMatching(/^Scheduled WordPress for /), "success");
  });

  describe("a Blog that somebody unscheduled", () => {
    const HELD = "The Blog was unscheduled, so it stays hidden. Tick Blog to include it.";
    const held = (overrides: Partial<Campaign> = {}) =>
      makeCampaign({
        status: "approved",
        article_id: "a1",
        article_slug: "a-post",
        article_status: "hidden",
        article_scheduled_at: null,
        article_unscheduled_reason: "by_hand",
        ...overrides,
      });
    const blog = () => screen.findByRole("button", { name: "Blog" });

    it("starts unticked, says so, and goes nowhere with Publish now", async () => {
      render(<ApprovalPanel campaign={held()} />, { wrapper });
      expect(await blog()).toHaveAttribute("aria-pressed", "false");
      expect(screen.getByText(HELD)).toBeInTheDocument();
      expect(screen.queryByText(STAYS_HIDDEN)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
      await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: false }));
      expect(mockPublishHeadless).not.toHaveBeenCalled();
    });

    it("goes out once it is ticked by hand", async () => {
      render(<ApprovalPanel campaign={held()} />, { wrapper });
      fireEvent.click(await blog());
      expect(await blog()).toHaveAttribute("aria-pressed", "true");
      expect(screen.queryByText(HELD)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
      await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalled());
      await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: true }));
    });

    it("is unticked again when it is unscheduled on this page, also after a tick from before", async () => {
      const free = held({ article_unscheduled_reason: null });
      const { rerender } = render(<ApprovalPanel campaign={free} />, { wrapper });
      fireEvent.click(await blog());
      fireEvent.click(await blog());
      expect(await blog()).toHaveAttribute("aria-pressed", "true");
      rerender(<ApprovalPanel campaign={held({ article_unscheduled_reason: null, article_scheduled_at: "2099-07-10T13:00:00Z" })} />);
      expect(screen.getByRole("button", { name: "Blog, already scheduled" })).toBeInTheDocument();
      rerender(<ApprovalPanel campaign={held()} />);
      expect(await blog()).toHaveAttribute("aria-pressed", "false");
      expect(screen.getByRole("button", { name: /wordpress/i })).toHaveAttribute("aria-pressed", "true");
    });

    it("starts unticked under Publish to more platforms, each time it opens", async () => {
      render(<ApprovalPanel campaign={held({ status: "published" })} />, { wrapper });
      fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
      expect(await blog()).toHaveAttribute("aria-pressed", "false");
      expect(screen.getByText(HELD)).toBeInTheDocument();
      fireEvent.click(await blog());
      fireEvent.click(screen.getByRole("button", { name: "Hide publish options" }));
      fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
      expect(await blog()).toHaveAttribute("aria-pressed", "false");
    });

    it("says it in Needs review too, where the chips are only a record", async () => {
      render(<ApprovalPanel campaign={held({ status: "pending_approval" })} />, { wrapper });
      expect(
        await screen.findByText("The Blog was unscheduled, so it stays hidden. You can include it after you approve."),
      ).toBeInTheDocument();
    });

    it.each(["time_passed", "campaign_rejected", null] as const)("keeps the Blog ticked for %s", async (reason) => {
      render(<ApprovalPanel campaign={held({ article_unscheduled_reason: reason })} />, { wrapper });
      expect(await blog()).toHaveAttribute("aria-pressed", "true");
    });
  });

  it("says in the GitHub panel what a commit does to the Blog, and leaves an unticked one out", async () => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        {
          platform: "github_pages",
          connected: true,
          account_identifier: "acme/site",
          github_detection: { detected_framework: "jekyll" },
          direct_commit_default: true,
        },
      ],
    });
    mockPublishGitHub.mockResolvedValue({ job_id: "job-gh" });
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: "Publish to GitHub" }));
    const goesLive = "The article also goes live in your Blog. Untick Blog to keep it hidden.";
    expect(screen.getByText(goesLive)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /open pull request/i }));
    expect(screen.queryByText(goesLive)).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /commit directly/i }));

    fireEvent.click(screen.getByRole("button", { name: "Blog" }));
    expect(screen.queryByText(goesLive)).toBeNull();
    expect(screen.getByText(STAYS_HIDDEN)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and publish" }));
    await waitFor(() =>
      expect(mockPublishGitHub).toHaveBeenCalledWith("campaign-123", expect.objectContaining({ mode: "commit", with_blog: false })),
    );
  });

  it("does not publish to GitHub while a change is not saved", async () => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [
        {
          platform: "github_pages",
          connected: true,
          account_identifier: "acme/site",
          github_detection: { detected_framework: "jekyll" },
          direct_commit_default: true,
        },
      ],
    });
    const tracker = new SaveTracker();
    render(
      <SaveTrackerProvider tracker={tracker}>
        <ApprovalPanel campaign={makeCampaign({ status: "approved" })} />
      </SaveTrackerProvider>,
      { wrapper },
    );
    fireEvent.click(await screen.findByRole("button", { name: "Publish to GitHub" }));
    act(() => tracker.set("post-text-x", { status: "error", flush: async () => false }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm and publish" }));
    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith("Some changes are not saved. Retry them first.", "error"),
    );
    expect(mockPublishGitHub).not.toHaveBeenCalled();
  });

  it.each(["published", "partially_published", "failed"] as const)(
    "does not offer GitHub on a %s Campaign, which the server refuses",
    async (status) => {
      vi.mocked(fetchAPI).mockResolvedValueOnce({
        items: [
          { platform: "wordpress", connected: true },
          { platform: "github_pages", connected: true, account_identifier: "acme/site", github_detection: { detected_framework: "jekyll" } },
        ],
      });
      const publish_job = { id: "j", attempt_count: 1, status: "failed", error_details: '{"webflow":"down"}' };
      render(<ApprovalPanel campaign={makeCampaign({ status, publish_job })} />, { wrapper });
      fireEvent.click(screen.getByRole("button", { name: /^(Publish to more platforms|Choose a new time)$/ }));
      expect(await screen.findByRole("button", { name: "WordPress" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Schedule" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Publish to GitHub" })).toBeNull();
    },
  );

  it("publishNow with only headless chip selected calls publishHeadless but not publishNow", async () => {
    await renderApprovedWithPlatforms();
    // Deselect WordPress chip
    const wpChip = screen.getByRole("button", { name: /wordpress/i });
    fireEvent.click(wpChip);

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalledWith("campaign-123"));
    expect(mockPublishNow).not.toHaveBeenCalled();
  });

  it("offers YouTube once the Campaign has a Short, and names it in the publish (Story 32-5)", async () => {
    const { fetchAPI } = await import("@/lib/api");
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        { platform: "youtube", connected: true, channel_title: "Acme Studio" },
      ],
    });
    mockGetPostFormats.mockResolvedValue({
      posts: [
        {
          platform: "youtube", post_format: "short", available_formats: ["short"], locked: false, included: true,
          media_refs: ["v1"], content: { title: "T", caption: "", visibility: "public" },
          validation: { valid: true, messages: [] },
        },
      ],
    });
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    expect(await screen.findByRole("button", { name: /YouTube Short/ })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: PUBLISH })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalled());
    expect(mockPublishNow.mock.calls[0][1]).toEqual(["wordpress", "youtube"]);
  });

  it("offers no YouTube chip while the Campaign has no Short (Story 32-5)", async () => {
    const { fetchAPI } = await import("@/lib/api");
    mockGetPostFormats.mockResolvedValue({
      posts: [
        { platform: "youtube", post_format: "short", available_formats: ["short"], locked: false, included: false },
      ],
    });
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        { platform: "youtube", connected: true, channel_title: "Acme Studio" },
      ],
    });
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    expect(await screen.findByRole("button", { name: "WordPress" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: /youtube/i })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalled());
    expect(JSON.stringify(mockPublishNow.mock.calls)).not.toContain("youtube");
  });

  it("publishNow with filter passes platforms list when subset is selected", async () => {
    // Mock fetchAPI to return two connected platforms
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        { platform: "linkedin", connected: true },
      ],
    });
    mockGetPostFormats.mockResolvedValue({ posts: [{ platform: "linkedin", post_format: "feed" }] });

    const utils = render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());

    // Deselect linkedin so only wordpress+headless remain
    const liChip = screen.getByRole("button", { name: /linkedin/i });
    fireEvent.click(liChip);

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"], { withBlog: true }));

    utils.unmount();
  });
});

describe("ApprovalPanel — readiness refresh after publish (FN-7)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each([
    ["complete", null],
    ["failed", '{"wordpress":"auth failed"}'],
  ])("invalidates the post-formats and media queries when the publish job is %s", async (status, details) => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    function Seeded({ children }: { children: React.ReactNode }) {
      return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    }
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-fn7" });
    mockJobGet.mockResolvedValue({ status, error_details: details });

    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper: Seeded });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    await waitFor(
      () => expect(invalidate).toHaveBeenCalledWith({ queryKey: postFormatsKey("campaign-123") }),
      { timeout: 6000 },
    );
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaign-media-items", "campaign-123"] });
  }, 10000);

  it("refreshes the leg states as soon as a publish starts (Story 29.11)", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    function Seeded({ children }: { children: React.ReactNode }) {
      return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    }
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-start" });
    // The job never settles here, so only the start-of-publish refresh can match.
    mockJobGet.mockResolvedValue({ status: "running", error_details: null });

    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper: Seeded });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: postFormatsKey("campaign-123") }));
  });
});

describe("ApprovalPanel: per-format readiness (review items 2 and 9)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockPublishNow.mockResolvedValue({ job_id: "job-ready" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
  });

  function seeded(posts: Partial<CampaignPostFormatState>[]) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    return function Seeded({ children }: { children: React.ReactNode }) {
      return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    };
  }

  async function renderSocialOnly(
    items: { platform: string; connected: boolean }[],
    posts: Partial<CampaignPostFormatState>[],
    overrides: Partial<Campaign> = {},
  ) {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items });
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "approved",
          campaign_type: "social_only",
          blog_html: null,
          image_url: null,
          ...overrides,
        })}
      />,
      { wrapper: seeded(posts) },
    );
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());
  }

  it("enables and preselects a valid Instagram Reel with no featured image, and sends it", async () => {
    await renderSocialOnly(
      [{ platform: "instagram", connected: true }],
      [
        {
          platform: "instagram",
          post_format: "reel",
          available_formats: ["feed", "reel"],
          publish_ready: true,
          validation: { valid: true, messages: [] },
        },
      ],
    );
    const chip = screen.getByRole("button", { name: "Instagram Reel" });
    expect(chip).toHaveAttribute("aria-pressed", "true");
    expect(chip).not.toHaveAttribute("aria-disabled");

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["instagram"], { withBlog: true }));
  });

  it("blocks an Instagram Reel without its video with the leg's first message", async () => {
    await renderSocialOnly(
      [{ platform: "instagram", connected: true }],
      [
        {
          platform: "instagram",
          post_format: "reel",
          available_formats: ["feed", "reel"],
          validation: { valid: false, messages: ["Choose a video for this Reel.", "Other."] },
        },
      ],
    );
    // Ticked by default and marked not ready; Publish now waits until it is unticked.
    const chip = screen.getByRole("button", { name: "Instagram Reel, not ready" });
    expect(chip).toHaveAttribute("aria-pressed", "true");
    const publish = screen.getByRole("button", { name: PUBLISH });
    expectBlocked(publish);
    expect(screen.getAllByText("1 post is not ready").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Why Instagram Reel is not ready" }));
    expect(screen.getByText(/Not ready: choose a video for this Reel; other\./)).toBeVisible();
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "false");
    expect(screen.getAllByText("Choose at least one post").length).toBeGreaterThan(0);
    fireEvent.click(publish);
    expect(mockPublishNow).not.toHaveBeenCalled();
  });

  it("never offers, counts or sends a platform removed from the Campaign (s20)", async () => {
    await renderSocialOnly(
      [
        { platform: "instagram", connected: true },
        { platform: "linkedin", connected: true },
      ],
      [
        {
          platform: "instagram",
          post_format: "reel",
          available_formats: ["feed", "reel"],
          included: false,
          validation: { valid: false, messages: ["Choose a video for this Reel."] },
        },
        {
          platform: "linkedin",
          post_format: "feed",
          available_formats: ["feed"],
          included: true,
          validation: { valid: true, messages: [] },
        },
      ],
      { linkedin_post: "LinkedIn text" },
    );
    expect(screen.queryByRole("button", { name: /instagram/i })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"], { withBlog: true }));
  });

  it("says to add a platform when every platform was removed, and holds Publish and Schedule", async () => {
    await renderSocialOnly(
      [{ platform: "instagram", connected: true }],
      [{ platform: "instagram", post_format: "feed", available_formats: ["feed"], included: false }],
    );
    const publish = screen.getByRole("button", { name: PUBLISH });
    const schedule = screen.getByRole("button", { name: /^schedule$/i });
    for (const button of [publish, schedule]) {
      expect(button).toHaveAttribute("aria-disabled", "true");
      const reason = document.getElementById(button.getAttribute("aria-describedby") ?? "");
      expect(reason).toHaveTextContent("Add at least one platform to publish this Campaign.");
    }
    fireEvent.click(publish);
    fireEvent.click(schedule);
    expect(mockPublishNow).not.toHaveBeenCalled();
    expect(screen.queryByText(/timezone/i)).toBeNull();
  });

  it("holds Publish now while a ticked post is not ready, then sends only the ready ones", async () => {
    await renderSocialOnly(
      [
        { platform: "instagram", connected: true },
        { platform: "linkedin", connected: true },
        { platform: "x", connected: true },
      ],
      [
        { platform: "instagram", post_format: "feed", available_formats: ["feed"], validation: { valid: false, messages: ["Post text is 5 characters over the Instagram limit."] } },
        { platform: "linkedin", post_format: "feed", available_formats: ["feed"], validation: { valid: true, messages: [] } },
        { platform: "x", post_format: "thread", available_formats: ["feed", "thread"], publish_ready: false },
      ],
    );
    expect(screen.getAllByText("2 posts are not ready").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Instagram Post, not ready" }));
    expect(screen.getAllByText("1 post is not ready").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "X Thread, not ready" }));
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"], { withBlog: true }));
  });

  it("schedules only the ready platforms, always as an explicit list", async () => {
    mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
    await renderSocialOnly(
      [
        { platform: "instagram", connected: true },
        { platform: "linkedin", connected: true },
        { platform: "x", connected: true },
      ],
      [
        {
          platform: "instagram",
          post_format: "reel",
          available_formats: ["feed", "reel"],
          validation: { valid: true, messages: [] },
        },
        {
          platform: "linkedin",
          post_format: "video",
          available_formats: ["feed", "video"],
          validation: { valid: true, messages: [] },
        },
        { platform: "x", post_format: "feed", available_formats: ["feed"], publish_ready: false },
      ],
      { x_post: "" },
    );
    fireEvent.click(screen.getByRole("button", { name: "X Post, not ready" }));
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule 2 platforms" }));

    await waitFor(() =>
      expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.any(String), ["instagram", "linkedin"], { withBlog: true }),
    );
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockPush).not.toHaveBeenCalled();
  });
});

describe("ApprovalPanel: readiness loading, labels and connections", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
    mockPublishNow.mockResolvedValue({ job_id: "job-r" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
  });

  async function connections(items: Record<string, unknown>[]) {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items });
  }

  function renderWith(
    campaign: Campaign,
    posts?: Partial<CampaignPostFormatState>[],
    props: Partial<React.ComponentProps<typeof ApprovalPanel>> = {},
  ) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    if (posts) qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    return render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel campaign={campaign} {...props} />
      </QueryClientProvider>,
    );
  }

  const socialApproved = (overrides: Partial<Campaign> = {}) =>
    makeCampaign({ status: "approved", campaign_type: "social_only", blog_html: null, ...overrides });

  it("keeps social chips checking, and Publish and Schedule off, until the legs load", async () => {
    let resolveLegs!: (v: unknown) => void;
    mockGetPostFormats.mockReturnValueOnce(
      new Promise((r) => {
        resolveLegs = r;
      }),
    );
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "" }));

    const chip = await screen.findByRole("button", { name: "X Post, checking" });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAttribute("aria-busy", "true");
    expectBlocked(screen.getByRole("button", { name: PUBLISH }));
    expectBlocked(screen.getByRole("button", { name: /^schedule$/i }));
    // Not judged by the Feed rules while loading.
    expect(screen.queryByRole("list", { name: "Not ready to publish" })).not.toBeInTheDocument();
    expect(screen.queryByText("Select at least one destination to publish.")).not.toBeInTheDocument();

    resolveLegs({ posts: [{ platform: "x", post_format: "feed", available_formats: ["feed"], publish_ready: false }] });
    expect(await screen.findByRole("button", { name: "X Post, not ready" })).toBeInTheDocument();
  });

  it("shows an error with Retry, not the Post format rules, when the legs fail to load", async () => {
    mockGetPostFormats
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValueOnce({ posts: [{ platform: "x", post_format: "feed" }] });
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "Ready to go" }));

    expect(await screen.findByText(/Couldn't check which posts are ready/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "X Post, readiness not loaded" })).toHaveAttribute("aria-disabled", "true");
    expectBlocked(screen.getByRole("button", { name: PUBLISH }));

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "X Post" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: PUBLISH })).not.toHaveAttribute("aria-disabled", "true");
  });

  it("judges a Post only by the backend validation (s22)", async () => {
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "a".repeat(281) }), [
      {
        platform: "x",
        post_format: "feed",
        available_formats: ["feed"],
        validation: { valid: false, messages: ["Post text is 1 character over the X limit."] },
      },
    ]);
    expect(await screen.findByRole("button", { name: "X Post, not ready" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Why X Post is not ready" }));
    expect(screen.getByText(/Not ready: post text is 1 character over the X limit\./)).toBeVisible();
  });

  it("names the platform and the account in the chip and links the reason to an editable section", async () => {
    const onGoToPost = vi.fn();
    await connections([{ platform: "instagram", connected: true, account_identifier: "brand" }]);
    renderWith(
      socialApproved(),
      [{ platform: "instagram", post_format: "reel", available_formats: ["feed", "reel"], validation: { valid: false, messages: ["A Reel needs a video."] } }],
      { editablePostSections: ["instagram"], onGoToPost },
    );
    expect(await screen.findByRole("button", { name: "Instagram Reel @brand, not ready" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Why Instagram Reel is not ready" }));
    fireEvent.click(screen.getByRole("button", { name: "Go to Instagram post" }));
    expect(onGoToPost).toHaveBeenCalledWith("instagram");
  });

  it("shows a failed connections fetch as an error with Retry", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>)
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce({ items: [{ platform: "wordpress", connected: true }] });
    renderWith(makeCampaign({ status: "approved" }));

    expect(await screen.findByText(/Couldn't load your connected accounts/)).toBeInTheDocument();
    expect(screen.queryByText(/No social accounts connected yet/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Blog" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: /^WordPress/ })).toBeInTheDocument();
  });

  it("warns on the scheduled footer about a stored platform that is no longer ready", () => {
    renderWith(
      makeCampaign({
        status: "approved",
        x_post: "",
        scheduled_at: "2099-07-10T13:00:00Z",
        scheduled_platforms: ["x", "linkedin"],
      }),
      [
        { platform: "x", post_format: "feed", available_formats: ["feed"], validation: { valid: false, messages: ["Add the post text."] } },
        { platform: "linkedin", post_format: "feed", available_formats: ["feed"], validation: { valid: true, messages: [] } },
      ],
    );
    const needs = screen.getByRole("list", { name: "Not ready to publish" });
    expect(needs).toHaveTextContent("X Post. Not ready: add the post text. It will be skipped unless fixed.");
    expect(needs).not.toHaveTextContent("LinkedIn");
  });

  it.each([
    // The Blog has the time of the posts, so it goes live with them whatever became of its own time.
    ["BLOG_DOWN", "The Blog goes live with the post.", "info"],
    ["NO_CONTENT", "Posts scheduled. The Blog article could not be scheduled.", "error"],
  ])("schedules social first, then the Blog, and says what a Blog failure means: %s", async (code, text, tone) => {
    const { APIError } = await import("@/lib/api");
    mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
    mockPublishHeadless.mockRejectedValueOnce(new APIError("Blog down", code));
    await connections([{ platform: "x", connected: true }]);
    renderWith(makeCampaign({ status: "approved" }), [{ platform: "x", post_format: "feed" }]);

    fireEvent.click(await screen.findByRole("button", { name: /^schedule$/i }));
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule 2 platforms" }));

    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith(text, tone),
    );
    expect(mockSchedule.mock.invocationCallOrder[0]).toBeLessThan(
      mockPublishHeadless.mock.invocationCallOrder[0],
    );
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
  });

  it("names the article, not the Blog, when only the Blog is scheduled", async () => {
    await connections([]);
    renderWith(makeCampaign({ status: "approved" }), []);

    fireEvent.click(await screen.findByRole("button", { name: /^schedule$/i }));
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    expect(screen.getByRole("button", { name: "Schedule the article" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Schedule the Blog" })).toBeNull();
  });
});

describe("ApprovalPanel: republish and partly published footers", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
    mockPublishNow.mockResolvedValue({ job_id: "job-rp" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });
  });

  async function renderPublished(
    status: "published" | "partially_published",
    results: Record<string, string>,
    items: string[],
    overrides: Partial<Campaign> = {},
  ) {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: items.map((platform) => ({ platform, connected: true })),
    });
    // A platform the last job did not reach has a post that is ready to go.
    const posts = items.map((platform) => ({
      platform,
      post_format: "feed",
      ...(platform in results ? { status: results[platform] === "success" ? "published" : "failed" } : {}),
    }));
    mockGetPostFormats.mockResolvedValue({ posts });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({
            status,
            campaign_type: "social_only",
            blog_html: null,
            publish_job: {
              id: "job-1",
              attempt_count: 1,
              status: status === "published" ? "complete" : "failed",
              error_details: JSON.stringify(results),
            },
            ...overrides,
          })}
        />
      </QueryClientProvider>,
    );
  }

  it("locks already published chips and preselects only the platforms not yet reached", async () => {
    await renderPublished("published", { x: "success" }, ["x", "linkedin"], {
      x_post: "x text",
      linkedin_post: "li text",
      image_url: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));

    const x = await screen.findByRole("button", { name: "X Post, already published" });
    expect(x).toHaveAttribute("aria-disabled", "true");
    expect(x).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: "LinkedIn Post" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"], { withBlog: true }));
  });

  it("lists one line per platform on a partly published footer, and offers the failed one again", async () => {
    await renderPublished("partially_published", { x: "success", linkedin: "auth failed" }, [
      "x",
      "linkedin",
      "threads",
    ]);
    const lines = screen.getByRole("list", { name: "Where this Campaign went" });
    expect(within(lines).getAllByRole("listitem").map((li) => li.textContent?.trim())).toEqual([
      "X Post: Published.",
      "LinkedIn Post: Failed.",
    ]);

    fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
    expect(await screen.findByRole("button", { name: "Threads Post" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "X Post, already published" })).toBeInTheDocument();
    // Its card retries it now; here it can get a new time.
    expect(screen.getByRole("button", { name: "LinkedIn Post" })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("ApprovalPanel: published summary from the post states (s23)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
  });

  it("says when each post went out with View live, and names a failure with its post", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items: [] });
    const published = new Date(2026, 5, 18, 9, 2).toISOString().replace(/\.\d{3}Z$/, "");
    const posts = [
      {
        platform: "instagram",
        post_format: "reel",
        available_formats: ["feed", "reel"],
        locked: true,
        status: "published",
        published_at: published,
        permalink: "https://instagram.com/p/abc",
      },
      {
        platform: "linkedin",
        post_format: "feed",
        available_formats: ["feed"],
        locked: false,
        status: "failed",
        publish_error: "LinkedIn refused the post. Reconnect LinkedIn, then retry.",
      },
    ];
    mockGetPostFormats.mockResolvedValue({ posts });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    const onGoToPost = vi.fn();
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({
            status: "partially_published",
            campaign_type: "social_only",
            blog_html: null,
            publish_job: { id: "j", attempt_count: 1, status: "failed", error_details: "{}" },
          })}
          editablePostSections={["linkedin"]}
          onGoToPost={onGoToPost}
        />
      </QueryClientProvider>,
    );
    const lines = screen.getByRole("list", { name: "Where this Campaign went" });
    const [ig, li] = within(lines).getAllByRole("listitem");
    expect(ig).toHaveTextContent(/^Instagram Reel: Published Thu 18 Jun 2026, 9:02 AM\. View live/);
    expect(within(ig).getByRole("link", { name: /View live/ })).toHaveAttribute("href", "https://instagram.com/p/abc");
    expect(li).toHaveTextContent(/^LinkedIn Post: Failed\./);
    fireEvent.click(within(li).getByRole("button", { name: "See what happened to the LinkedIn post" }));
    expect(onGoToPost).toHaveBeenCalledWith("linkedin");
  });

  it("lists a failed publish too, with no Approve or Publish now", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "failed",
          campaign_type: "social_only",
          blog_html: null,
          publish_job: { id: "j", attempt_count: 1, status: "failed", error_details: '{"x":"X returned 500: down"}' },
        })}
      />,
      { wrapper },
    );
    expect(screen.getByRole("list", { name: "Where this Campaign went" })).toHaveTextContent("X Post: Failed");
    expect(screen.queryByRole("button", { name: PUBLISH })).not.toBeInTheDocument();
  });

  it("retries a failed blog destination from its line, with the attempt", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-retry" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "failed",
          publish_job: { id: "j", attempt_count: 1, status: "failed", error_details: '{"wordpress":"auth failed"}' },
        })}
      />,
      { wrapper },
    );
    const line = within(screen.getByRole("list", { name: "Where this Campaign went" })).getByRole("listitem");
    expect(line).toHaveTextContent(/^WordPress: Failed/);
    expect(line).toHaveTextContent("Attempt 1 of 3");
    fireEvent.click(within(line).getByRole("button", { name: "Retry WordPress" }));
    await waitFor(() => expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", "wordpress"));
  });

  it.each([true, false])("the retry of a blog destination waits for a save on its way (saved: %s)", async (saved) => {
    mockRetryPublish.mockResolvedValue({ job_id: "job-retry" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
    const tracker = new SaveTracker();
    let settle: (ok: boolean) => void = () => undefined;
    const flush = () => new Promise<boolean>((resolve) => (settle = resolve));
    render(
      <SaveTrackerProvider tracker={tracker}>
        <ApprovalPanel
          campaign={makeCampaign({
            status: "failed",
            publish_job: { id: "j", attempt_count: 1, status: "failed", error_details: '{"wordpress":"auth failed"}' },
          })}
        />
      </SaveTrackerProvider>,
      { wrapper },
    );
    act(() => tracker.set("post-text-x", { status: "saving", flush }));
    fireEvent.click(screen.getByRole("button", { name: "Retry WordPress" }));
    await act(async () => undefined);
    expect(mockRetryPublish).not.toHaveBeenCalled();
    await act(async () => settle(saved));
    if (saved) await waitFor(() => expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", "wordpress"));
    else {
      expect(mockAddToast).toHaveBeenCalledWith("Some changes are not saved. Retry them first.", "error");
      expect(mockRetryPublish).not.toHaveBeenCalled();
    }
  });

  it("counts no attempt for a blog destination that was never sent", () => {
    const error_details = JSON.stringify({
      wordpress: "The time of this post had passed when the Campaign was approved, so it was not sent. Retry to post it now.",
    });
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "failed", publish_job: { id: "j", attempt_count: 0, status: "failed", error_details } })}
      />,
      { wrapper },
    );
    expect(screen.getByRole("button", { name: "Retry WordPress" })).toBeInTheDocument();
    expect(screen.queryByText(/Attempt/)).toBeNull();
  });

  it("offers no blog retry once the attempts are used up", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "failed",
          publish_job: { id: "j", attempt_count: 3, status: "failed", error_details: '{"webflow":"down"}' },
        })}
      />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: "Retry Webflow" })).not.toBeInTheDocument();
    expect(screen.getByText("Attempt 3 of 3. No retries are left for this publish.")).toBeInTheDocument();
  });

  it("never reads Published on a failed Campaign with no platform lines, and gives the job's reason", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({
          status: "failed",
          publish_failure_reason: "The publish could not start. Try again.",
          publish_job: { id: "j", attempt_count: 1, status: "failed", error_details: '{"general":"boom"}' },
        })}
      />,
      { wrapper },
    );
    expect(screen.getByText("Publishing failed. The publish could not start. Try again.")).toBeInTheDocument();
    expect(screen.queryByText(/^Published/)).not.toBeInTheDocument();
  });
});

describe("ApprovalPanel: Needs review chips and readiness (s24)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
  });

  async function renderWithLegs(campaign: Campaign, posts: Partial<CampaignPostFormatState>[]) {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({ items: [{ platform: "x", connected: true }] });
    mockGetPostFormats.mockResolvedValue({ posts });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel campaign={campaign} />
      </QueryClientProvider>,
    );
  }

  it("never calls a connected social post with no post state Ready", async () => {
    await renderWithLegs(makeCampaign({ status: "approved" }), []);
    expect(await screen.findByRole("button", { name: "X Post, not ready" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "X Post" })).not.toBeInTheDocument();
  });

  it("locks the chips in Needs review, with no danger style on a post that is not ready", async () => {
    await renderWithLegs(makeCampaign({ status: "pending_approval" }), [
      { platform: "x", post_format: "feed", validation: { valid: false, messages: ["Add the post text."] } },
    ]);
    const chip = await screen.findByRole("button", { name: "X Post, not ready" });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip.className).not.toMatch(/danger/);
    fireEvent.click(chip);
    expect(chip).toHaveAttribute("aria-pressed", "true");
  });

  it("finishes the waiting saves before it rejects", async () => {
    mockReject.mockResolvedValueOnce({});
    const flush = vi.fn().mockResolvedValue(true);
    const tracker = new SaveTracker();
    tracker.set("post-text-x", { status: "error", flush });
    render(
      <SaveTrackerProvider tracker={tracker}>
        <ApprovalPanel campaign={makeCampaign()} />
      </SaveTrackerProvider>,
      { wrapper },
    );
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.click(await screen.findByRole("button", { name: "Reject Campaign" }));
    await waitFor(() => expect(mockReject).toHaveBeenCalled());
    expect(flush).toHaveBeenCalled();
    expect(flush.mock.invocationCallOrder[0]).toBeLessThan(mockReject.mock.invocationCallOrder[0]);
  });
});

describe("ApprovalPanel: removed platforms after a partial publish (s20)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
  });

  it("does not name a removed platform as failed", async () => {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: ["x", "linkedin"].map((platform) => ({ platform, connected: true })),
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), {
      posts: [{ platform: "linkedin", post_format: "feed", available_formats: ["feed"], locked: false, included: false }],
    });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({
            status: "partially_published",
            campaign_type: "social_only",
            blog_html: null,
            publish_job: {
              id: "job-1",
              attempt_count: 1,
              status: "failed",
              error_details: JSON.stringify({ x: "success", linkedin: "auth failed" }),
            },
          })}
        />
      </QueryClientProvider>,
    );
    const lines = await screen.findByRole("list", { name: "Where this Campaign went" });
    expect(lines).toHaveTextContent("X Post: Published.");
    expect(lines).not.toHaveTextContent(/LinkedIn/);
  });
});

describe("ApprovalPanel: publish result rows", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
    mockPublishHeadless.mockResolvedValue({ article_id: "art-1", slug: "test-article", status: "published" });
    mockPublishNow.mockResolvedValue({ job_id: "job-rows" });
  });

  async function publishWith(items: string[] = ["wordpress"]) {
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: items.map((platform) => ({ platform, connected: true })),
    });
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    fireEvent.click(await screen.findByRole("button", { name: PUBLISH }));
    return screen.findByRole("list", { name: "Publish results" });
  }

  it("lists a failed job's reason on its row", async () => {
    mockJobGet.mockResolvedValue({ status: "failed", error_details: '{"wordpress":"auth failed"}' });
    const results = await publishWith();
    await waitFor(() => expect(rowText(results, "WordPress")).toBe("WordPress Failed: auth failed"), { timeout: 6000 });
    expect(rowText(results, "Blog")).toBe("Blog Published");
  }, 10000);

  it("reads a complete job with no results as published everywhere (older backends)", async () => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: null });
    const results = await publishWith();
    await waitFor(() => expect(rowText(results, "WordPress")).toBe("WordPress Published"), { timeout: 6000 });
    expect(mockAddToast).toHaveBeenCalledWith("Published to 2 platforms.", "success");
  }, 10000);

  it("shows a sent platform missing from a job that reported others as already published", async () => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"wordpress":"success"}' });
    const results = await publishWith(["wordpress", "webflow"]);
    await waitFor(() => expect(rowText(results, "Webflow")).toBe("Webflow Already published"), { timeout: 6000 });
    expect(rowText(results, "WordPress")).toBe("WordPress Published");
    expect(mockAddToast).toHaveBeenCalledWith("Published to 2 platforms.", "success");
  }, 10000);

  it.each([
    ["success_text_only", "WordPress Published, image could not be attached"],
    ["already_publishing", "WordPress Skipped: Another publish is still running"],
    ["over_limit", "WordPress Failed: Post text is over the limit"],
    ["already_published", "WordPress Already published"],
  ])("shows the %s result on its row", async (value, expected) => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: JSON.stringify({ wordpress: value }) });
    const results = await publishWith();
    await waitFor(() => expect(rowText(results, "WordPress")).toBe(expected), { timeout: 6000 });
  }, 10000);

  it("never counts an already published platform, nor says it when the blog was just published", async () => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"wordpress":"already_published"}' });
    await publishWith();
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Published to the Blog.", "success"), {
      timeout: 6000,
    });
    expect(mockAddToast).not.toHaveBeenCalledWith("Already published to all connected platforms.", "success");
  }, 10000);

  it("says Nothing was published when no platform got a new post", async () => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"wordpress":"over_limit"}' });
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: [{ platform: "wordpress", connected: true }],
    });
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    fireEvent.click(await screen.findByRole("button", { name: "Blog" }));
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Nothing was published.", "success"), {
      timeout: 6000,
    });
    expect(mockPublishHeadless).not.toHaveBeenCalled();
  }, 10000);

  it("goes back to the publish options from the result rows", async () => {
    mockJobGet.mockResolvedValue({ status: "complete", error_details: '{"wordpress":"success"}' });
    const results = await publishWith();
    await waitFor(() => expect(rowText(results, "WordPress")).toBe("WordPress Published"), { timeout: 6000 });
    fireEvent.click(await screen.findByRole("button", { name: "Back to publish options" }));
    expect(screen.queryByRole("list", { name: "Publish results" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "WordPress" })).toBeInTheDocument();
  }, 10000);

  it("keeps a Failed Blog row with its reason when the blog publish fails", async () => {
    const { APIError } = await import("@/lib/api");
    mockPublishHeadless.mockRejectedValueOnce(new APIError("Blog is down", "BLOG_DOWN"));
    const results = await publishWith();
    await waitFor(() => expect(rowText(results, "Blog")).toBe("Blog Failed: Blog is down"));
    expect(results).not.toHaveTextContent("WordPress");
    expect(mockPublishNow).not.toHaveBeenCalled();
  });

  it("keeps the Blog Published row when the social publish then fails", async () => {
    const { APIError } = await import("@/lib/api");
    mockPublishNow.mockRejectedValueOnce(new APIError("No platform connections", "NO_PLATFORM_CONNECTIONS"));
    await publishWith();
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("No platform connections", "error"));
    const results = screen.getByRole("list", { name: "Publish results" });
    expect(rowText(results, "Blog")).toBe("Blog Published");
    expect(results).not.toHaveTextContent("WordPress");
  });

  it("keeps the chips on the page and moves a sent post from Publishing to Published with View live", async () => {
    const leg = {
      platform: "linkedin",
      post_format: "feed",
      available_formats: ["feed"],
      publish_ready: true,
      validation: { valid: true, messages: [] },
      status: "pending",
    };
    mockGetPostFormats.mockResolvedValue({ posts: [leg] });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: [{ platform: "linkedin", connected: true }],
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts: [leg] });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({ status: "approved", campaign_type: "social_only", blog_html: null })}
        />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: PUBLISH }));
    const results = await screen.findByRole("list", { name: "Publish results" });
    expect(results).toHaveAttribute("aria-live", "polite");
    await waitFor(() => expect(rowText(results, "LinkedIn Post")).toBe("LinkedIn Post Publishing"));
    // The worker sent it: the post state says published, with its link.
    act(() => {
      qc.setQueryData(postFormatsKey("campaign-123"), {
        posts: [{ ...leg, status: "published", locked: true, permalink: "https://linkedin.com/feed/update/1" }],
      });
    });
    await waitFor(() => expect(rowText(results, "LinkedIn Post")).toBe("LinkedIn Post Published"));
    expect(within(results).getByRole("link", { name: /View live/ })).toHaveAttribute(
      "href",
      "https://linkedin.com/feed/update/1",
    );
  });

  it.each([
    [{ phase: "uploading", in_flight: true, percent: 40 }, "Uploading 40%"],
    [{ phase: "processing", in_flight: true }, "Processing"],
  ])("shows a running video leg's progress on its row (%o)", async (activity, text) => {
    const leg = {
      platform: "instagram",
      post_format: "reel",
      available_formats: ["feed", "reel"],
      publish_ready: true,
      validation: { valid: true, messages: [] },
      publish_activity: activity,
    };
    mockGetPostFormats.mockResolvedValue({ posts: [leg] });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
    const { fetchAPI } = await import("@/lib/api");
    (fetchAPI as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      items: [{ platform: "instagram", connected: true }],
    });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts: [leg] });
    render(
      <QueryClientProvider client={qc}>
        <ApprovalPanel
          campaign={makeCampaign({ status: "approved", campaign_type: "social_only", blog_html: null })}
        />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: PUBLISH }));
    const results = await screen.findByRole("list", { name: "Publish results" });
    await waitFor(() => expect(results).toHaveTextContent(new RegExp(`Instagram\\s*Reel\\s*${text}`)));
  });
});

describe("ApprovalPanel — toasts sit above the publish bar", () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    const { resetStickyFootersForTest } = await import("@/hooks/useStickyFooter");
    resetStickyFootersForTest();
  });

  function toastBottom(): string {
    return document.documentElement.style.getPropertyValue("--toast-bottom");
  }

  it.each([
    ["pending", makeCampaign()],
    ["rejected", makeCampaign({ status: "rejected" })],
    ["approved", makeCampaign({ status: "approved" })],
    ["scheduled", makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })],
    ["published", makeCampaign({ status: "published", updated_at: "2026-07-03T14:30:00Z" })],
  ])("sets --toast-bottom while the %s bar is shown and clears it on unmount", (_state, campaign) => {
    const { container, unmount } = render(<ApprovalPanel campaign={campaign} />, { wrapper });
    expect(container.querySelector(".fixed.bottom-0")).not.toBeNull();
    // jsdom has no layout: the bar measures 0, plus the 16px gap.
    expect(toastBottom()).toBe("16px");
    unmount();
    expect(toastBottom()).toBe("");
  });
});

describe("ApprovalPanel, blocked plan (s37)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    plan.blocked = null;
  });

  it("disables Approve with the plan's reason", () => {
    plan.blocked = "Payment due.";
    try {
      render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
      const approve = screen.getByRole("button", { name: "Approve" });
      expect(approve).toHaveAttribute("aria-disabled", "true");
      expect(approve).toHaveAccessibleDescription("Payment due.");
      fireEvent.click(approve);
      expect(mockApprove).not.toHaveBeenCalled();
    } finally {
      plan.blocked = null;
    }
  });

  it("disables Publish now and Schedule with the plan's reason", async () => {
    plan.blocked = "Your plan is canceled.";
    try {
      render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
      await screen.findByRole("button", { name: PUBLISH });
      // The reason wrapper remounts the button, so look it up again.
      await waitFor(() => expect(screen.getByRole("button", { name: PUBLISH })).toHaveAccessibleDescription("Your plan is canceled."));
      expect(screen.getByRole("button", { name: PUBLISH })).toHaveAttribute("aria-disabled", "true");
      expect(screen.getByRole("button", { name: "Schedule" })).toHaveAccessibleDescription("Your plan is canceled.");
      fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
      expect(mockPublishNow).not.toHaveBeenCalled();
      expect(mockPublishHeadless).not.toHaveBeenCalled();
    } finally {
      plan.blocked = null;
    }
  });

  it("disables Publish to GitHub with the plan's reason", async () => {
    const { fetchAPI } = await import("@/lib/api");
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [
        { platform: "wordpress", connected: true },
        {
          platform: "github_pages",
          connected: true,
          account_identifier: "acme/blog",
          github_detection: { detected_framework: "astro" },
        },
      ],
    });
    plan.blocked = "Your trial has ended.";
    try {
      render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Publish to GitHub" })).toHaveAccessibleDescription(
          "Your trial has ended.",
        ),
      );
      const github = screen.getByRole("button", { name: "Publish to GitHub" });
      expect(github).toHaveAttribute("aria-disabled", "true");
      fireEvent.click(github);
      expect(screen.queryByRole("button", { name: /publish to github now|open pull request/i })).toBeNull();
    } finally {
      plan.blocked = null;
    }
  });

  it.each([["TRIAL_EXPIRED"], ["PAYMENT_DUE"], ["PLAN_CANCELED"]])(
    "shows the upgrade prompt and refetches the plan when publish is refused with %s",
    async (code) => {
      const { APIError } = await import("@/lib/api");
      mockPublishHeadless.mockRejectedValueOnce(new APIError("Choose a plan to publish.", code));
      const { Spied, invalidate } = spiedWrapper();
      render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper: Spied });
      await waitFor(() => expect(screen.getByRole("button", { name: PUBLISH })).not.toHaveAttribute("aria-disabled"));
      fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
      await waitFor(() => expect(mockShowUpgradePrompt).toHaveBeenCalledWith("Choose a plan to publish."));
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["subscription"] });
      expect(mockAddToast).not.toHaveBeenCalledWith("Choose a plan to publish.", "error");
    },
  );
});

describe("ApprovalPanel: a destination whose result nobody knows", () => {
  const job = (details: Record<string, string>, attempts = 1) => ({
    id: "j", attempt_count: attempts, status: "failed", error_details: JSON.stringify(details),
  });
  const WP = { platform: "wordpress", connected: true, account_identifier: "https://acme.example" };

  beforeEach(() => {
    vi.clearAllMocks();
    mockGetPostFormats.mockResolvedValue({ posts: [] });
    mockListConnections.mockResolvedValue({ items: [WP] });
  });

  function show(overrides: Partial<Campaign>, posts: unknown[] = [], props: Partial<React.ComponentProps<typeof ApprovalPanel>> = {}) {
    mockGetPostFormats.mockResolvedValue({ posts });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const ui = (o: Partial<Campaign>) => (
      <QueryClientProvider client={qc}>
        <ApprovalPanel campaign={makeCampaign({ ...overrides, ...o })} {...props} />
      </QueryClientProvider>
    );
    const view = render(ui({}));
    return { invalidate, again: (o: Partial<Campaign>) => view.rerender(ui(o)) };
  }
  const line = (platform: string) => document.querySelector<HTMLElement>(`[data-result-line="${platform}"]`)!;
  const liveIn = (el: HTMLElement) => within(el).queryByRole("button", { name: /^It is live/ });
  const againIn = (el: HTMLElement) => within(el).queryByRole("button", { name: /^Post again anyway/ });

  const failedWp: Partial<Campaign> = {
    status: "failed",
    publish_job: job({ wordpress: "outcome_unknown" }),
    unknown_result_platforms: ["wordpress"],
  };

  it("asks on the WordPress line, with a link to the site and never Failed", async () => {
    show(failedWp);
    const el = line("wordpress");
    expect(el).toHaveTextContent(/^WordPress: May already be live\./);
    expect(el).not.toHaveTextContent("Failed");
    expect(liveIn(el)!.compareDocumentPosition(againIn(el)!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(await within(el).findByRole("link", { name: /Open your WordPress site/ })).toHaveAttribute(
      "href", "https://acme.example",
    );
  });

  it("marks it as live: the line reads Published and keeps the focus, and every view refreshes", async () => {
    mockConfirmLive.mockResolvedValue({ platform: "wordpress", result: "success", campaign_status: "published" });
    const { invalidate } = show({ ...failedWp, article_id: "art-1", article_slug: "a" });
    const button = liveIn(line("wordpress"))!;
    button.focus();
    fireEvent.click(button);
    await waitFor(() => expect(line("wordpress")).toHaveTextContent(/^WordPress: Published\.$/));
    expect(mockConfirmLive).toHaveBeenCalledWith("campaign-123", "wordpress");
    expect(line("wordpress")).toHaveFocus();
    expect(mockAddToast).toHaveBeenCalledWith(
      "The WordPress post is marked as live. This Campaign is published.", "success",
      { about: ["campaign-123:wordpress"] },
    );
    expect(mockRefresh).toHaveBeenCalled();
    const keys = invalidate.mock.calls.map(([f]) => JSON.stringify(f?.queryKey));
    for (const key of [["campaigns"], ["articles"], ["article", "art-1"], ["campaign", "campaign-123"], postFormatsKey("campaign-123")]) {
      expect(keys).toContain(JSON.stringify(key));
    }
  });

  it("posts again only with the confirmation", async () => {
    mockRetryPublish.mockResolvedValue({ job_id: "job-retry" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
    show(failedWp);
    fireEvent.click(againIn(line("wordpress"))!);
    await waitFor(() =>
      expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", "wordpress", { postAgainAnyway: true }),
    );
  });

  it.each([
    [409, "PUBLISH_IN_PROGRESS", "This campaign is still being published. Refresh in a few minutes to see the result.", true],
    [409, "RESULT_NOT_UNKNOWN", "There is nothing to confirm for WordPress. Refresh the page to see its result.", true],
    [404, "NOT_FOUND", "Campaign not found.", false],
  ])("shows the server's sentence on %i %s", async (status, code, message, refreshes) => {
    const { APIError } = await import("@/lib/api");
    mockConfirmLive.mockRejectedValue(new APIError(message, code, status));
    show(failedWp);
    fireEvent.click(liveIn(line("wordpress"))!);
    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith(message, "error", { about: ["campaign-123:wordpress"] }));
    expect(mockRefresh).toHaveBeenCalledTimes(refreshes ? 1 : 0);
    expect(line("wordpress")).not.toHaveTextContent("Published");
  });

  it("asks also when the unknown result is on an older publish", () => {
    show({
      status: "published",
      publish_job: { ...job({ x: "success" }), status: "complete" },
      unknown_result_platforms: ["webflow"],
    });
    expect(line("webflow")).toHaveTextContent(/^Webflow: May already be live\./);
    expect(liveIn(line("webflow"))).toBeInTheDocument();
  });

  it("keeps It is live after the third retry", () => {
    show({ ...failedWp, publish_job: job({ wordpress: "outcome_unknown" }, 3) });
    const el = line("wordpress");
    expect(liveIn(el)).toBeInTheDocument();
    expect(againIn(el)).toBeNull();
    expect(el).toHaveTextContent("No retries are left, so it cannot be posted again from here.");
  });

  it("asks nothing while the server sends no list", () => {
    show({ ...failedWp, unknown_result_platforms: undefined });
    expect(liveIn(document.body)).toBeNull();
    expect(line("wordpress")).toHaveTextContent(/^WordPress: Failed/);
  });

  it("asks once per destination when several are unknown, and sends a social one to its card", () => {
    const onGoToPost = vi.fn();
    show(
      {
        status: "failed",
        publish_job: job({ wordpress: "outcome_unknown", webflow: "outcome_unknown", linkedin: "outcome_unknown" }),
        unknown_result_platforms: ["linkedin", "webflow", "wordpress"],
      },
      [{ platform: "linkedin", post_format: "feed", available_formats: ["feed"], status: "failed" }],
      { onGoToPost, editablePostSections: [] },
    );
    expect(liveIn(line("wordpress"))).toBeInTheDocument();
    expect(liveIn(line("webflow"))).toBeInTheDocument();
    expect(line("linkedin")).toHaveTextContent(/^LinkedIn Post: May already be live\./);
    expect(liveIn(line("linkedin"))).toBeNull();
    fireEvent.click(within(line("linkedin")).getByRole("button", { name: "Check it, the LinkedIn post" }));
    expect(onGoToPost).toHaveBeenCalledWith("linkedin");
  });

  it("still lists a removed platform, and sends it to its card", () => {
    show(
      {
        status: "failed",
        publish_job: job({ linkedin: "outcome_unknown" }),
        excluded_platforms: ["linkedin"],
        unknown_result_platforms: ["linkedin"],
      },
      [{ platform: "linkedin", post_format: "feed", available_formats: ["feed"], status: "failed", included: false }],
      { onGoToPost: vi.fn(), editablePostSections: [] },
    );
    expect(within(line("linkedin")).getByRole("button", { name: "Check it, the LinkedIn post" })).toBeInTheDocument();
  });

  it("answers here for an account that is disconnected, and says what posting again needs", async () => {
    show({
      status: "failed",
      publish_job: job({ linkedin: "outcome_unknown" }),
      unknown_result_platforms: ["linkedin"],
    });
    expect(liveIn(line("linkedin"))).toBeInTheDocument();
    expect(await within(line("linkedin")).findByText("To post it again, connect the account first.")).toBeInTheDocument();
    expect(againIn(line("linkedin"))).toBeNull();
  });

  describe("the client has the other WordPress by now", () => {
    const WPCOM = { ...WP, account_identifier: "https://acme.wordpress.com", connected_via: "wordpress-com" };
    const unknown = (platform: string): Partial<Campaign> => ({
      status: "partially_published",
      publish_job: job({ [platform]: "outcome_unknown", x: "success" }),
      unknown_result_platforms: [platform],
    });

    it.each([
      ["wordpress-com", WP, "wordpress", "WordPress.com", "WordPress", "acme.example"],
      ["wordpress", WPCOM, "wordpress-com", "WordPress", "WordPress.com", "acme.wordpress.com"],
    ])("offers Post again anyway for %s, and names the site it goes to before it does", async (sent, connection, target, was, to, site) => {
      mockListConnections.mockResolvedValue({ items: [connection] });
      mockRetryPublish.mockResolvedValue({ job_id: "job-retry" });
      mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });
      show(unknown(sent));
      const el = line(sent);
      expect(await within(el).findByText(`Posting again goes to your ${to} site, ${site}.`)).toBeInTheDocument();
      expect(el).not.toHaveTextContent("connect the account first");
      // That site is not where the post may be live.
      expect(within(el).queryByRole("link")).toBeNull();
      fireEvent.click(againIn(el)!);
      const dialog = await screen.findByRole("dialog", { name: `Post to your ${to} site?` });
      expect(dialog).toHaveTextContent(
        `${was} is not connected any more, so the article goes to ${site}. If it is also live on ${was}, it stays there too.`,
      );
      expect(mockRetryPublish).not.toHaveBeenCalled();
      fireEvent.click(within(dialog).getByRole("button", { name: `Post to ${to}` }));
      await waitFor(() =>
        expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", target, { postAgainAnyway: true }),
      );
      expect(await within(line(sent)).findByRole("button", { name: `Posting to ${to}` })).toBeInTheDocument();
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("offers no new publish there before the question is answered", async () => {
      vi.mocked(fetchAPI).mockResolvedValueOnce({ items: [WP, { platform: "webflow", connected: true }] });
      show(unknown("wordpress-com"));
      fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
      expect(await screen.findByRole("button", { name: "Webflow" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^WordPress/ })).toBeNull();
    });
  });

  it("holds an approved post that may be live: not ready, with the reason", async () => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({ items: [{ platform: "wordpress", connected: true }] });
    show({ status: "approved", publish_job: job({ wordpress: "outcome_unknown" }), unknown_result_platforms: ["wordpress"] });
    expect(await screen.findByRole("button", { name: "WordPress, not ready" })).toBeInTheDocument();
    expect(liveIn(screen.getByRole("list", { name: "Posts to check" }))).toBeInTheDocument();
  });

  it("asks again when a platform it confirmed gets a new unknown result", async () => {
    mockConfirmLive.mockResolvedValue({ platform: "wordpress", result: "success", campaign_status: "published" });
    const { again } = show(failedWp);
    fireEvent.click(liveIn(line("wordpress"))!);
    await waitFor(() => expect(liveIn(line("wordpress"))).toBeNull());
    again({ unknown_result_platforms: [] });
    expect(line("wordpress")).toHaveTextContent("Published.");
    again({ unknown_result_platforms: ["wordpress"] });
    expect(liveIn(line("wordpress"))).toBeInTheDocument();
  });

  it("reads Published for a post only the Campaign knows is out, and never offers it again", async () => {
    vi.mocked(fetchAPI).mockResolvedValueOnce({
      items: [{ platform: "x", connected: true }, { platform: "linkedin", connected: true }],
    });
    show(
      {
        status: "partially_published",
        publish_job: job({ linkedin: "LinkedIn returned 500: down" }),
        published_platforms: ["x"],
        unknown_result_platforms: [],
      },
      ["x", "linkedin"].map((platform) => ({
        platform, post_format: "feed", available_formats: ["feed"], status: platform === "x" ? "pending" : "failed",
      })),
    );
    expect(line("x")).toHaveTextContent(/^X Post: Published\./);
    expect(line("linkedin")).toHaveTextContent(/^LinkedIn Post: Failed/);
    fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
    expect(await screen.findByRole("button", { name: "X Post, already published" })).toHaveAttribute("aria-disabled", "true");
  });
});
