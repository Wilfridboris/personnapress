import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApprovalPanel } from "@/app/(app)/campaigns/[id]/approval-panel";
import { postFormatsKey } from "@/hooks/useCampaignPostFormats";
import type { Campaign, CampaignPostFormatState } from "@/lib/types";

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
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

    render(<ApprovalPanel campaign={makeCampaign()} onOptimisticStatus={onOptimisticStatus} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /approve/i }));

    expect(onOptimisticStatus).toHaveBeenCalledWith("approved");
    await waitFor(() => expect(mockApprove).toHaveBeenCalledWith("campaign-123"));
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

    render(<ApprovalPanel campaign={makeCampaign()} />, { wrapper });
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

describe("ApprovalPanel — rejected state", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows Regenerate button", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "rejected" })} />, { wrapper });
    expect(screen.getByRole("button", { name: /regenerate from same brain dump/i })).toBeInTheDocument();
  });

  it("calls campaignsApi.regenerate and navigates to new campaign", async () => {
    mockRegenerate.mockResolvedValueOnce({ campaign_id: "new-camp-999", job_id: "job-888" });

    render(<ApprovalPanel campaign={makeCampaign({ status: "rejected" })} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /regenerate from same brain dump/i }));

    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith("/campaigns/new-camp-999?job_id=job-888")
    );
  });
});

describe("ApprovalPanel — approved state", () => {
  it("shows Connect a platform CTA when clientHasPlatforms is false (loading skeleton initially)", () => {
    render(<ApprovalPanel campaign={makeCampaign({ status: "approved" })} />, { wrapper });
    // Initially shows skeleton while clientHasPlatforms is null
    expect(screen.getByText(/campaign approved/i)).toBeInTheDocument();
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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());
    return utils;
  }

  it("Publish now button calls campaignsApi.publishNow (and publishHeadless since headless selected by default)", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-111" });
    mockJobGet.mockResolvedValue({ status: "pending", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

    await waitFor(() => expect(mockPublishHeadless).toHaveBeenCalledWith("campaign-123"));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"]));
  });

  it("shows Publishing... state while job is in-flight", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-222" });
    mockJobGet.mockResolvedValue({ status: "in_progress", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

    await waitFor(() => expect(screen.getByRole("button", { name: /publishing/i })).toBeDisabled());
  });

  it("navigates to the dashboard when polling detects job complete", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-333" });
    mockJobGet.mockResolvedValue({ status: "complete", error_details: null });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

    // Polling fires every 2s; on a complete job the panel routes to the dashboard.
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/dashboard"), { timeout: 6000 });
  }, 10000);

  it("shows error toast when polling detects job failure", async () => {
    mockPublishNow.mockResolvedValueOnce({ job_id: "job-444" });
    mockJobGet.mockResolvedValue({ status: "failed", error_details: '{"wordpress":"auth failed"}' });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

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
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());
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
    expect(screen.getByRole("button", { name: /confirm schedule/i })).toBeDisabled();
  });

  it("selecting a preset chip enables the Confirm button", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Click a preset (any future date)
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));

    expect(screen.getByRole("button", { name: /confirm schedule/i })).not.toBeDisabled();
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
    expect(screen.getByRole("button", { name: /confirm schedule/i })).toBeDisabled();
  });

  it("calls campaignsApi.schedule with ISO UTC string on Confirm click via custom input", async () => {
    mockSchedule.mockResolvedValueOnce({ job_id: "job-555", scheduled_at: "2099-01-01T12:00:00Z" });

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Use Custom chip to type a date
    fireEvent.click(screen.getByRole("button", { name: /^custom$/i }));
    const input = screen.getByLabelText(/schedule date/i);
    fireEvent.change(input, { target: { value: "2099-01-01T12:00" } });

    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    await waitFor(() => expect(mockSchedule).toHaveBeenCalledWith("campaign-123", expect.stringContaining("2099")));
  });

  it("shows error toast when scheduling API call fails", async () => {
    const { APIError } = await import("@/lib/api");
    mockSchedule.mockRejectedValueOnce(new APIError("Scheduling failed.", "SCHEDULED_TIME_IN_PAST"));

    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));

    // Use a preset to get a valid future time
    fireEvent.click(screen.getByRole("button", { name: /tomorrow 9 am/i }));

    fireEvent.click(screen.getByRole("button", { name: /confirm schedule/i }));

    await waitFor(() => expect(mockAddToast).toHaveBeenCalledWith("Scheduling failed.", "error"));
  });

  it("Cancel in picker hides the picker", async () => {
    await renderApprovedWithPlatforms();
    fireEvent.click(screen.getByRole("button", { name: /^schedule$/i }));
    // Picker is open: preset chips and Confirm/Cancel are visible
    expect(screen.getByRole("button", { name: /confirm schedule/i })).toBeInTheDocument();

    // The Cancel button inside the picker
    const cancelBtns = screen.getAllByRole("button", { name: /^cancel$/i });
    fireEvent.click(cancelBtns[cancelBtns.length - 1]);

    expect(screen.queryByRole("button", { name: /confirm schedule/i })).not.toBeInTheDocument();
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
    expect(screen.getByText("Scheduled")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /cancel schedule/i })).toBeInTheDocument();
  });

  it("does not show Publish now button in scheduled state", () => {
    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: /publish now/i })).not.toBeInTheDocument();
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

    render(
      <ApprovalPanel
        campaign={makeCampaign({ status: "approved", scheduled_at: "2099-07-10T13:00:00Z" })}
      />,
      { wrapper },
    );

    fireEvent.click(screen.getByRole("button", { name: /cancel schedule/i }));

    await waitFor(() => expect(mockCancelSchedule).toHaveBeenCalledWith("campaign-123"));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());
    return utils;
  }

  it("renders WordPress and Headless Blog chips after connections load", async () => {
    await renderApprovedWithPlatforms();
    expect(screen.getByRole("button", { name: /wordpress/i, hidden: false })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /headless blog/i, hidden: false })).toBeInTheDocument();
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
    expect(screen.getByRole("button", { name: /publish now/i })).toBeDisabled();
  });

  it("sub-label shows 'Publishes to all platforms' when all chips selected", async () => {
    await renderApprovedWithPlatforms();
    // Both wordpress + headless selected by default — all platforms selected
    expect(screen.getByText("Publishes to all platforms")).toBeInTheDocument();
  });

  it("publishNow with only connected platform selected skips publishHeadless", async () => {
    await renderApprovedWithPlatforms();
    // Deselect Headless Blog chip
    const headlessChip = screen.getByRole("button", { name: /headless blog/i });
    fireEvent.click(headlessChip);
    expect(headlessChip).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));
    await waitFor(() => expect(mockPublishNow).toHaveBeenCalledWith("campaign-123", ["wordpress"]));
    expect(mockPublishHeadless).not.toHaveBeenCalled();
  });

  it("publishNow with only headless chip selected calls publishHeadless but not publishNow", async () => {
    await renderApprovedWithPlatforms();
    // Deselect WordPress chip
    const wpChip = screen.getByRole("button", { name: /wordpress/i });
    fireEvent.click(wpChip);

    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));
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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());

    // Deselect linkedin so only wordpress+headless remain
    const liChip = screen.getByRole("button", { name: /linkedin/i });
    fireEvent.click(liChip);

    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));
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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));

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
    await waitFor(() => expect(screen.queryByRole("button", { name: /publish now/i })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /publish now/i }));
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: postFormatsKey("campaign-123") }));
  });
});
