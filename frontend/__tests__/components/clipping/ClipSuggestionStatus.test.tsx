import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClipSuggestionStatus } from "@/components/clipping/ClipSuggestionStatus";
import { APIError } from "@/lib/api";
import {
  clipsApi,
  isSuggestionRunning,
  suggestionLine,
  type ClipsApi,
  type SuggestionStatus as Status,
} from "@/lib/clipping/clipsApi";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

function status(over: Partial<Status> = {}): Status {
  return {
    recording_id: "r1",
    transcript_available: true,
    suggestions_available: true,
    job_id: null,
    job_status: null,
    windows_done: 0,
    windows_total: 0,
    suggested_count: 0,
    failure_code: null,
    failure_message: null,
    runs_used: 2,
    runs_limit: 100,
    ...over,
  };
}

function fakeApi(over: Partial<ClipsApi> = {}): ClipsApi {
  return {
    startSuggestions: vi.fn(async () => status({ job_id: "j1", job_status: "pending", windows_total: 3 })),
    suggestionStatus: vi.fn(async () => status()),
    listClips: vi.fn(async () => ({ recording_id: "r1", clips: [] })),
    getClip: vi.fn(),
    ...over,
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("clip suggestion helpers", () => {
  it("writes bounded lines without dashes", () => {
    const lines = [
      suggestionLine(null),
      suggestionLine(status({ transcript_available: false })),
      suggestionLine(status()),
      suggestionLine(status({ job_status: "pending" })),
      suggestionLine(status({ job_status: "in_progress", windows_done: 1, windows_total: 4 })),
      suggestionLine(status({ job_status: "in_progress", windows_total: 1 })),
      suggestionLine(status({ job_status: "complete", suggested_count: 1 })),
      suggestionLine(status({ job_status: "complete", suggested_count: 7 })),
      suggestionLine(status({ job_status: "failed" })),
      suggestionLine(status({ job_status: "complete", suggested_count: 0 })),
      suggestionLine(status({ suggestions_available: false })),
    ];
    expect(lines[4]).toBe("Finding clips: 1 of 4 parts read.");
    expect(lines[6]).toBe("1 suggested clip to review.");
    expect(lines[7]).toBe("7 suggested clips to review.");
    expect(lines[9]).toBe("No suggested clips left to review.");
    expect(lines[10]).toBe("Clip suggestions are not available right now.");
    for (const line of lines) {
      expect(line.length).toBeLessThan(80);
      expect(line).not.toMatch(/—|--/);
    }
    expect(isSuggestionRunning(status({ job_status: "in_progress" }))).toBe(true);
    expect(isSuggestionRunning(status({ job_status: "failed" }))).toBe(false);
    expect(isSuggestionRunning(null)).toBe(false);
  });

  it("calls the routes under the recording", async () => {
    const { fetchAPI } = await import("@/lib/api");
    await clipsApi.startSuggestions("c 1", "r1");
    await clipsApi.suggestionStatus("c1", "r1");
    await clipsApi.listClips("c1", "r1", ["suggested", "accepted"]);
    await clipsApi.getClip("c1", "r1", "k1");
    const calls = vi.mocked(fetchAPI).mock.calls.map((c) => c[0]);
    expect(calls).toEqual([
      "/clients/c%201/recordings/r1/clip-suggestions",
      "/clients/c1/recordings/r1/clip-suggestions",
      "/clients/c1/recordings/r1/clips?status=suggested&status=accepted",
      "/clients/c1/recordings/r1/clips/k1",
    ]);
    expect(vi.mocked(fetchAPI).mock.calls[0][1]).toMatchObject({ method: "POST" });
  });
});

describe("ClipSuggestionStatus", () => {
  it("starts a run, polls with progress, and reports completion once", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onComplete = vi.fn();
    const statuses = [
      status({ job_id: "j1", job_status: "in_progress", windows_done: 1, windows_total: 3 }),
      status({ job_id: "j1", job_status: "complete", windows_done: 3, windows_total: 3, suggested_count: 5 }),
    ];
    const api = fakeApi();
    vi.mocked(api.suggestionStatus)
      .mockResolvedValueOnce(status())
      .mockImplementation(async () => statuses.shift() ?? status({ job_id: "j1", job_status: "complete", suggested_count: 5 }));
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} pollMs={1000} onComplete={onComplete} />);

    const button = await screen.findByRole("button", { name: "Find clips" });
    expect(screen.getByText("2 of 100 suggestion runs used this month.")).toBeTruthy();
    fireEvent.click(button);
    await waitFor(() => expect(api.startSuggestions).toHaveBeenCalledWith("c1", "r1"));
    expect(await screen.findByRole("status")).toHaveProperty("textContent", "Finding clips: starting.");
    expect(document.activeElement).toBe(screen.getByRole("status"));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByRole("progressbar").getAttribute("aria-valuetext")).toBe("1 of 3 parts read");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByRole("status").textContent).toBe("5 suggested clips to review.");
    expect(onComplete).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Find clips again" })).toBeTruthy();
    expect(screen.getByRole("status").getAttribute("aria-live")).toBe("polite");
  });

  it("does not report a run that was already complete on load", async () => {
    const onComplete = vi.fn();
    const api = fakeApi({ suggestionStatus: vi.fn(async () => status({ job_id: "old", job_status: "complete", suggested_count: 2 })) });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} onComplete={onComplete} />);
    await screen.findByRole("button", { name: "Find clips again" });
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("shows the plain failure and offers Try again", async () => {
    const api = fakeApi({
      suggestionStatus: vi.fn(async () =>
        status({ job_id: "j1", job_status: "failed", failure_code: "timed_out", failure_message: "Finding clips took too long and stopped." }),
      ),
    });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Finding clips took too long and stopped.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("keeps a server refusal on screen", async () => {
    const api = fakeApi({
      startSuggestions: vi.fn(() => Promise.reject(new APIError("You have used this month's clip suggestions.", "SUGGESTION_LIMIT", 422))),
    });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Find clips" }));
    expect(await screen.findByText("You have used this month's clip suggestions.")).toBeTruthy();
  });

  it("hides the start button without a transcript or at the monthly limit", async () => {
    const api = fakeApi({ suggestionStatus: vi.fn(async () => status({ transcript_available: false, suggestions_available: false })) });
    const { unmount } = render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    await screen.findByText("Clip suggestions need a transcript first.");
    expect(screen.queryByRole("button")).toBeNull();
    unmount();

    const limited = fakeApi({ suggestionStatus: vi.fn(async () => status({ runs_used: 100, runs_limit: 100 })) });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={limited} />);
    await screen.findByText("You have used all 100 clip suggestion runs on your plan this month.");
    expect(screen.queryByRole("button")).toBeNull();
    // Story 31.11: at the limit, the way out is choosing a plan.
    expect(screen.getByRole("link", { name: "Choose a plan" }).getAttribute("href")).toBe("/account#choose-plan");
  });

  it("words the at-limit line for one run and for no runs", async () => {
    const one = fakeApi({ suggestionStatus: vi.fn(async () => status({ runs_used: 1, runs_limit: 1 })) });
    const { unmount } = render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={one} />);
    expect(await screen.findByText("You have used all 1 clip suggestion run on your plan this month.")).toBeTruthy();
    unmount();
    const none = fakeApi({ suggestionStatus: vi.fn(async () => status({ runs_used: 0, runs_limit: 0 })) });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={none} />);
    expect(await screen.findByText("Clip suggestions are not available on your account right now.")).toBeTruthy();
  });

  it("shows the reset date and upgrade link from a plan-limit refusal", async () => {
    const api = fakeApi({
      startSuggestions: vi.fn(() =>
        Promise.reject(
          new APIError("You have used 20 of the 20 clip suggestion runs on your Growth plan this month.", "SUGGESTION_LIMIT", 422, {
            resets_on: "2027-01-01",
            upgrade_url: "/account#choose-plan",
          }),
        ),
      ),
    });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Find clips" }));
    expect(await screen.findByText(/20 of the 20 clip suggestion runs/)).toBeTruthy();
    expect(screen.getByText("Your runs reset on 1 January 2027.")).toBeTruthy();
    const link = screen.getByRole("link", { name: "Choose a plan" });
    expect(link.getAttribute("href")).toBe("/account#choose-plan");
    expect(link.className).toContain("min-h-11");
  });

  it("offers Check again when the status cannot be read", async () => {
    const api = fakeApi({ suggestionStatus: vi.fn(() => Promise.reject(new Error("offline"))) });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    expect(await screen.findByText("Status not available.")).toBeTruthy();
    const again = screen.getByRole("button", { name: "Check again" });
    expect(again.className).toContain("min-h-11");
  });
});

