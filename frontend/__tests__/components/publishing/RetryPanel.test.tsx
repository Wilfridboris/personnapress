import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { RetryPanel } from "@/components/publishing/RetryPanel";
import type { Campaign } from "@/lib/types";

const mockRefresh = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: mockRefresh }),
}));

const mockRetryPublish = vi.fn();
const mockJobGet = vi.fn();

vi.mock("@/lib/api", () => ({
  campaignsApi: {
    retryPublish: (...args: unknown[]) => mockRetryPublish(...args),
  },
  jobsApi: {
    get: (...args: unknown[]) => mockJobGet(...args),
  },
  APIError: class APIError extends Error {
    code: string;
    constructor(message: string, code: string) {
      super(message);
      this.code = code;
    }
  },
}));

const mockAddToast = vi.fn();

vi.mock("@/lib/stores/useUIStore", () => ({
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) =>
    selector({ addToast: mockAddToast }),
}));

function makeCampaign(overrides: Partial<Campaign> = {}): Campaign {
  return {
    id: "campaign-123",
    client_id: "client-456",
    brain_dump: "test",
    blog_html: "<p>blog</p>",
    x_post: "x post",
    linkedin_post: "linkedin post",
    image_url: null,
    image_alt: null,
    status: "failed",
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

describe("RetryPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders platform list with error messages from error_details", () => {
    const errorDetails = {
      wordpress: "WordPress returned 401 — check your Application Password",
      x: "success",
    };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByText("WordPress")).toBeInTheDocument();
    expect(screen.getByText("WordPress returned 401 — check your Application Password")).toBeInTheDocument();
    expect(screen.getByText("X")).toBeInTheDocument();
    expect(screen.getByText("Published")).toBeInTheDocument();
  });

  it("leaves out a platform removed from the Campaign", () => {
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={{ x: "success", instagram: "error" }}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
        excludedPlatforms={["instagram"]}
      />
    );
    expect(screen.queryByText("Instagram")).toBeNull();
    expect(screen.queryByRole("button", { name: /retry/i })).toBeNull();
    expect(screen.getByText("X")).toBeInTheDocument();
  });

  it("shows Retry button for failed platform but not for successful one", () => {
    const errorDetails = { wordpress: "error", x: "success" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByRole("button", { name: /retry publishing to wordpress/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /retry publishing to x/i })).not.toBeInTheDocument();
  });

  it("shows Attempt 2 of 3 for attemptCount=2", () => {
    const errorDetails = { wordpress: "some error" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={2}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByText("Attempt 2 of 3")).toBeInTheDocument();
  });

  it("shows max retries text and no Retry button when attemptCount=3", () => {
    const errorDetails = { wordpress: "some error" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={3}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.queryByRole("button", { name: /retry/i })).not.toBeInTheDocument();
    expect(screen.getByText(/maximum retries reached/i)).toBeInTheDocument();
  });

  it("calls retryPublish when Retry button is clicked", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-1" });
    mockJobGet.mockResolvedValue({ status: "complete" });

    const onRetrySuccess = vi.fn();
    const errorDetails = { wordpress: "some error" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={onRetrySuccess}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /retry publishing to wordpress/i }));

    await waitFor(() => expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", "wordpress"));
  });

  it("disables retry button during in-flight and shows spinner; other buttons stay enabled", async () => {
    let resolveRetry: (val: { job_id: string }) => void;
    mockRetryPublish.mockImplementationOnce(
      () => new Promise<{ job_id: string }>((resolve) => { resolveRetry = resolve; })
    );

    const errorDetails = { wordpress: "wp error", linkedin: "li error" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    const wpBtn = screen.getByRole("button", { name: /retry publishing to wordpress/i });
    const liBtn = screen.getByRole("button", { name: /retry publishing to linkedin/i });

    fireEvent.click(wpBtn);

    await waitFor(() => expect(wpBtn).toBeDisabled());
    expect(liBtn).not.toBeDisabled();

    // Resolve so the test can clean up
    mockJobGet.mockResolvedValue({ status: "complete" });
    resolveRetry!({ job_id: "job-1" });
  });

  it("calls onRetryActive once the retry has started (Story 29.11)", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-1" });
    mockJobGet.mockResolvedValue({ status: "complete" });
    const onRetryActive = vi.fn();
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={{ wordpress: "some error" }}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
        onRetryActive={onRetryActive}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /retry publishing to wordpress/i }));
    await waitFor(() => expect(onRetryActive).toHaveBeenCalledTimes(1));
  });

  it("calls onRetrySuccess when retry job completes successfully", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-1" });
    mockJobGet.mockResolvedValue({ status: "complete" });

    const onRetrySuccess = vi.fn();
    const errorDetails = { linkedin: "li error" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={onRetrySuccess}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /retry publishing to linkedin/i }));

    await waitFor(() => expect(onRetrySuccess).toHaveBeenCalled(), { timeout: 6000 });
  });

  it("shows 'Partly published' header when some platforms succeeded and others failed", () => {
    const errorDetails = { x: "success", linkedin: "LinkedIn returned 500" };
    render(
      <RetryPanel
        campaign={makeCampaign({ status: "partially_published" })}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    const heading = screen.getByRole("heading", { level: 2, name: "Partly published" });
    expect(heading).not.toHaveClass("uppercase");
    expect(screen.queryByText("Publishing failed")).not.toBeInTheDocument();
  });

  it("shows 'Publishing failed' header when every real platform failed", () => {
    const errorDetails = { x: "X returned 500", linkedin: "LinkedIn returned 500" };
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={errorDetails}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByText("Publishing failed")).toBeInTheDocument();
    expect(screen.queryByText("Partly published")).not.toBeInTheDocument();
  });

  it("returns null when jobErrorDetails is null", () => {
    const { container } = render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={null}
        attemptCount={0}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(container.firstChild).toBeNull();
  });

  it("offers Post again anyway after an unknown outcome and sends the confirmation", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-1" });
    mockJobGet.mockResolvedValue({ status: "complete" });
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={{ x: "outcome_unknown" }}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByText(/may already be live/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry publishing to X/ })).not.toBeInTheDocument();
    const button = screen.getByTestId("post-again-anyway-x");
    expect(button).toHaveTextContent("Post again anyway");
    expect(button.className).toContain("min-h-[44px]");
    fireEvent.click(button);
    await waitFor(() =>
      expect(mockRetryPublish).toHaveBeenCalledWith("campaign-123", "x", { postAgainAnyway: true })
    );
  });

  it("explains a publish that is already running and keeps the plain Retry", () => {
    render(
      <RetryPanel
        campaign={makeCampaign()}
        jobId="job-1"
        jobErrorDetails={{ linkedin: "already_publishing" }}
        attemptCount={1}
        onRetrySuccess={vi.fn()}
      />
    );

    expect(screen.getByText(/already being published to LinkedIn/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Retry publishing to LinkedIn/ })).toBeInTheDocument();
    expect(screen.queryByTestId("post-again-anyway-linkedin")).not.toBeInTheDocument();
  });
});