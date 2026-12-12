import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { APIError } from "@/lib/api";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";
import type { ClippingUsage, ClippingUsageApi } from "@/lib/clipping/usageApi";
import {
  clipCountsLine,
  formatRecordingDuration,
  moreCampaignsText,
  recordingCampaignLinks,
  recordingStage,
  recordingStatusText,
} from "@/lib/clipping/library";
import { clearSessionFile, getSessionFile, setSessionFile } from "@/lib/clipping/sessionFiles";
import { markClientNavigation, resetNavigationFocus } from "@/lib/navigation-focus";

const push = vi.fn();
const replace = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => "/clients/c1/clips",
  useRouter: () => ({ push, replace, refresh: vi.fn() }),
}));

// The studio and transcription status have their own tests; here they are stubs that show their props.
const workspaceProps: Array<Record<string, unknown>> = [];
vi.mock("@/components/clipping/ClipStudioWorkspace", () => ({
  ClipStudioWorkspace: (props: Record<string, unknown>) => {
    workspaceProps.push(props);
    const file = props.file as File | null;
    return (
      <div data-testid="studio">
        studio file: {file ? file.name : "none"}
        <button type="button" onClick={() => (props.onFileSelected as (f: File) => void)(new File(["b"], "picked.mp4"))}>
          pick file
        </button>
      </div>
    );
  },
}));
let transcribed: (() => void) | null = null;
vi.mock("@/components/clipping/TranscriptionStatus", () => ({
  TranscriptionStatus: (props: { onTranscribed?: () => void }) => {
    transcribed = props.onTranscribed ?? null;
    return <p>transcription status</p>;
  },
}));
vi.mock("@/components/clipping/TranscriptView", () => ({
  TranscriptView: () => <p>read-only transcript</p>,
}));
let opened: ((result: unknown, file: File) => void) | null = null;
// Out of clipping time, the real control shows "See plans" before a
// disabled file input; the mock does the same when this is false.
let mockFileInputEnabled = true;
vi.mock("@/components/clipping/OpenRecording", () => ({
  OpenRecording: (props: { onOpened: (result: unknown, file: File) => void }) => {
    opened = props.onOpened;
    return (
      <>
        <p>open recording</p>
        <a href="/account#choose-plan">See plans</a>
        <input type="file" aria-label="Choose a video file" disabled={!mockFileInputEnabled} />
      </>
    );
  },
}));

// Only forgetting is watched; the rest of the handle store stays real.
vi.mock("@/lib/clipping/fileHandles", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/clipping/fileHandles")>()),
  forgetFileHandle: vi.fn(async () => undefined),
}));

import { forgetFileHandle } from "@/lib/clipping/fileHandles";
import { ClipsLibrary } from "@/components/clipping/library/ClipsLibrary";
import { RecordingPage } from "@/components/clipping/library/RecordingPage";

const BANNED = /[—]|--|!|[\u{1F300}-\u{1FAFF}]/u;

function recording(over: Partial<SourceRecording> = {}): SourceRecording {
  return {
    id: "r1",
    client_id: "c1",
    file_name: "Episode 12 pricing.mp4",
    byte_size: 1000,
    duration_seconds: 3909,
    width: 1920,
    height: 1080,
    frame_rate: 30,
    container: "mp4",
    video_codec: "avc",
    audio_codec: "aac",
    has_audio: true,
    fingerprint: "v1:1000:ab",
    status: "transcribed",
    failure_reason: null,
    audio_format: "opus-webm",
    audio_sample_rate: 16000,
    audio_part_count: 1,
    audio_parts: [],
    audio_ready_at: null,
    audio_deleted_at: null,
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-11-30T12:00:00Z",
    clip_counts: { suggested: 3, accepted: 1, exported: 1, in_campaign: 1 },
    ...over,
  };
}

function fakeApi(over: Partial<RecordingsApi> = {}): RecordingsApi {
  return {
    getLimits: vi.fn(),
    list: vi.fn(async () => ({ items: [recording()] })),
    match: vi.fn(),
    create: vi.fn(),
    get: vi.fn(async () => recording()),
    issueUploadTargets: vi.fn(),
    confirmPart: vi.fn(),
    completeAudio: vi.fn(),
    abandonAudio: vi.fn(),
    remove: vi.fn(async () => undefined),
    ...over,
  } as RecordingsApi;
}