describe("ClipSuggestionStatus edge cases", () => {
  it("keeps Try again for a failed run at the monthly limit", async () => {
    const api = fakeApi({
      suggestionStatus: vi.fn(async () =>
        status({ job_id: "j1", job_status: "failed", failure_message: "Stopped.", runs_used: 100, runs_limit: 100 }),
      ),
    });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("offers no start when the service is not configured", async () => {
    const api = fakeApi({ suggestionStatus: vi.fn(async () => status({ suggestions_available: false })) });
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} />);
    await screen.findByText("Clip suggestions are not available right now.");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("ignores an answer that arrives after unmount", async () => {
    let resolve: (s: Status) => void = () => {};
    const api = fakeApi({ suggestionStatus: vi.fn(() => new Promise<Status>((r) => (resolve = r))) });
    const onComplete = vi.fn();
    const { unmount } = render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} onComplete={onComplete} />);
    unmount();
    await act(async () => resolve(status({ job_id: "j", job_status: "complete" })));
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("keeps following a run through a failed read with backoff", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi();
    vi.mocked(api.suggestionStatus)
      .mockResolvedValueOnce(status({ job_id: "j1", job_status: "in_progress", windows_total: 2 }))
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue(status({ job_id: "j1", job_status: "complete", suggested_count: 2 }));
    render(<ClipSuggestionStatus clientId="c1" recordingId="r1" api={api} pollMs={1000} />);
    await screen.findByText("Finding clips: 0 of 2 parts read.");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(api.suggestionStatus).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(api.suggestionStatus).toHaveBeenCalledTimes(2); // backed off to 2 s
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByRole("status").textContent).toBe("2 suggested clips to review.");
  });
});
