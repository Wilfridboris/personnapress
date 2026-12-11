import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalPanel } from "@/app/(app)/campaigns/[id]/approval-panel";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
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
    constructor(message: string, code: string) {
      super(message);
      this.code = code;
    }
  },
}));

const mockAddToast = vi.fn();
const mockShowUpgradePrompt = vi.fn();

vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast; showUpgradePrompt: typeof mockShowUpgradePrompt }) => unknown) =>
    selector({ addToast: mockAddToast, showUpgradePrompt: mockShowUpgradePrompt }),
}));

// The primary publish button names its target: "Publish to 2 platforms",
// "Publish to the Blog", or "Publish" with nothing selected.
const PUBLISH = /^publish( to (?!github).+)?$/i;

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

/** The text of one Publish results row, found by its platform name; null when absent. */
function rowText(results: HTMLElement, platform: string): string | null {
  const row = within(results)
    .queryAllByRole("listitem")
    .find((li) => li.querySelector("span.font-medium")?.textContent === platform);
  return row ? (row.textContent ?? "").replace(/\s+/g, " ").trim() : null;
}

describe("ApprovalPanel — pending_approval state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders Approve and Reject buttons", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    expect(screen.getByRole("button", { name: /approve/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /reject/i })).toBeInTheDocument();
  });

  it("calls campaignsApi.approve on Approve click and triggers optimistic status", async () => {
    const onOptimisticStatus = vi.fn();
    mockApprove.mockResolvedValueOnce({ id: "campaign-123", status: "approved", client_id: "client-456" });

    const { Spied, invalidate } = spiedWrapper();
    render(<ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />, { wrapper: Spied });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    expect(onOptimisticStatus).toHaveBeenCalledWith("approved");
    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
    // The Dashboard and the Content list read ["campaigns"].
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] }));
  });

  it("reverts optimistic status and shows error toast on approve failure", async () => {
    const onOptimisticStatus = vi.fn();
    const { APIError } = await import("@/lib/api");
    mockApprove.mockRejectedValueOnce(new APIError("Approve failed", "INVALID_STATUS_TRANSITION"));

    render(<ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Approve failed", "error"));
    expect(onOptimisticStatus).toHaveBeenCalledWith("pending_approval");
  });

  it("opens reject dialog when Reject is clicked", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject campaign" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByText("Reject this campaign?")).toBeInTheDocument();
  });

  it("calls campaignsApi.reject with reason when confirmed", async () => {
    mockReject.mockResolvedValueOnce({ id: "campaign-123", status: "rejected", rejection_reason: "Too vague" });

    const { Spied, invalidate } = spiedWrapper();
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper: Spied });
    fireEvent.click(screen.getByRole("button", { name: "Reject campaign" }));

    const textarea = screen.getByPlaceholderText(/reason \(optional\)/i);
    fireEvent.change(textarea, { target: { value: "Too vague" } });
    // Click the confirm button in the dialog (text "Reject campaign", not aria-label)
    const allRejectBtns = screen.getAllByText("Reject campaign");
    // The one inside the dialog has no aria-label
    const confirmBtn = allRejectBtns.find((el) => !el.getAttribute("aria-label"))!;
    fireEvent.click(confirmBtn.closest("button")!);

    await waitFor(() => expect(mockReject).toHaveBeenCalledWith("campaign-123", "Too vague"));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
  });

  it("calls campaignsApi.reject with undefined when no reason provided", async () => {
    mockReject.mockResolvedValueOnce({ id: "campaign-123", status: "rejected", rejection_reason: null });

    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject campaign" }));
    const allRejectBtns2 = screen.getAllByText("Reject campaign");
    const confirmBtn2 = allRejectBtns2.find((el) => !el.getAttribute("aria-label"))!;
    fireEvent.click(confirmBtn2.closest("button")!);

    await waitFor(() => expect(mockReject).toHaveBeenCalledWith("campaign-123", undefined));
  });

  it("closes reject dialog on Cancel", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: "Reject campaign" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /cancel/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("renders the pending footer as a full-width mobile bar with equal 44px buttons (Story 22.3)", () => {
    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
    const approve = screen.getByRole("button", { name: "Approve campaign" });
    const reject = screen.getByRole("button", { name: "Reject campaign" });
    const footer = approve.parentElement!;
    expect(reject.parentElement).toBe(footer);
    for (const cls of [
      "fixed",
      "bottom-0",
      "max-md:p-4",
      "max-md:gap-3",
      "max-md:z-40",
      "max-md:border-[#111111]",
      "max-md:bg-[#FFFFFF]",
    ]) {
      expect(footer).toHaveClass(cls);
    }
    // Desktop classes are kept unchanged.
    expect(footer).toHaveClass("px-6", "py-4", "z-10", "border-t", "border-border", "justify-end");
    for (const btn of [approve, reject]) {
      expect(btn).toHaveClass("max-md:flex-1", "max-md:min-h-[44px]", "max-md:justify-center");
    }
  });
});

