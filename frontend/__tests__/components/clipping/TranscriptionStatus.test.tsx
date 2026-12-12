import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TranscriptionStatus } from "@/components/clipping/TranscriptionStatus";
import { APIError } from "@/lib/api";
import { groupTranscriptLines, TranscriptView } from "@/components/clipping/TranscriptView";
import {
  formatTimestamp,
  transcriptionLine,
  type TranscriptionApi,
  type TranscriptionStatus as Status,
  type TranscriptPage,
} from "@/lib/clipping/transcriptionApi";

function status(over: Partial<Status> = {}): Status {
  return {
    recording_id: "r1",
    recording_status: "audio_ready",
    job_id: null,
    job_status: null,
    parts_done: 0,
    parts_total: 3,
    failure_code: null,
    failure_message: null,
    transcript_available: false,
    word_count: null,
    language: null,
    ...over,
  };
}

function fakeApi(over: Partial<TranscriptionApi> = {}): TranscriptionApi {
  return {
    start: vi.fn(async () => status({ recording_status: "transcribing", job_status: "pending" })),
    status: vi.fn(async () => status()),
    transcript: vi.fn(async () => page()),
    ...over,
  };
}

function page(over: Partial<TranscriptPage> = {}): TranscriptPage {
  return {
    recording_id: "r1",
    provider: "openai",
    model: "whisper-1",
    language: "english",
    duration_seconds: 4000,
    word_count: 3,
    offset: 0,
    next_offset: null,
    words: [
      { i: 0, start: 0, end: 0.4, text: "Hello,", raw: "hello" },
      { i: 1, start: 0.5, end: 0.9, text: "world.", raw: "world" },
      { i: 2, start: 3725, end: 3725.5, text: "Next", raw: "next" },
    ],
    segments: [
      { start: 0, end: 0.9, text: "Hello, world.", first_word: 0 },
      { start: 3725, end: 3725.5, text: "Next", first_word: 2 },
    ],
    ...over,
  };
}

afterEach(() => {
  vi.useRealTimers();
});

describe("transcription helpers", () => {
  it("formats timestamps and bounded status lines", () => {
    expect(formatTimestamp(0)).toBe("0:00");
    expect(formatTimestamp(65.9)).toBe("1:05");
    expect(formatTimestamp(3725)).toBe("1:02:05");
    expect(transcriptionLine(status({ recording_status: "transcribing", parts_done: 1 }))).toBe(
      "Transcribing: 1 of 3 parts done.",
    );
    expect(transcriptionLine(status({ recording_status: "transcribed", word_count: 38000 }))).toBe(
      "Transcript ready: 38,000 words.",
    );
    for (const s of ["transcribing", "transcribed", "transcription_failed", "audio_ready", "audio_expired", "created"]) {
      const line = transcriptionLine(status({ recording_status: s }));
      expect(line).not.toMatch(/—|--|!/);
      expect(line.length).toBeLessThan(90);
    }
  });

  it("groups words into lines at segment starts", () => {
    const lines = groupTranscriptLines(page().words, page().segments);
    expect(lines.map((l) => l.words.map((w) => w.text).join(" "))).toEqual(["Hello, world.", "Next"]);
    const many = Array.from({ length: 30 }, (_, i) => ({ i, start: i, end: i + 0.5, text: `w${i}`, raw: `w${i}` }));
    expect(groupTranscriptLines(many, []).map((l) => l.words.length)).toEqual([24, 6]);
  });
});

