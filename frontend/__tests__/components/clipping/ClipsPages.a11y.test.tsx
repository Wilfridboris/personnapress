/**
 * Batch 15 (s43): WCAG 2.2 AA axe check of the Clips area. The library (loaded,
 * empty, error) and the recording page at steps 1 to 4, with the real step
 * components and studio workspace; only the network and media APIs are fakes.
 * Lives here, not under __tests__/a11y, because nothing outside the Clips area
 * may name the clipping folders (boundary test).
 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { expectNoSeriousViolations } from "../../a11y/axe";
import { A11Y_TIMEOUT } from "../../a11y/timeouts";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { Clip, ClipReviewApi, ClipsApi, PauseCleanupApi, SuggestionStatus } from "@/lib/clipping/clipsApi";
import type { FileHandleStore } from "@/lib/clipping/fileHandles";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";
import type { TranscriptionApi, TranscriptionStatus, TranscriptWord } from "@/lib/clipping/transcriptionApi";
import type { ClippingUsage, ClippingUsageApi } from "@/lib/clipping/usageApi";
import { clearSessionFile, setSessionFile } from "@/lib/clipping/sessionFiles";
import { useUIStore } from "@/lib/stores/useUIStore";

vi.mock("next/navigation", () => ({
  usePathname: () => "/clients/c1/clips",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});


import { ClipsLibrary } from "@/components/clipping/library/ClipsLibrary";
import { RecordingPage } from "@/components/clipping/library/RecordingPage";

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
    fingerprint: "v1:1:good",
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
    campaigns: [{ id: "camp-1", title: "Spring launch" }],
    campaign_count: 1,
    ...over,
  };
}

function recordingsApi(over: Partial<RecordingsApi> = {}): RecordingsApi {
  return {
    getLimits: vi.fn(),
    list: vi.fn(async () => ({ items: [recording(), recording({ id: "r2", file_name: "Talk.mp4", status: "audio_ready" })] })),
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
  transcription: { limit_seconds: 36000, used_seconds: 1200, reserved_seconds: 0, remaining_seconds: 34800 },
  suggestions: { limit_runs: 20, used_runs: 2, remaining_runs: 18 },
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
const detect = async () => decideClippingSupport(CAPS);

const WORDS: TranscriptWord[] = Array.from({ length: 120 }, (_, k) => ({
  i: k,
  start: k * 0.5,
  end: k * 0.5 + 0.4,
  text: `word${k}`,
  raw: `word${k}`,
}));

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "high",
    recording_id: "r1",
    status: "suggested",
    origin: "suggested",
    start_seconds: 10,
    end_seconds: 30.4,
    duration_seconds: 20.4,
    effective_duration_seconds: 20.4,
    removed_seconds: 0,
    title: "High score",
    hook: "Listen to this",
    score: 95,
    reason: "It stands alone.",
    keep_segments: null,
    pause_threshold: null,
    crop: null,
    captions: null,
    export_state: null,
    export_stale: false,
    export: null,
    video_media_item_id: null,
    campaign_id: null,
    created_at: "2026-11-30T12:00:00Z",
    updated_at: "2026-11-30T12:00:00Z",
    ...over,
  };
}

const CLIPS = [
  clip(),
  clip({ id: "low", title: "Low score", score: 40, start_seconds: 30, end_seconds: 50.4 }),
  clip({ id: "man", title: "Mine", score: null, origin: "manual", status: "accepted", reason: null }),
];

function suggestion(over: Partial<SuggestionStatus> = {}): SuggestionStatus {
  return {
    recording_id: "r1",
    transcript_available: true,
    suggestions_available: true,
    job_id: "j1",
    job_status: "complete",
    windows_done: 1,
    windows_total: 1,
    suggested_count: 3,
    failure_code: null,
    failure_message: null,
    runs_used: 2,
    runs_limit: 20,
    ...over,
  };
}

function transcriptionStatus(over: Partial<TranscriptionStatus> = {}): TranscriptionStatus {
  return {
    recording_id: "r1",
    recording_status: "audio_ready",
    job_id: null,
    job_status: null,
    parts_done: 0,
    parts_total: 1,
    failure_code: null,
    failure_message: null,
    transcript_available: false,
    word_count: null,
    language: null,
    ...over,
  };
}

function transcriptionApi(status: TranscriptionStatus = transcriptionStatus()): TranscriptionApi {
  return {
    start: vi.fn(async () => status),
    status: vi.fn(async () => status),
    transcript: vi.fn(async (_c, _r, q) => {
      const offset = q?.offset ?? 0;
      return {
        recording_id: "r1",
        provider: "openai",
        model: "whisper-1",
        language: "en",
        duration_seconds: 60,
        word_count: WORDS.length,
        offset,
        next_offset: null,
        words: WORDS.slice(offset),
        segments: [],
      };
    }),
  };
}

function clipsApi(status: SuggestionStatus = suggestion()): ClipsApi {
  return {
    startSuggestions: vi.fn(async () => status),
    suggestionStatus: vi.fn(async () => status),
    listClips: vi.fn(async () => ({ recording_id: "r1", clips: CLIPS })),
    getClip: vi.fn(),
  };
}

const reviewApi: ClipReviewApi = {
  accept: vi.fn(async (_c, _r, id) => ({ ...CLIPS.find((c) => c.id === id)!, status: "accepted" as const })),
  discard: vi.fn(async (_c, _r, id) => ({ ...CLIPS.find((c) => c.id === id)!, status: "discarded" as const })),
  restore: vi.fn(async (_c, _r, id) => ({ ...CLIPS.find((c) => c.id === id)!, status: "accepted" as const })),
  trim: vi.fn(),
  updateText: vi.fn(),
  createClip: vi.fn(),
};
const cleanupApi: PauseCleanupApi = { enablePauseCleanup: vi.fn(), disablePauseCleanup: vi.fn() };
const NO_HANDLES: FileHandleStore = {
  canRemember: () => false,
  get: vi.fn(async () => null),
  remember: vi.fn(async () => undefined),
  forget: vi.fn(async () => undefined),
  reopen: vi.fn(async () => ({ status: "none" as const })),
  pick: vi.fn(async () => ({ status: "unsupported" as const })),
};

function workspaceProps() {
  return {
    clipsApi: clipsApi(),
    reviewApi,
    cleanupApi,
    fileHandleStore: NO_HANDLES,
    fingerprint: async () => "v1:1:good",
    loadCaptionFonts: () => Promise.resolve(),
    loadCampaignTitle: async () => "Spring launch",
  };
}

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

const FILE = new File(["x"], "Episode 12 pricing.mp4", { type: "video/mp4" });

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:a11y");
  URL.revokeObjectURL = vi.fn();
  useUIStore.setState({ toasts: [] });
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/clients/c1/clips/r1");
});
afterEach(() => {
  clearSessionFile("r1");
});

describe("Clips library a11y", { timeout: A11Y_TIMEOUT }, () => {
  const props = { clientId: "c1", usageApi, detect, loadClient: async () => ({ name: "Acme" }) };

  it("has no serious violations with recordings", async () => {
    const { container } = wrap(<ClipsLibrary {...props} api={recordingsApi()} />);
    await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    await screen.findByText("Acme");
    await screen.findByLabelText(/Choose a video file/);
    await expectNoSeriousViolations(container);
  });

  it("has no serious violations when empty", async () => {
    const { container } = wrap(<ClipsLibrary {...props} api={recordingsApi({ list: vi.fn(async () => ({ items: [] })) })} />);
    await waitFor(() => expect(screen.queryByText("Loading recordings.")).toBeNull());
    await expectNoSeriousViolations(container);
  });

  it("has no serious violations when the list fails", async () => {
    const list = vi.fn(async () => {
      throw new Error("offline");
    });
    const { container } = wrap(<ClipsLibrary {...props} api={recordingsApi({ list })} />);
    await waitFor(() => expect(screen.queryByText("Loading recordings.")).toBeNull());
    await expectNoSeriousViolations(container);
  });

  it("has no serious violations with the inline delete confirmation open", async () => {
    const { container } = wrap(<ClipsLibrary {...props} api={recordingsApi()} />);
    await screen.findByRole("listitem", { name: /Episode 12 pricing/ });
    fireEvent.click(screen.getAllByRole("button", { name: /Delete/ })[0]);
    await screen.findByRole("button", { name: "Delete recording" });
    await expectNoSeriousViolations(container);
  });
});

describe("Recording page a11y", { timeout: A11Y_TIMEOUT }, () => {
  const base = { clientId: "c1", recordingId: "r1", detect, usageApi, retries: 0 };

  it("step 1, prepare the sound", async () => {
    const api = recordingsApi({ get: vi.fn(async () => recording({ status: "created" })) });
    const { container } = wrap(<RecordingPage {...base} api={api} />);
    await screen.findByRole("heading", { level: 2, name: "Prepare the sound" });
    await screen.findByLabelText(/Choose a video file/);
    await expectNoSeriousViolations(container);
  });

  it("step 2, transcribe and find clips", async () => {
    const api = recordingsApi({ get: vi.fn(async () => recording({ status: "audio_ready" })) });
    const { container } = wrap(<RecordingPage {...base} api={api} transcriptionApi={transcriptionApi()} />);
    await screen.findByRole("button", { name: "Transcribe and find clips" });
    await expectNoSeriousViolations(container);
  });

  it("step 2 while finding clips", async () => {
    const running = suggestion({ job_status: "in_progress", windows_total: 3, windows_done: 1 });
    const { container } = wrap(
      <RecordingPage
        {...base}
        api={recordingsApi()}
        transcriptionApi={transcriptionApi()}
        suggestionsApi={clipsApi(running)}
        suggestionPollMs={60_000}
        workspaceProps={{ ...workspaceProps(), clipsApi: clipsApi(running) }}
      />,
    );
    await screen.findByText(/Finding clips/);
    await expectNoSeriousViolations(container);
  });

  it("step 3, pick clips, with the file needed banner", async () => {
    const { container } = wrap(
      <RecordingPage {...base} api={recordingsApi()} transcriptionApi={transcriptionApi()} workspaceProps={workspaceProps()} />,
    );
    await screen.findByRole("list", { name: "Clips" });
    await screen.findByRole("heading", { level: 2, name: "Pick clips" });
    await screen.findByRole("listbox", { name: "Transcript words" });
    await expectNoSeriousViolations(container);
  });

  it("step 4, edit a clip with the file open", async () => {
    setSessionFile("r1", FILE);
    window.history.replaceState(null, "", "/clients/c1/clips/r1?clip=high");
    const { container } = wrap(
      <RecordingPage {...base} api={recordingsApi()} transcriptionApi={transcriptionApi()} workspaceProps={workspaceProps()} />,
    );
    await screen.findByRole("tablist", { name: "Edit the clip" });
    await screen.findByRole("heading", { level: 2, name: "Edit the clip" });
    await expectNoSeriousViolations(container);
    // Every edit tab, one at a time (hidden panels are skipped by axe).
    for (const name of ["Clean up", "Reframe", "Captions"]) {
      fireEvent.click(screen.getByRole("tab", { name }));
      await expectNoSeriousViolations(container);
    }
    // Steps 5 and 6 share the workspace: checked too while the clip is open.
    fireEvent.click(screen.getByRole("button", { name: /Step 5: Export/ }));
    await screen.findByRole("heading", { level: 2, name: "Export the clip" });
    await expectNoSeriousViolations(container);
    fireEvent.click(screen.getByRole("button", { name: /Step 6: Post/ }));
    await screen.findByRole("heading", { level: 2, name: "Post the clip" });
    await expectNoSeriousViolations(container);
  });
});