describe("ApprovalPanel — pre-publish format validation (Story 27.8)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function makeSeededWrapper(posts: Partial<CampaignPostFormatState>[]) {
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
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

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
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
  });
});

describe("ApprovalPanel, unsaved post edits (s21)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function editorsRef(saved: boolean) {
    const values = { x_post: "x", linkedin_post: "li", instagram_caption: "", facebook_post: "", threads_post: "" };
    return {
      current: {
        isDirty: true,
        getCurrentValues: () => values,
        saveFormatEdits: vi.fn().mockResolvedValue(saved),
      },
    };
  }

  it("saves pending Thread, Poll and caption edits before approving", async () => {
    mockPatch.mockResolvedValueOnce({});
    mockApprove.mockResolvedValueOnce({ id: "campaign-123", status: "approved", client_id: "client-456" });
    const ref = editorsRef(true);
    render(<ApprovalPanel campaign={makeCampaign()} socialEditorsRef={ref} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
    const saveOrder = ref.current.saveFormatEdits.mock.invocationCallOrder[0];
    expect(saveOrder).toBeLessThan(mockApprove.mock.invocationCallOrder[0]);
  });

  it("stops the approval when a pending edit is refused", async () => {
    const onOptimisticStatus = vi.fn();
    const ref = editorsRef(false);
    render(<ApprovalPanel campaign={makeCampaign()} socialEditorsRef={ref} onOptimisticStatus={onOptimisticStatus} />, {
      wrapper,
    });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith(
        "Some post edits were not saved. Fix the marked fields, then approve.",
        "error",
      ),
    );
    expect(mockApprove).not.toHaveBeenCalled();
    expect(mockPatch).not.toHaveBeenCalled();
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

  it("shows the approved label while connections load", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    expect(screen.getByText(/campaign approved/i)).toBeInTheDocument();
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
    const publish = screen.getByRole("button", { name: "Publish to the Blog" });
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
    expect(screen.queryByRole("button", { name: PUBLISH })).not.toBeInTheDocument();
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
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"]));
  });

  it("shows Publishing... state while job is in-flight", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-222" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    await waitFor(() => expect(screen.getByRole("button", { name: /publishing/i })).toBeDisabled());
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
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-skip" });
    mockJobGet.mockResolvedValue({
      status: "complete",
      error_details: '{"wordpress":"success","linkedin":"skipped"}',
    });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));

    const results = await screen.findByRole("list", { name: "Publish results" }, { timeout: 6000 });
    await waitFor(() => expect(results).toHaveTextContent(/Skipped: Nothing to post for this format/), { timeout: 6000 });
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
    expect(screen.getByText(/schedules in/i)).toBeInTheDocument();
  });

  it("Confirm schedule button is disabled when no datetime selected", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    expect(screen.getByRole("button", { name: /^schedule 2 platforms$/i })).toBeDisabled();
  });

  it("selecting a preset chip enables the Confirm button", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Click a preset (any future date)
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));

    expect(screen.getByRole("button", { name: /^schedule 2 platforms$/i })).not.toBeDisabled();
  });

  it("shows past-time error and disables Confirm when custom past datetime is selected", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Reveal the custom input
    fireEvent.click(screen.getByRole("button", { name: /^custom$/i }));
    const input = screen.getByLabelText(/schedule date/i);
    // Set a past date
    fireEvent.change(input, { target: { value: "2020-01-01T00:00" } });

    expect(screen.getByRole("alert")).toHaveTextContent(/scheduled time must be in the future/i);
    expect(screen.getByRole("button", { name: /^schedule 2 platforms$/i })).toBeDisabled();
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
      expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.stringContaining("2099"), ["wordpress"]),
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
    expect(screen.getByText("Scheduled for")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /cancel schedule/i })).toBeInTheDocument();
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
    expect(screen.getByText("Instagram Reel, LinkedIn Video")).toBeInTheDocument();
  });

  it("says All connected platforms for an empty stored list", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z", scheduled_platforms: [] })}
      />,
      { wrapper },
    );
    expect(screen.getByText("All connected platforms")).toBeInTheDocument();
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

  it("failed campaign — returns null (no Approve/Reject buttons shown)", () => {
    render(
      <ApprovalPanel campaign={makeCampaign({ status: "failed" })} />,
      { wrapper },
    );

    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reject/i })).not.toBeInTheDocument();
  });

  it("calls campaignsApi.cancelSchedule and refreshes on Cancel schedule click", async () => {
    mockCancelSchedule.mockResolvedValueOnce({ campaign_id: "campaign-123", status: "approved" });

    const { Spied, invalidate } = spiedWrapper();
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper: Spied },
    );

    fireEvent.click(screen.getByRole("button", { name: /cancel schedule/i }));

    await waitFor(() => expect(mockCancelSchedule).toHaveBeenCalledWith("campaign-123"));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["campaigns"] });
  });

  it("shows Reschedule button in scheduled state", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );
    expect(screen.getByRole("button", { name: /reschedule/i })).toBeInTheDocument();
  });

  it("clicking Reschedule shows picker with preset chips", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );
    fireEvent.click(screen.getByRole("button", { name: /^reschedule$/i }));
    expect(screen.getByRole("button", { name: /confirm reschedule/i })).toBeInTheDocument();
    expect(screen.getByText(/schedules in/i)).toBeInTheDocument();
  });

  it("calls campaignsApi.reschedule and refreshes on Confirm reschedule via preset", async () => {
    mockReschedule.mockResolvedValueOnce({ job_id: "job-999", scheduled_at: "2099-07-11T09:00:00Z" });

    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );

    fireEvent.click(screen.getByRole("button", { name: /^reschedule$/i }));
    // Preset fills a future time, enabling Confirm
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    fireEvent.click(screen.getByRole("button", { name: /confirm reschedule/i }));

    await waitFor(() => expect(mockReschedule).toHaveBeenCalledWith("campaign-123", expect.any(String)));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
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
    expect(screen.getByRole("button", { name: PUBLISH })).toBeDisabled();
  });

  it("shows the selection count and names the target on the button", async () => {
    await renderApprovedWithPlatforms();
    // Both wordpress + headless selected by default.
    expect(screen.getByText("2 of 2 selected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish to 2 platforms" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /wordpress/i }));
    expect(screen.getByText("1 of 2 selected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Publish to the Blog" })).toBeInTheDocument();
  });

  it("publishNow with only connected platform selected skips publishHeadless", async () => {
    await renderApprovedWithPlatforms();
    // Deselect Blog chip
    const headlessChip = screen.getByRole("button", { name: "Blog" });
    fireEvent.click(headlessChip);
    expect(headlessChip).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"]));
    expect(mockPublishHeadless).not.toHaveBeenCalled();
  });

  it("publishNow with only headless chip selected calls publishHeadless but not publishNow", async () => {
    await renderApprovedWithPlatforms();
    // Deselect WordPress chip
    const wpChip = screen.getByRole("button", { name: /wordpress/i });
    fireEvent.click(wpChip);

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalledWith("campaign-123"));
    expect(mockPublishNow).not.toHaveBeenCalled();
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

    const utils = render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    await waitFor(() => expect(screen.queryByRole("button", { name: PUBLISH })).toBeInTheDocument());

    // Deselect linkedin so only wordpress+headless remain
    const liChip = screen.getByRole("button", { name: /linkedin/i });
    fireEvent.click(liChip);

    fireEvent.click(screen.getByRole("button", { name: PUBLISH }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"]));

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

    fireEvent.click(screen.getByRole("button", { name: "Publish to Instagram" }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["instagram"]));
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
    const chip = screen.getByRole("button", { name: /instagram reel, not ready: choose a video for this reel\./i });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAttribute("aria-pressed", "false");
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
    expect(screen.queryByRole("list", { name: "Not ready to publish" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Publish to LinkedIn" }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"]));
  });

  it("says to add a platform when every platform was removed, and holds Publish and Schedule", async () => {
    await renderSocialOnly(
      [{ platform: "instagram", connected: true }],
      [{ platform: "instagram", post_format: "feed", available_formats: ["feed"], included: false }],
    );
    const reason = await screen.findByText("Add at least one platform to publish this Campaign.");
    const publish = screen.getByRole("button", { name: PUBLISH });
    const schedule = screen.getByRole("button", { name: /^schedule$/i });
    for (const button of [publish, schedule]) {
      expect(button).toHaveAttribute("aria-disabled", "true");
      expect(button).toHaveAttribute("aria-describedby", reason.id);
    }
    fireEvent.click(publish);
    fireEvent.click(schedule);
    expect(mockPublishNow).not.toHaveBeenCalled();
    expect(screen.queryByText(/timezone/i)).toBeNull();
  });

  it("never sends a platform the backend would skip", async () => {
    await renderSocialOnly(
      [
        { platform: "instagram", connected: true },
        { platform: "linkedin", connected: true },
        { platform: "x", connected: true },
      ],
      [],
      { x_post: "", linkedin_post: "LinkedIn text" },
    );
    const ig = screen.getByRole("button", { name: /instagram post, not ready: needs a featured image/i });
    expect(ig).toHaveAttribute("aria-disabled", "true");
    // Clicking a not-ready chip never selects it.
    fireEvent.click(ig);
    expect(ig).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: /x post, not ready: needs post text/i })).toBeInTheDocument();

    const needs = screen.getByRole("list", { name: "Not ready to publish" });
    expect(needs).toHaveTextContent("Instagram needs a featured image.");
    expect(needs).toHaveTextContent("X needs post text.");
    // No post section is on the page (none was reported editable): no dead links.
    expect(screen.queryByRole("link", { name: /go to .* post/i })).not.toBeInTheDocument();
    // Not-ready chips are not counted.
    expect(screen.getByText("1 of 1 ready selected")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Publish to LinkedIn" }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"]));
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
      ],
      { x_post: "" },
    );
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule 2 platforms" }));

    await waitFor(() =>
      expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.any(String), ["instagram", "linkedin"]),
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

    const chip = await screen.findByRole("button", { name: "X, checking readiness" });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("button", { name: PUBLISH })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^schedule$/i })).toBeDisabled();
    // Not judged by the Feed rules while loading.
    expect(screen.queryByRole("list", { name: "Not ready to publish" })).not.toBeInTheDocument();
    expect(screen.queryByText("Select at least one destination to publish.")).not.toBeInTheDocument();

    resolveLegs({ posts: [] });
    expect(await screen.findByRole("button", { name: /x post, not ready: needs post text/i })).toBeInTheDocument();
  });

  it("shows an error with Retry, not the Post format rules, when the legs fail to load", async () => {
    mockGetPostFormats.mockRejectedValueOnce(new Error("down")).mockResolvedValueOnce({ posts: [] });
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "Ready to go" }));

    expect(await screen.findByText(/Couldn't check which posts are ready/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "X, readiness not loaded" })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: PUBLISH })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("button", { name: "X Post" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Publish to X" })).toBeEnabled();
  });

  it("treats Post format text over the platform limit as not ready", async () => {
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "a".repeat(281) }), []);
    expect(
      await screen.findByRole("button", { name: /x post, not ready: post text is over the limit/i }),
    ).toBeInTheDocument();
  });

  it("says no destination is ready when every one is not ready", async () => {
    await connections([{ platform: "x", connected: true }]);
    renderWith(socialApproved({ x_post: "" }), []);
    expect(await screen.findByText("No destination is ready yet. Fix the items below.")).toBeInTheDocument();
    expect(screen.queryByText("Select at least one destination to publish.")).not.toBeInTheDocument();
  });

  it("uses the account label in the chip and the needs list, and links to an editable section", async () => {
    const onGoToPost = vi.fn();
    await connections([{ platform: "instagram", connected: true, account_identifier: "brand" }]);
    renderWith(socialApproved({ image_url: null }), [], {
      editablePostSections: ["instagram"],
      onGoToPost,
    });
    expect(
      await screen.findByRole("button", { name: "@brand Post, not ready: Needs a featured image" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Not ready to publish" })).toHaveTextContent(
      "@brand needs a featured image.",
    );
    const link = screen.getByRole("link", { name: "Go to Instagram post" });
    expect(link).toHaveAttribute("href", "#post-instagram");
    fireEvent.click(link);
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
    expect(await screen.findByRole("button", { name: "WordPress" })).toBeInTheDocument();
  });

  it("warns on the scheduled footer about a stored platform that is no longer ready", () => {
    renderWith(
      makeCampaign({
        status: "approved",
        x_post: "",
        scheduled_at: "2099-07-10T13:00:00Z",
        scheduled_platforms: ["x", "linkedin"],
      }),
      [],
    );
    const needs = screen.getByRole("list", { name: "Not ready to publish" });
    expect(needs).toHaveTextContent("X needs post text. It will be skipped unless fixed.");
    expect(needs).not.toHaveTextContent("LinkedIn");
  });

  it("schedules social first, then the Blog, and reports a Blog failure", async () => {
    const { APIError } = await import("@/lib/api");
    mockSchedule.mockResolvedValueOnce({ job_id: "job-s", scheduled_at: "2099-01-01T12:00:00Z" });
    mockPublishHeadless.mockRejectedValueOnce(new APIError("Blog down", "BLOG_DOWN"));
    await connections([{ platform: "x", connected: true }]);
    renderWith(makeCampaign({ status: "approved" }), []);

    fireEvent.click(await screen.findByRole("button", { name: /^schedule$/i }));
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));
    fireEvent.click(screen.getByRole("button", { name: "Schedule 2 platforms" }));

    await waitFor(() =>
      expect(mockAddToast).toHaveBeenCalledWith(
        "Posts scheduled. The Blog article could not be scheduled.",
        "error",
      ),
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
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(postFormatsKey("campaign-123"), { posts: [] });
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
    await renderPublished("published", { x: "success" }, ["x", "linkedin", "instagram"], {
      x_post: "x text",
      linkedin_post: "li text",
      image_url: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));

    const x = await screen.findByRole("button", { name: "X Post, already published" });
    expect(x).toHaveAttribute("aria-disabled", "true");
    expect(x).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getByRole("button", { name: /instagram post, not ready: needs a featured image/i }),
    ).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("button", { name: "LinkedIn Post" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Publish to LinkedIn" }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["linkedin"]));
  });

  it("names the failures on a partly published footer and leaves them to the Retry panel", async () => {
    await renderPublished("partially_published", { x: "success", linkedin: "auth failed" }, [
      "x",
      "linkedin",
      "threads",
    ]);
    expect(
      screen.getByText("Published to X. Failed: LinkedIn. Use Retry above to resend it."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Publish to more platforms" }));
    expect(await screen.findByRole("button", { name: "Threads Post" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "X Post, already published" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^linkedin/i })).not.toBeInTheDocument();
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
    expect(await screen.findByText(/^Published to X/)).toBeInTheDocument();
    expect(screen.queryByText(/Failed: LinkedIn/)).toBeNull();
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
    ["success_text_only", "WordPress Published: Image could not be attached"],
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
    fireEvent.click(screen.getByRole("button", { name: "Publish to WordPress" }));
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
    fireEvent.click(await screen.findByRole("button", { name: "Publish to Instagram" }));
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