describe("TranscriptionStatus", () => {
  it("starts transcription, polls parts progress, and reports completion", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const statuses = [
      status(),
      status({ recording_status: "transcribing", parts_done: 2 }),
      status({ recording_status: "transcribed", parts_done: 3, transcript_available: true, word_count: 12 }),
    ];
    const api = fakeApi({ status: vi.fn(async () => statuses.shift() ?? statuses[0]) });
    const onTranscribed = vi.fn();
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} pollMs={1000} onTranscribed={onTranscribed} />);

    const button = await screen.findByRole("button", { name: "Transcribe" });
    const live = screen.getByRole("status");
    expect(live).toHaveAttribute("aria-live", "polite");
    fireEvent.click(button);
    await waitFor(() => expect(api.start).toHaveBeenCalledWith("c1", "r1"));
    expect(await screen.findByText("Transcribing: 0 of 3 parts done.")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(await screen.findByText("Transcribing: 2 of 3 parts done.")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "67");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(await screen.findByText("Transcript ready: 12 words.")).toBeInTheDocument();
    expect(onTranscribed).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(api.status).toHaveBeenCalledTimes(3); // polling stopped
  });

  it("shows the plain failure reason with a retry action", async () => {
    const api = fakeApi({
      status: vi.fn(async () =>
        status({
          recording_status: "transcription_failed",
          failure_code: "provider_unavailable",
          failure_message: "The transcription service is busy or unavailable. Try again in a few minutes.",
        }),
      ),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The transcription service is busy");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.start).toHaveBeenCalledTimes(1));
  });

  it("explains a refused start and a failed status read", async () => {
    const api = fakeApi({
      start: vi.fn(async () =>
        Promise.reject(new APIError("This recording would go over this month's transcription allowance.", "TRANSCRIPTION_LIMIT", 422)),
      ),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("transcription allowance");

    const broken = fakeApi({ status: vi.fn(async () => Promise.reject(new Error("network"))) });
    render(<TranscriptionStatus clientId="c1" recordingId="r2" api={broken} />);
    expect(await screen.findByText(/could not be loaded/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Check again" })).toBeInTheDocument();
  });
});

describe("TranscriptionStatus plan limits (Story 31.11)", () => {
  it("shows the refusal, the reset date and a See plans link", async () => {
    const message =
      "This recording needs 45 minutes of transcription, and your Starter plan has 10 minutes left this month.";
    const api = fakeApi({
      start: vi.fn(async () =>
        Promise.reject(
          new APIError(message, "TRANSCRIPTION_LIMIT", 422, {
            resets_on: "2027-01-01",
            upgrade_url: "/account#choose-plan",
          }),
        ),
      ),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Starter plan has 10 minutes left");
    expect(screen.getByText("Your allowance resets on 1 January 2027.")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "See plans" });
    expect(link).toHaveAttribute("href", "/account#choose-plan");
    expect(link.className).toContain("min-h-11");
  });

  it("does not repeat a reset date the message already gives, and offers no upgrade when the plan could not be read", async () => {
    const dated = fakeApi({
      start: vi.fn(async () =>
        Promise.reject(
          new APIError("Over. Your allowance resets on 1 January 2027.", "TRANSCRIPTION_LIMIT", 422, {
            plan: "starter",
            resets_on: "2027-01-01",
          }),
        ),
      ),
    });
    const { unmount } = render(<TranscriptionStatus clientId="c1" recordingId="r1" api={dated} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    await screen.findByRole("alert");
    expect(screen.getAllByText(/1 January 2027/)).toHaveLength(1);
    unmount();

    const unread = fakeApi({
      start: vi.fn(async () =>
        Promise.reject(
          new APIError("We could not check your plan just now. Try again in a few minutes.", "TRANSCRIPTION_LIMIT", 422, {
            plan: "unverified",
            resets_on: null,
          }),
        ),
      ),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r2" api={unread} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not check your plan");
    expect(screen.queryByRole("link", { name: "See plans" })).toBeNull();
    expect(screen.queryByText(/resets on/)).toBeNull();
  });

  it("never follows an off-site upgrade link and shows no link for other errors", async () => {
    const api = fakeApi({
      start: vi.fn(async () =>
        Promise.reject(new APIError("Over.", "TRANSCRIPTION_LIMIT", 422, { upgrade_url: "//evil.example" })),
      ),
    });
    const { unmount } = render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    expect(await screen.findByRole("link", { name: "See plans" })).toHaveAttribute("href", "/account#choose-plan");
    unmount();

    const other = fakeApi({
      start: vi.fn(async () => Promise.reject(new APIError("Not ready.", "AUDIO_NOT_READY", 409))),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r2" api={other} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    await screen.findByRole("alert");
    expect(screen.queryByRole("link", { name: "See plans" })).toBeNull();
  });
});

describe("TranscriptionStatus resilience", () => {
  it("keeps following a run through a failed status read", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const responses: Array<Status | Error> = [
      status({ recording_status: "transcribing", parts_done: 1 }),
      new Error("offline"),
      status({ recording_status: "transcribing", parts_done: 2 }),
    ];
    const api = fakeApi({
      status: vi.fn(async () => {
        const next = responses.shift() ?? status({ recording_status: "transcribed", transcript_available: true });
        if (next instanceof Error) throw next;
        return next;
      }),
    });
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} pollMs={1000} />);
    expect(await screen.findByText("Transcribing: 1 of 3 parts done.")).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
    expect(screen.getByRole("button", { name: "Check again" })).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(await screen.findByText("Transcribing: 2 of 3 parts done.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows a friendly message when the start fails offline", async () => {
    const api = fakeApi({ start: vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))) });
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Check your connection");
    expect(alert).not.toHaveTextContent("Failed to fetch");
  });

  it("ignores a late answer for a recording it no longer shows", async () => {
    let resolveOld: (s: Status) => void = () => {};
    const api = fakeApi({
      status: vi.fn((_c: string, rid: string) =>
        rid === "old"
          ? new Promise<Status>((res) => {
              resolveOld = res;
            })
          : Promise.resolve(status({ recording_id: "new", recording_status: "audio_ready" })),
      ),
    });
    const { rerender } = render(<TranscriptionStatus clientId="c1" recordingId="old" api={api} />);
    rerender(<TranscriptionStatus clientId="c1" recordingId="new" api={api} />);
    expect(await screen.findByRole("button", { name: "Transcribe" })).toBeInTheDocument();
    await act(async () => {
      resolveOld(status({ recording_id: "old", recording_status: "transcribed", word_count: 5, transcript_available: true }));
    });
    expect(screen.queryByText("Transcript ready: 5 words.")).not.toBeInTheDocument();
  });
});

describe("TranscriptView", () => {
  it("renders timestamped lines and pages on demand", async () => {
    const api = fakeApi({
      transcript: vi
        .fn()
        .mockResolvedValueOnce(page({ word_count: 3, next_offset: 2, words: page().words.slice(0, 2), segments: page().segments.slice(0, 1) }))
        .mockResolvedValueOnce(page({ offset: 2, words: page().words.slice(2), segments: page().segments.slice(1) })),
    });
    render(<TranscriptView clientId="c1" recordingId="r1" api={api} pageSize={2} />);
    expect(await screen.findByText("Hello, world.")).toBeInTheDocument();
    expect(screen.getByText("0:00")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Showing 2 of 3 words.");
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Next")).toBeInTheDocument();
    expect(screen.getByText("1:02:05")).toBeInTheDocument();
    expect(api.transcript).toHaveBeenLastCalledWith("c1", "r1", { offset: 2, limit: 2 });
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });

  it("says so when there is no speech, and offers a retry on error", async () => {
    const empty = fakeApi({ transcript: vi.fn(async () => page({ word_count: 0, words: [], segments: [] })) });
    render(<TranscriptView clientId="c1" recordingId="r1" api={empty} />);
    expect(await screen.findByText("No speech was found in this recording.")).toBeInTheDocument();

    const failing = fakeApi({ transcript: vi.fn(async () => Promise.reject(new Error("x"))) });
    render(<TranscriptView clientId="c1" recordingId="r2" api={failing} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("TranscriptionStatus in the recording steps (s41)", () => {
  it("names the start after both actions, reports the start once, and is the step's primary action", async () => {
    let finish: (s: Status) => void = () => {};
    const api = fakeApi({ start: vi.fn(() => new Promise<Status>((r) => (finish = r))) });
    const onStart = vi.fn();
    render(
      <TranscriptionStatus
        clientId="c1"
        recordingId="r1"
        api={api}
        startLabel="Transcribe and find clips"
        onStart={onStart}
      />,
    );
    const button = await screen.findByRole("button", { name: "Transcribe and find clips" });
    expect(button.className).toMatch(/shadow-brutal/);
    expect(screen.getByRole("heading", { level: 3, name: "Transcription" })).toBeTruthy();
    fireEvent.click(button);
    fireEvent.click(button); // a second click while the first start is on its way
    await waitFor(() => expect(api.start).toHaveBeenCalledTimes(1));
    // Reported only once the server accepted the start.
    expect(onStart).not.toHaveBeenCalled();
    await act(async () => finish(status({ recording_status: "transcribing", job_status: "pending" })));
    expect(onStart).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Transcribe and find clips" })).toBeNull();
  });

  it("reports a refused start, and a failed transcription, as a failure (never as a start)", async () => {
    const api = fakeApi({
      start: vi.fn(async () => {
        throw new APIError("You have used all your transcription minutes.", "LIMIT", 402);
      }),
    });
    const onStart = vi.fn();
    const onFailure = vi.fn();
    const { unmount } = render(
      <TranscriptionStatus clientId="c1" recordingId="r1" api={api} onStart={onStart} onFailure={onFailure} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe" }));
    await waitFor(() => expect(onFailure).toHaveBeenCalled());
    expect(onStart).not.toHaveBeenCalled();
    unmount();
    const failedApi = fakeApi({ status: vi.fn(async () => status({ recording_status: "transcription_failed" })) });
    const onFailed = vi.fn();
    render(<TranscriptionStatus clientId="c1" recordingId="r1" api={failedApi} onFailure={onFailed} />);
    await waitFor(() => expect(onFailed).toHaveBeenCalled());
  });
});