const usage: ClippingUsage = {
  plan: "growth",
  plan_label: "Growth plan",
  month: "2026-12-01",
  resets_on: "2027-01-01",
  max_recording_seconds: 10800,
  near_limit_share: 0.8,
  transcription: { limit_seconds: 36000, used_seconds: 0, reserved_seconds: 0, remaining_seconds: 36000 },
  suggestions: { limit_runs: 20, used_runs: 0, remaining_runs: 20 },
  clients: [],
  upgrade_url: "/account#choose-plan",
};
const usageApi: ClippingUsageApi = { usage: vi.fn(async () => usage) };
const CAPS: ClippingCapabilities = {
  webCodecs: true,
  worker: true,
  offscreenCanvas: true,
  mobile: false,
  videoDecode: true,
  audioDecode: true,
  videoEncode: { "1080p": { supported: true, hardware: true }, "720p": { supported: true, hardware: true } },
  audioEncode: true,
  hardwareEncoder: true,
};
const full = decideClippingSupport(CAPS);
const phone = decideClippingSupport({ ...CAPS, mobile: true });
const PHONE_MESSAGE = phone.status === "unsupported" ? phone.message : "";

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  push.mockReset();
  workspaceProps.length = 0;
  opened = null;
  transcribed = null;
});
afterEach(() => {
  clearSessionFile("r1");
  clearSessionFile("r2");
});

describe("library words", () => {
  it("maps every status to plain words and a stage", () => {
    expect(recordingStatusText({ status: "audio_uploading", failure_reason: null }).label).toBe("Audio being prepared");
    expect(recordingStatusText({ status: "audio_ready", failure_reason: null }).label).toBe("Ready to transcribe");
    expect(recordingStatusText({ status: "transcribing", failure_reason: null }).label).toBe("Transcribing");
    expect(recordingStatusText({ status: "transcribed", failure_reason: null }).label).toBe("Transcribed");
    const failed = recordingStatusText({ status: "transcription_failed", failure_reason: "timed_out" });
    expect(failed.label).toBe("Transcription failed");
    expect(failed.detail).toMatch(/took too long/);
    expect(recordingStatusText({ status: "failed", failure_reason: "upload_timed_out" }).detail).toMatch(/resume/);
    expect(recordingStage("created")).toBe("audio");
    expect(recordingStage("audio_expired")).toBe("audio");
    expect(recordingStage("transcription_failed")).toBe("transcribe");
    expect(recordingStage("transcribed")).toBe("clips");
    for (const s of ["created", "audio_uploading", "audio_ready", "audio_expired", "failed", "transcribing", "transcribed", "transcription_failed"]) {
      const t = recordingStatusText({ status: s as SourceRecording["status"], failure_reason: "internal" });
      expect(`${t.label} ${t.detail ?? ""}`).not.toMatch(BANNED);
    }
  });

  it("counts clips by status and formats lengths", () => {
    expect(clipCountsLine({ suggested: 3, accepted: 1, exported: 1, in_campaign: 1 })).toBe(
      "4 clips (3 suggested, 1 kept). 1 exported, 1 in a Campaign.",
    );
    expect(clipCountsLine({ suggested: 0, accepted: 2, exported: 2, in_campaign: 2 })).toBe(
      "2 clips (2 kept). 2 exported, 2 in Campaigns.",
    );
    expect(clipCountsLine({ suggested: 1, accepted: 0, exported: 0, in_campaign: 0 })).toBe("1 clip (1 suggested).");
    expect(clipCountsLine(null)).toBe("No clips yet");
    expect(formatRecordingDuration(3909)).toBe("1:05:09");
    expect(formatRecordingDuration(249)).toBe("4:09");
  });

  it("lists Campaign links and counts the ones left out", () => {
    expect(recordingCampaignLinks({ campaigns: null, campaign_count: null })).toEqual({ links: [], more: 0 });
    expect(
      recordingCampaignLinks({ campaigns: [{ id: "a", title: " Spring " }, { id: "", title: "x" }], campaign_count: 4 }),
    ).toEqual({ links: [{ id: "a", title: "Spring" }], more: 3 });
    expect(recordingCampaignLinks({ campaigns: [{ id: "a", title: "A" }], campaign_count: 0 })).toEqual({
      links: [{ id: "a", title: "A" }],
      more: 0,
    });
    expect(moreCampaignsText(2)).toBe("and 2 more");
    expect(moreCampaignsText(0)).toBe("");
  });

  it("keeps files in memory per recording", () => {
    const f = new File(["a"], "a.mp4");
    setSessionFile("r1", f);
    expect(getSessionFile("r1")).toBe(f);
    expect(getSessionFile("r2")).toBeNull();
    clearSessionFile("r1");
    expect(getSessionFile("r1")).toBeNull();
  });
});

