import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { FormatDraftingIndicator } from "@/components/campaigns/FormatDraftingIndicator";
import { useJobStatus } from "@/hooks/useJobStatus";
import type { Job } from "@/lib/types";

// Mock only the hook; keep the real isJobTerminal so terminal detection matches production.
vi.mock("@/hooks/useJobStatus", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useJobStatus")>();
  return { ...actual, useJobStatus: vi.fn() };
});

function setJob(job: Partial<Job> | null, error: Error | null = null) {
  vi.mocked(useJobStatus).mockReturnValue({
    job: job as Job | null,
    isPolling: !!job && (job.status === "pending" || job.status === "in_progress"),
    error,
  });
}

// Story 27.7, I/O matrix row "Drafting in progress": the composer shows a
// format-appropriate typewriter while the format_generation job runs, and
// surfaces a plain inline error (no raw API codes) on failure.

describe("FormatDraftingIndicator", () => {
  beforeEach(() => {
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows a thread-specific drafting message while the job is in progress", () => {
    setJob({ status: "in_progress" });
    render(<FormatDraftingIndicator jobId="job-1" format="thread" />);
    expect(screen.getByRole("status")).toHaveTextContent("Drafting your thread...");
  });

  it("shows a poll-specific drafting message while the job is in progress", () => {
    setJob({ status: "in_progress" });
    render(<FormatDraftingIndicator jobId="job-1" format="poll" />);
    expect(screen.getByRole("status")).toHaveTextContent("Drafting your poll...");
  });

  it("calls onComplete once when the job reaches a terminal success state", () => {
    setJob({ status: "complete" });
    const onComplete = vi.fn();
    const onError = vi.fn();
    render(
      <FormatDraftingIndicator jobId="job-1" format="thread" onComplete={onComplete} onError={onError} />
    );
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(onError).not.toHaveBeenCalled();
  });

  it("surfaces a plain error and calls onError when the job fails", () => {
    setJob({ status: "failed" });
    const onComplete = vi.fn();
    const onError = vi.fn();
    render(
      <FormatDraftingIndicator jobId="job-1" format="poll" onComplete={onComplete} onError={onError} />
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Drafting did not finish. Please choose the format again to retry.");
    // No raw API codes leaked to the user.
    expect(alert.textContent).not.toMatch(/\b\d{3}\b/);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("resolves via onError when polling errors (e.g. expired session) instead of spinning forever", () => {
    // job stays null (never resolved) but the hook surfaces an error.
    setJob(null, new Error("session expired"));
    const onComplete = vi.fn();
    const onError = vi.fn();
    render(
      <FormatDraftingIndicator jobId="job-1" format="thread" onComplete={onComplete} onError={onError} />
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onComplete).not.toHaveBeenCalled();
  });
});
