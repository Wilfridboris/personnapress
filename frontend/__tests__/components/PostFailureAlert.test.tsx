import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { renderHook } from "@testing-library/react";
import { PostFailureAlert } from "@/components/campaigns/PostFailureAlert";
import { MAX_RETRY_POLLS, RETRY_UNCONFIRMED, usePublishRetry } from "@/hooks/usePublishRetry";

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
  useUIStore: (selector: (s: { addToast: typeof mockAddToast }) => unknown) => selector({ addToast: mockAddToast }),
}));

function alert(overrides: Partial<React.ComponentProps<typeof PostFailureAlert>> = {}) {
  const onRetry = vi.fn();
  render(
    <PostFailureAlert
      platformName="LinkedIn"
      message="LinkedIn refused the post. Reconnect LinkedIn, then retry."
      attemptCount={1}
      canRetry
      onRetry={onRetry}
      {...overrides}
    />,
  );
  return onRetry;
}

describe("PostFailureAlert (s23)", () => {
  it("shows the platform's message, Retry LinkedIn and the attempt count", () => {
    const onRetry = alert();
    expect(screen.getByText("LinkedIn refused the post. Reconnect LinkedIn, then retry.")).toBeInTheDocument();
    expect(screen.getByText("Attempt 1 of 3")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry LinkedIn" }));
    expect(onRetry).toHaveBeenCalledWith(false);
  });

  it("offers no retry at 3 attempts and says so", () => {
    alert({ attemptCount: 3 });
    expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();
    expect(screen.getByText("Attempt 3 of 3. No retries are left for this publish.")).toBeInTheDocument();
  });

  it("offers Post again anyway after an unknown outcome", () => {
    const onRetry = alert({ outcomeUnknown: true });
    fireEvent.click(
      screen.getByRole("button", { name: "I checked LinkedIn and the post is not there. Post again anyway." }),
    );
    expect(onRetry).toHaveBeenCalledWith(true);
  });

  it("waits while another publish runs", () => {
    alert({ publishRunning: true });
    expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Publishing is still running/)).toBeInTheDocument();
  });

  it("shows only the message where the Campaign takes no retry", () => {
    alert({ canRetry: false });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByText(/Attempt/)).not.toBeInTheDocument();
  });

  it("holds the button while the retry runs", () => {
    alert({ retrying: true });
    expect(screen.getByRole("button", { name: /Retrying LinkedIn/ })).toBeInTheDocument();
  });
});

describe("usePublishRetry (s23, was the Retry panel)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("starts the retry, polls its job and settles once it ends", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-9" });
    mockJobGet.mockResolvedValue({ status: "complete" });
    const onActive = vi.fn();
    const onSettled = vi.fn();
    const { result } = renderHook(() => usePublishRetry({ campaignId: "c-1", onActive, onSettled }));

    let done: Promise<void> | undefined;
    act(() => {
      done = result.current.retry("linkedin");
    });
    expect(result.current.retrying.linkedin).toBe(true);
    await waitFor(() => expect(mockRetryPublish).toHaveBeenCalledWith("c-1", "linkedin"));
    await waitFor(() => expect(onActive).toHaveBeenCalledTimes(1));
    await act(async () => {
      await done;
    });
    expect(mockJobGet).toHaveBeenCalledWith("job-9");
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(result.current.retrying.linkedin).toBe(false);
  }, 8000);

  it("sends the confirmation for Post again anyway", async () => {
    mockRetryPublish.mockResolvedValueOnce({ job_id: "job-9" });
    mockJobGet.mockResolvedValue({ status: "failed" });
    const { result } = renderHook(() => usePublishRetry({ campaignId: "c-1" }));
    await act(async () => {
      await result.current.retry("x", true);
    });
    expect(mockRetryPublish).toHaveBeenCalledWith("c-1", "x", { postAgainAnyway: true });
  }, 8000);

  it("shows the server's message when the retry is refused", async () => {
    const { APIError } = await import("@/lib/api");
    mockRetryPublish.mockRejectedValueOnce(
      new (APIError as unknown as new (m: string, c: string) => Error)("Maximum retries reached.", "MAX_RETRIES_REACHED"),
    );
    const onSettled = vi.fn();
    const { result } = renderHook(() => usePublishRetry({ campaignId: "c-1", onSettled }));
    await act(async () => {
      await result.current.retry("linkedin");
    });
    expect(mockAddToast).toHaveBeenCalledWith("Maximum retries reached.", "error");
    expect(onSettled).not.toHaveBeenCalled();
    expect(result.current.retrying.linkedin).toBe(false);
  });

  it("stops polling after about 5 minutes, unlocks the card and asks for a refresh", async () => {
    vi.useFakeTimers();
    try {
      mockRetryPublish.mockResolvedValueOnce({ job_id: "job-slow" });
      mockJobGet.mockResolvedValue({ status: "in_progress" });
      const onSettled = vi.fn();
      const { result } = renderHook(() => usePublishRetry({ campaignId: "c-1", onSettled }));
      let done: Promise<void> | undefined;
      act(() => {
        done = result.current.retry("linkedin");
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000 * MAX_RETRY_POLLS + 2000);
        await done;
      });
      expect(mockJobGet).toHaveBeenCalledTimes(MAX_RETRY_POLLS);
      expect(mockAddToast).toHaveBeenCalledWith(RETRY_UNCONFIRMED, "error");
      expect(RETRY_UNCONFIRMED).toBe("We could not confirm the retry. Refresh to see the result.");
      expect(onSettled).toHaveBeenCalledTimes(1);
      expect(result.current.retrying.linkedin).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });
});