describe("ClipsLibrary", () => {
  const props = { clientId: "c1", usageApi, detect: async () => full, loadClient: async () => ({ name: "Acme" }) };

  it("lists recordings with status, clip counts, date and an Open link", async () => {
    wrap(<ClipsLibrary {...props} api={fakeApi()} />);
    expect(screen.getByRole("heading", { level: 1, name: "Clips" })).toBeTruthy();
    // Until the Client's name loads the subtitle says "Client"; the description sits below the header.
    expect(screen.getByText("Client")).toBeTruthy();
    expect(screen.getByText(/Turn a long recording into short vertical clips/).closest("header")).toBeNull();
    expect(screen.getByText("Loading recordings.")).toBeTruthy();
    const item = await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    expect(within(item).getByText("Transcribed")).toBeTruthy();
    expect(within(item).getByText("4 clips (3 suggested, 1 kept). 1 exported, 1 in a Campaign.")).toBeTruthy();
    expect(within(item).getByText(/1:05:09 · Added 30 November 2026/)).toBeTruthy();
    expect(within(item).getByRole("link", { name: "Open" }).getAttribute("href")).toBe("/clients/c1/clips/r1");
    expect(await screen.findByText("Acme")).toBeTruthy();
    expect(screen.getByText("open recording")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("draws each row as a kit Card with a video tile, the kit badge and kit Buttons (s28)", async () => {
    const { container } = wrap(
      <ClipsLibrary
        {...props}
        api={fakeApi({ list: vi.fn(async () => ({ items: [recording(), recording({ id: "r2", file_name: "Talk.mp4", status: "audio_ready" })] })) })}
      />,
    );
    expect(container.querySelectorAll("[data-skeleton='row']").length).toBeGreaterThan(0);
    const item = await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    expect(container.querySelector("[data-skeleton='row']")).toBeNull();
    expect(item).not.toHaveClass("shadow-[4px_4px_0px_#111111]");
    const tile = item.querySelector("[data-media-thumb]");
    expect(tile).not.toBeNull();
    expect(tile!.className).toMatch(/size-12/);
    expect(tile!.parentElement).toHaveAttribute("aria-hidden", "true");
    expect(within(item).queryByRole("img")).toBeNull();
    expect(tile!.querySelector("svg.lucide-play")).not.toBeNull();
    expect(within(item).getByText("Transcribed").closest("[data-family]")).toHaveAttribute("data-family", "waiting");
    const other = screen.getByRole("listitem", { name: /Talk\.mp4/ });
    expect(within(other).getByText("Ready to transcribe").closest("[data-family]")).toHaveAttribute("data-family", "act");
    expect(within(item).getByRole("link", { name: "Open" })).toHaveClass("bg-ink");
    expect(within(item).getByRole("button", { name: /Delete/ }).querySelector("svg.lucide-trash-2")).not.toBeNull();
  });

  it("links each Campaign its clips are in, with 'and 2 more' past the list (s28)", async () => {
    const api = fakeApi({
      list: vi.fn(async () => ({
        items: [
          recording({
            campaigns: [
              { id: "camp-1", title: "Spring launch" },
              { id: "camp-2", title: "Pricing week" },
              { id: "camp-3", title: "" },
            ],
            campaign_count: 5,
          }),
          recording({ id: "r2", file_name: "Talk.mp4", campaigns: [{ id: "camp-9", title: "Autumn" }], campaign_count: 1 }),
          recording({ id: "r3", file_name: "Unused.mp4", campaigns: [], campaign_count: 0 }),
        ],
      })),
    });
    wrap(<ClipsLibrary {...props} api={api} />);
    const item = await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    const spring = within(item).getByRole("link", { name: "In a Campaign: Spring launch" });
    expect(spring).toHaveAttribute("href", "/campaigns/camp-1");
    expect(within(item).getByRole("link", { name: "In a Campaign: Pricing week" })).toHaveAttribute("href", "/campaigns/camp-2");
    expect(within(item).getByRole("link", { name: "In a Campaign: Untitled Campaign" })).toHaveAttribute(
      "href",
      "/campaigns/camp-3",
    );
    expect(within(item).getByText("and 2 more")).toBeTruthy();
    const talk = screen.getByRole("listitem", { name: /Talk\.mp4/ });
    expect(within(talk).getByRole("link", { name: "In a Campaign: Autumn" })).toBeTruthy();
    expect(within(talk).queryByText(/more/)).toBeNull();
    const unused = screen.getByRole("listitem", { name: /Unused\.mp4/ });
    expect(within(unused).queryByRole("link", { name: /In a Campaign/ })).toBeNull();
    expect(document.body.textContent).not.toMatch(BANNED);
  });

  it("from Create (?open=1) focuses the open-recording control without opening the picker, then drops the parameter", async () => {
    replace.mockClear();
    const clicks = vi.spyOn(HTMLInputElement.prototype, "click");
    try {
      wrap(<ClipsLibrary {...props} api={fakeApi()} focusOpenRecording />);
      // The capability gate shows the control after its check resolves.
      const input = await screen.findByLabelText("Choose a video file");
      await waitFor(() => expect(document.activeElement).toBe(input));
      expect(clicks).not.toHaveBeenCalled();
      expect(replace).toHaveBeenCalledTimes(1);
      expect(replace).toHaveBeenCalledWith("/clients/c1/clips", { scroll: false });
    } finally {
      clicks.mockRestore();
    }
  });

  it("from Create focuses the first enabled control when the file picker is not available", async () => {
    mockFileInputEnabled = false;
    try {
      wrap(<ClipsLibrary {...props} api={fakeApi()} focusOpenRecording />);
      const plan = await screen.findByRole("link", { name: "See plans" });
      await waitFor(() => expect(document.activeElement).toBe(plan));
    } finally {
      mockFileInputEnabled = true;
    }
  });

  describe("from Create, paths", () => {
    afterEach(() => {
      resetNavigationFocus();
      vi.useRealTimers();
    });

    /** A capability check the test finishes by hand. */
    function pendingDetect() {
      let resolve: (value: typeof full) => void = () => {};
      const detect = () => new Promise<typeof full>((r) => (resolve = r));
      return { detect, finish: (value = full) => resolve(value) };
    }

    function Host({ open, detect }: { open: boolean; detect: () => Promise<typeof full> }) {
      return (
        <>
          <input aria-label="Other field" />
          <ClipsLibrary {...props} detect={detect} api={fakeApi()} focusOpenRecording={open} />
        </>
      );
    }

    it("keeps focus on the control when the arrival's navigation mark comes, before or after it shows", async () => {
      replace.mockClear();
      const gate = pendingDetect();
      wrap(<Host open detect={gate.detect} />);
      // AppShell marks the navigation after the page mounts (its effect runs last).
      act(() => markClientNavigation(window.location.pathname));
      const h1 = screen.getByRole("heading", { level: 1, name: "Clips" });
      expect(document.activeElement).not.toBe(h1);
      await act(async () => gate.finish());
      const input = await screen.findByLabelText("Choose a video file");
      await waitFor(() => expect(document.activeElement).toBe(input));
      act(() => markClientNavigation(window.location.pathname));
      expect(document.activeElement).toBe(input);
      expect(replace).toHaveBeenCalledTimes(1);
    });

    it("leaves focus where the user put it when they act first, and still drops the parameter", async () => {
      replace.mockClear();
      const gate = pendingDetect();
      wrap(<Host open detect={gate.detect} />);
      const other = screen.getByLabelText("Other field");
      act(() => other.focus());
      expect(replace).toHaveBeenCalledWith("/clients/c1/clips", { scroll: false });
      await act(async () => gate.finish());
      await screen.findByLabelText("Choose a video file");
      expect(document.activeElement).toBe(other);
      expect(replace).toHaveBeenCalledTimes(1);
    });

    it("aborts on a key press outside the area", async () => {
      replace.mockClear();
      const gate = pendingDetect();
      wrap(<Host open detect={gate.detect} />);
      fireEvent.keyDown(document.body, { key: "a" });
      expect(replace).toHaveBeenCalledTimes(1);
      await act(async () => gate.finish());
      await screen.findByLabelText("Choose a video file");
      expect(document.activeElement).toBe(document.body);
    });

    it("focuses the area and drops the parameter when the control never shows", () => {
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
      replace.mockClear();
      const gate = pendingDetect();
      wrap(<Host open detect={gate.detect} />);
      expect(replace).not.toHaveBeenCalled();
      act(() => {
        vi.advanceTimersByTime(5000);
      });
      const area = screen.getByText("Checking this browser for video editing support.").closest("[tabindex='-1']");
      expect(document.activeElement).toBe(area);
      expect(replace).toHaveBeenCalledWith("/clients/c1/clips", { scroll: false });
    });

    it("focuses the control again when Create is chosen again on the same page", async () => {
      replace.mockClear();
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const detect = async () => full;
      const view = render(
        <QueryClientProvider client={client}>
          <Host open detect={detect} />
        </QueryClientProvider>
      );
      const input = await screen.findByLabelText("Choose a video file");
      await waitFor(() => expect(document.activeElement).toBe(input));
      // The parameter is dropped: the page renders without it.
      view.rerender(
        <QueryClientProvider client={client}>
          <Host open={false} detect={detect} />
        </QueryClientProvider>
      );
      act(() => input.blur());
      view.rerender(
        <QueryClientProvider client={client}>
          <Host open detect={detect} />
        </QueryClientProvider>
      );
      await waitFor(() => expect(document.activeElement).toBe(input));
      expect(replace).toHaveBeenCalledTimes(2);
    });
  });

  it("does not move focus without ?open=1", async () => {
    replace.mockClear();
    wrap(<ClipsLibrary {...props} api={fakeApi()} />);
    await screen.findByLabelText("Choose a video file");
    expect(document.activeElement).toBe(document.body);
    expect(replace).not.toHaveBeenCalled();
  });

  it("moves focus to the first enabled control when the file picker is not available", async () => {
    mockFileInputEnabled = false;
    try {
      wrap(<ClipsLibrary {...props} api={fakeApi({ list: vi.fn(async () => ({ items: [] })) })} />);
      await screen.findByRole("heading", { level: 3, name: "No recordings yet." });
      fireEvent.click(screen.getByRole("button", { name: "Open a recording" }));
      expect(document.activeElement).toBe(screen.getByRole("link", { name: "See plans" }));
    } finally {
      mockFileInputEnabled = true;
    }
  });

  it("shows the empty state and the error state with a retry", async () => {
    const { unmount } = wrap(<ClipsLibrary {...props} api={fakeApi({ list: vi.fn(async () => ({ items: [] })) })} />);
    const emptyHeading = await screen.findByRole("heading", { level: 3, name: "No recordings yet." });
    // The h3 sits inside the "Recordings" section, under its h2.
    const recordings = screen.getByRole("heading", { level: 2, name: "Recordings" });
    expect(recordings.compareDocumentPosition(emptyHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("Open a long video to find clips in it.")).toBeTruthy();
    // "Open a recording" opens the file picker above the list, not the plan link before it.
    const input = screen.getByLabelText("Choose a video file") as HTMLInputElement;
    const pick = vi.spyOn(input, "click");
    fireEvent.click(screen.getByRole("button", { name: "Open a recording" }));
    expect(pick).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(input);
    unmount();
    const list = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ items: [recording()] });
    wrap(<ClipsLibrary {...props} api={fakeApi({ list })} />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/could not be loaded/);
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("listitem", { name: /Episode 12 pricing/ })).toBeTruthy();
  });

  it("deletes only after confirmation, and Keep it or Escape cancels", async () => {
    vi.mocked(forgetFileHandle).mockClear();
    const api = fakeApi();
    setSessionFile("r1", new File(["a"], "a.mp4"));
    wrap(<ClipsLibrary {...props} api={api} />);
    const item = await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    fireEvent.click(within(item).getByRole("button", { name: /Delete/ }));
    expect(within(item).getByText(/cannot be undone/)).toBeTruthy();
    fireEvent.click(within(item).getByRole("button", { name: "Keep it" }));
    expect(api.remove).not.toHaveBeenCalled();
    expect(forgetFileHandle).not.toHaveBeenCalled();
    fireEvent.click(within(item).getByRole("button", { name: /Delete/ }));
    fireEvent.keyDown(within(item).getByRole("button", { name: "Keep it" }), { key: "Escape" });
    expect(within(item).queryByText(/cannot be undone/)).toBeNull();
    fireEvent.click(within(item).getByRole("button", { name: /Delete/ }));
    (api.list as ReturnType<typeof vi.fn>).mockResolvedValue({ items: [] });
    fireEvent.click(within(item).getByRole("button", { name: "Delete recording" }));
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith("c1", "r1"));
    expect(await screen.findByText("No recordings yet.")).toBeTruthy();
    expect(getSessionFile("r1")).toBeNull();
    // The remembered file handle goes with the recording.
    expect(forgetFileHandle).toHaveBeenCalledWith("r1");
    // Focus stays in the list and the deletion is announced.
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Recordings" }));
    expect(screen.getByText("Episode 12 pricing.mp4 deleted.")).toBeTruthy();
  });

  it("treats a recording already deleted elsewhere as deleted, and keeps the list on a failed refresh", async () => {
    const api = fakeApi({ remove: vi.fn().mockRejectedValue(new APIError("gone", "NOT_FOUND", 404)) });
    wrap(<ClipsLibrary {...props} api={api} />);
    const item = await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    fireEvent.click(within(item).getByRole("button", { name: /Delete/ }));
    (api.list as ReturnType<typeof vi.fn>).mockRejectedValue(new Error("offline"));
    fireEvent.click(within(item).getByRole("button", { name: "Delete recording" }));
    expect(await screen.findByText("No recordings yet.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the opened file in memory and goes to the recording page", async () => {
    wrap(<ClipsLibrary {...props} api={fakeApi()} />);
    await screen.findByText("open recording");
    const f = new File(["v"], "talk.mp4");
    act(() => opened!({ recording: recording({ id: "r2" }) }, f));
    expect(getSessionFile("r2")).toBe(f);
    expect(push).toHaveBeenCalledWith("/clients/c1/clips/r2");
  });

  it("keeps the list readable on a phone and shows the capability message instead of opening a file", async () => {
    wrap(<ClipsLibrary {...props} detect={async () => phone} api={fakeApi()} />);
    expect(await screen.findByRole("listitem", { name: /Episode 12 pricing/ })).toBeTruthy();
    expect(await screen.findByText(PHONE_MESSAGE, { exact: false })).toBeTruthy();
    expect(screen.queryByText("open recording")).toBeNull();
  });
});

describe("RecordingPage", () => {
  // Step 2's suggestion status reads a fake (a run already made).
  const suggestionsApi = {
    startSuggestions: vi.fn(),
    suggestionStatus: vi.fn(async () => ({
      recording_id: "r1", transcript_available: true, suggestions_available: true, job_id: "j", job_status: "complete" as const,
      windows_done: 1, windows_total: 1, suggested_count: 0, failure_code: null, failure_message: null, runs_used: 1, runs_limit: 10,
    })),
    listClips: vi.fn(),
    getClip: vi.fn(),
  };
  const props = { clientId: "c1", recordingId: "r1", detect: async () => full, usageApi, retries: 0, suggestionsApi };

  it("asks to prepare the sound first and resumes it through OpenRecording", async () => {
    const api = fakeApi({ get: vi.fn(async () => recording({ status: "audio_uploading" })) });
    wrap(<RecordingPage {...props} api={api} />);
    expect(await screen.findByRole("heading", { level: 2, name: "Prepare the sound" })).toBeTruthy();
    expect(screen.getByRole("listitem", { current: "step" }).textContent).toMatch(/Step 1: Prepare/);
    await screen.findByText("open recording");
    const f = new File(["v"], "Episode 12 pricing.mp4");
    (api.get as ReturnType<typeof vi.fn>).mockResolvedValue(recording({ status: "audio_ready" }));
    act(() => opened!({ recording: recording({ status: "audio_ready" }) }, f));
    expect(getSessionFile("r1")).toBe(f);
    expect(await screen.findByRole("heading", { level: 2, name: "Transcribe and find clips" })).toBeTruthy();
    expect(screen.getByText("transcription status")).toBeTruthy();
  });

  it("moves to the studio once transcribed, with the file from this tab", async () => {
    const api = fakeApi({ get: vi.fn(async () => recording({ status: "transcribing" })) });
    const f = new File(["v"], "Episode 12 pricing.mp4");
    setSessionFile("r1", f);
    wrap(<RecordingPage {...props} api={api} />);
    await screen.findByText("transcription status");
    (api.get as ReturnType<typeof vi.fn>).mockResolvedValue(recording());
    act(() => transcribed!());
    expect(await screen.findByTestId("studio")).toBeTruthy();
    expect(screen.getByTestId("studio").textContent).toMatch(/studio file: Episode 12 pricing.mp4/);
    // The step waits for the clips (no flicker), then shows Pick clips.
    expect(screen.getByRole("heading", { level: 2, name: "Clips" })).toBeTruthy();
    const report = workspaceProps[workspaceProps.length - 1].onReviewChange as (s: { clipCount: number; selected: null }) => void;
    act(() => report({ clipCount: 2, selected: null }));
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Pick clips" })),
    );
    const last = workspaceProps[workspaceProps.length - 1];
    expect(last.support).toEqual(full);
    fireEvent.click(screen.getByRole("button", { name: "pick file" }));
    expect(getSessionFile("r1")?.name).toBe("picked.mp4");
  });

  it("without a file in this tab the studio asks for it", async () => {
    wrap(<RecordingPage {...props} api={fakeApi()} />);
    expect((await screen.findByTestId("studio")).textContent).toMatch(/studio file: none/);
  });

  it("on a phone shows the capability message and the read-only transcript", async () => {
    wrap(<RecordingPage {...props} detect={async () => phone} api={fakeApi()} />);
    expect(await screen.findByText(PHONE_MESSAGE, { exact: false })).toBeTruthy();
    expect(screen.getByText("read-only transcript")).toBeTruthy();
    expect(screen.queryByTestId("studio")).toBeNull();
  });

  it("says plainly when the recording is missing or cannot be loaded", async () => {
    const malformed = fakeApi({ get: vi.fn().mockRejectedValue(new APIError("bad", "VALIDATION_ERROR", 422)) });
    const first = wrap(<RecordingPage {...props} retries={2} api={malformed} />);
    expect(await screen.findByRole("heading", { name: "This recording was not found" })).toBeTruthy();
    expect(malformed.get).toHaveBeenCalledTimes(1);
    first.unmount();
    const missing = fakeApi({ get: vi.fn().mockRejectedValue(new APIError("nf", "NOT_FOUND", 404)) });
    const { unmount } = wrap(<RecordingPage {...props} api={missing} />);
    expect(await screen.findByRole("heading", { name: "This recording was not found" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to Clips" }).getAttribute("href")).toBe("/clients/c1/clips");
    unmount();
    const offline = fakeApi({ get: vi.fn().mockRejectedValueOnce(new Error("x")).mockResolvedValue(recording()) });
    wrap(<RecordingPage {...props} api={offline} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("studio")).toBeTruthy();
  });

  it("names the tab after the recording", async () => {
    wrap(<RecordingPage {...props} api={fakeApi()} />);
    await screen.findByTestId("studio");
    expect(document.title).toBe("Episode 12 pricing.mp4 | PersonnaPress");
  });

  it("a different file opened from the page goes to its own recording", async () => {
    wrap(<RecordingPage {...props} api={fakeApi({ get: vi.fn(async () => recording({ status: "created" })) })} />);
    await screen.findByText("open recording");
    act(() => opened!({ recording: recording({ id: "r2" }) }, new File(["v"], "other.mp4")));
    expect(push).toHaveBeenCalledWith("/clients/c1/clips/r2");
  });
});
