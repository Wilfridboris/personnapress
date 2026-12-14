/** s41: the six steps of a recording page, one emphasised next action, and the chained step 2. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { Clip, ClipsApi, SuggestionStatus } from "@/lib/clipping/clipsApi";
import { currentStudioStep, keepChosenStep } from "@/lib/clipping/library";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";
import type { TranscriptionApi, TranscriptionStatus } from "@/lib/clipping/transcriptionApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import type { ClipStudioWorkspaceProps } from "@/components/clipping/ClipStudioWorkspace";

vi.mock("next/navigation", () => ({
  usePathname: () => "/clients/c1/clips/r1",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));
// The workspace has its own tests; here it reports what the page needs and shows the step it gets.
let workspace: ClipStudioWorkspaceProps | null = null;
vi.mock("@/components/clipping/ClipStudioWorkspace", () => ({
  ClipStudioWorkspace: (props: ClipStudioWorkspaceProps) => {
    workspace = props;
    return <p data-testid="studio">workspace step {props.step}</p>;
  },
}));
vi.mock("@/components/clipping/OpenRecording", () => ({ OpenRecording: () => <p>open recording</p> }));
vi.mock("@/components/clipping/TranscriptView", () => ({ TranscriptView: () => <p>transcript</p> }));

import { RecordingPage } from "@/components/clipping/library/RecordingPage";

function recording(over: Partial<SourceRecording> = {}): SourceRecording {
  return {
    id: "r1",
    client_id: "c1",
    file_name: "Episode 12.mp4",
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
    ...over,
  };
}

function recordingsApi(get: RecordingsApi["get"]): RecordingsApi {
  return { get, list: vi.fn(async () => ({ items: [] })) } as unknown as RecordingsApi;
}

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
    runs_used: 1,
    runs_limit: 10,
    ...over,
  };
}

function suggestionsApi(status: () => SuggestionStatus, start = vi.fn(async () => suggestion({ job_status: "pending" }))) {
  return {
    startSuggestions: start,
    suggestionStatus: vi.fn(async () => status()),
    listClips: vi.fn(),
    getClip: vi.fn(),
  } as unknown as ClipsApi;
}

function transcription(over: Partial<TranscriptionStatus> = {}): TranscriptionStatus {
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
const usageApi = { usage: vi.fn(async () => { throw new Error("not used"); }) } as unknown as ClippingUsageApi;
const base = { clientId: "c1", recordingId: "r1", detect: async () => decideClippingSupport(CAPS), usageApi, retries: 0 };

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function currentStep(): string {
  return screen.getByRole("listitem", { current: "step" }).textContent ?? "";
}

/** Primary buttons the user can see (the hard shadow), outside hidden steps. */
function visiblePrimaries(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>(".shadow-brutal")).filter((el) => !el.closest("[hidden]"));
}

beforeEach(() => {
  workspace = null;
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/clients/c1/clips/r1");
});

describe("currentStudioStep", () => {
  it("follows the recording, the suggestion run, the clips and the selection", () => {
    const none = { suggestion: null, clipCount: null, selected: false };
    expect(currentStudioStep({ ...none, recordingStatus: "created" })).toBe(1);
    expect(currentStudioStep({ ...none, recordingStatus: "audio_expired" })).toBe(1);
    expect(currentStudioStep({ ...none, recordingStatus: "audio_ready" })).toBe(2);
    expect(currentStudioStep({ ...none, recordingStatus: "transcribing" })).toBe(2);
    const transcribed = { recordingStatus: "transcribed" };
    const run = { running: false, hasRun: true, failed: false };
    expect(currentStudioStep({ ...transcribed, suggestion: { ...run, hasRun: false }, clipCount: 0, selected: false })).toBe(2);
    expect(currentStudioStep({ ...transcribed, suggestion: { ...run, running: true }, clipCount: 4, selected: true })).toBe(2);
    expect(currentStudioStep({ ...transcribed, suggestion: { ...run, failed: true }, clipCount: 0, selected: false })).toBe(2);
    expect(currentStudioStep({ ...transcribed, suggestion: run, clipCount: 0, selected: false })).toBe(3);
    expect(currentStudioStep({ ...transcribed, suggestion: run, clipCount: 3, selected: false })).toBe(3);
    expect(currentStudioStep({ ...transcribed, suggestion: run, clipCount: 3, selected: true })).toBe(4);
  });
});

describe("keepChosenStep", () => {
  it("drops a chosen step only when the automatic step moves forward past it", () => {
    expect(keepChosenStep(null, 3, 4)).toBeNull();
    expect(keepChosenStep(5, 3, 4)).toBe(5); // a clip picked on Export
    expect(keepChosenStep(6, 2, 3)).toBe(6); // Find clips again finished
    expect(keepChosenStep(2, 2, 3)).toBeNull(); // the run chosen in step 2 finished
    expect(keepChosenStep(1, 2, 3)).toBe(1); // already behind: a look back stays
    expect(keepChosenStep(5, 4, null)).toBe(5);
  });
});

describe("RecordingPage steps", () => {
  it("lists six steps, shows the recording badge, and on a transcribed recording with clips makes Pick clips current", async () => {
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => suggestion())}
      />,
    );
    const steps = await screen.findByRole("list", { name: "Steps" });
    // Kit 2.5 recording badge in the header; the H1 stays the file name.
    expect(screen.getByRole("heading", { level: 1, name: "Episode 12.mp4" })).toBeTruthy();
    expect(screen.getByText("Transcribed")).toBeTruthy();
    await screen.findByTestId("studio");
    // Until the clips are known no step is current, so the page never jumps from 3 to 2.
    expect(screen.queryByRole("listitem", { current: "step" })).toBeNull();
    expect(screen.getByText("Loading the clips.")).toBeTruthy();
    act(() => workspace!.onReviewChange!({ clipCount: 3, selected: null }));
    expect(currentStep()).toMatch(/Pick clips/);
    const names = [
      "Step 1: Prepare, done",
      "Step 2: Transcribe and find clips, done",
      "Step 3: Pick clips",
      "Step 4: Edit",
      "Step 5: Export",
      "Step 6: Post",
    ];
    const buttons = within(steps).getAllByRole("button");
    expect(buttons.map((_, i) => within(steps).getByRole("button", { name: names[i] }))).toEqual(buttons);

    expect(screen.getByRole("heading", { level: 2, name: "Pick clips" })).toBeTruthy();
    expect(screen.getByTestId("studio").textContent).toBe("workspace step 3");
    // Step 2's "Find clips again" is not emphasised, and it is hidden anyway.
    expect(visiblePrimaries()).toHaveLength(0);

    // A clip chosen in the workspace: Edit is current.
    act(() => workspace!.onReviewChange!({ clipCount: 3, selected: { id: "k1", export_state: null } as Clip }));
    expect(currentStep()).toMatch(/Edit/);
    expect(screen.getByTestId("studio").textContent).toBe("workspace step 4");
    // Next: Export from the workspace moves to step 5, focus staying where it is.
    act(() => workspace!.onStepChange!(5));
    expect(currentStep()).toMatch(/Export/);
    // Picking another clip on Export keeps Export.
    act(() => workspace!.onReviewChange!({ clipCount: 3, selected: { id: "k2", export_state: null } as Clip }));
    expect(currentStep()).toMatch(/Export/);
    // The chosen clip is in the address, so a reload returns to it.
    expect(window.location.search).toBe("?clip=k2");
    act(() => workspace!.onStepChange!(6));
    act(() => workspace!.onReviewChange!({ clipCount: 3, selected: { id: "k1", export_state: null } as Clip }));
    expect(currentStep()).toMatch(/Post/);
    // Any step can be chosen from the list; focus goes to its heading.
    fireEvent.click(screen.getByRole("button", { name: /Step 3: Pick clips/ }));
    expect(currentStep()).toMatch(/Pick clips/);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Pick clips" })));
  });

  it("on a phone, a transcribed recording shows why the editor is missing and the transcript, not Loading the clips", async () => {
    // Batch 15 browser pass: without the editor no workspace reports the clip
    // count, so the step must not wait for it.
    wrap(
      <RecordingPage
        {...base}
        detect={async () => decideClippingSupport({ ...CAPS, mobile: true })}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => suggestion({ job_status: "failed", suggested_count: 0, failure_code: "no_valid_candidates" }))}
      />,
    );
    const message = await screen.findByText(/The clip editor works on a computer, not on a phone or tablet/);
    await waitFor(() => expect(screen.queryByText("Loading the clips.")).toBeNull());
    expect(currentStep()).toMatch(/Pick clips/);
    expect(message.closest("[hidden]")).toBeNull();
    expect(screen.getByText("transcript").closest("[hidden]")).toBeNull();
    expect(screen.queryByTestId("studio")).toBeNull();
  });

  it("Post is visible from the start, and before a transcript points at the step actually needed", async () => {
    const get = vi.fn(async () => recording({ status: "created" }));
    const { unmount } = wrap(<RecordingPage {...base} api={recordingsApi(get)} />);
    await screen.findByText("open recording");
    expect(currentStep()).toMatch(/Prepare/);
    fireEvent.click(screen.getByRole("button", { name: /Step 6: Post/ }));
    expect(screen.getByRole("heading", { level: 2, name: "Post the clip" })).toBeTruthy();
    expect(screen.getByText("Prepare the sound in step 1 first. Clips come from its transcript.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Go to Export" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Go to Prepare" }));
    expect(currentStep()).toMatch(/Prepare/);
    unmount();

    wrap(<RecordingPage {...base} api={recordingsApi(vi.fn(async () => recording({ status: "audio_ready" })))} />);
    await screen.findByRole("heading", { level: 2, name: "Transcribe and find clips" });
    fireEvent.click(screen.getByRole("button", { name: /Step 5: Export/ }));
    expect(screen.getByText("Transcribe the recording first. Clips are found in step 2.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Go to Transcribe and find clips" }));
    expect(currentStep()).toMatch(/Transcribe and find clips/);
  });

  it("one button transcribes, then finds clips by itself when the transcript is ready", async () => {
    let current = recording({ status: "audio_ready" });
    const api = recordingsApi(vi.fn(async () => current));
    let transcriptionState = transcription();
    const transcriptionApi: TranscriptionApi = {
      start: vi.fn(async () => (transcriptionState = transcription({ recording_status: "transcribing", job_status: "pending" }))),
      status: vi.fn(async () => transcriptionState),
      transcript: vi.fn(),
    };
    const start = vi.fn(async () => suggestion({ job_status: "pending", windows_total: 3, windows_done: 0 }));
    const suggestions = suggestionsApi(() => suggestion({ job_id: null, job_status: null, suggested_count: 0 }), start);
    wrap(
      <RecordingPage
        {...base}
        api={api}
        transcriptionApi={transcriptionApi}
        transcriptionPollMs={20}
        suggestionsApi={suggestions}
        suggestionPollMs={10_000}
      />,
    );
    const button = await screen.findByRole("button", { name: "Transcribe and find clips" });
    expect(currentStep()).toMatch(/Transcribe and find clips/);
    // The page's one emphasised action.
    expect(visiblePrimaries()).toEqual([button]);
    fireEvent.click(button);
    await waitFor(() => expect(transcriptionApi.start).toHaveBeenCalledTimes(1));
    // Transcription ends: the recording is transcribed and the first run starts by itself.
    current = recording({ status: "transcribed" });
    transcriptionState = transcription({ recording_status: "transcribed", transcript_available: true, word_count: 9 });
    await waitFor(() => expect(start).toHaveBeenCalledTimes(1), { timeout: 3000 });
    await screen.findByText(/Finding clips/);
    expect(currentStep()).toMatch(/Transcribe and find clips/);
    expect(start).toHaveBeenCalledTimes(1);
  });

  it("does not find clips by itself when the allowance is used up, and shows the refusal line", async () => {
    let current = recording({ status: "audio_ready" });
    let transcriptionState = transcription();
    const transcriptionApi: TranscriptionApi = {
      start: vi.fn(async () => (transcriptionState = transcription({ recording_status: "transcribing", job_status: "pending" }))),
      status: vi.fn(async () => transcriptionState),
      transcript: vi.fn(),
    };
    const start = vi.fn();
    const suggestions = suggestionsApi(
      () => suggestion({ job_id: null, job_status: null, runs_used: 5, runs_limit: 5 }),
      start,
    );
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => current))}
        transcriptionApi={transcriptionApi}
        transcriptionPollMs={20}
        suggestionsApi={suggestions}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Transcribe and find clips" }));
    current = recording({ status: "transcribed" });
    transcriptionState = transcription({ recording_status: "transcribed", transcript_available: true });
    await screen.findByTestId("studio", undefined, { timeout: 3000 });
    // No clips yet: the page stays on step 2, where the refusal shows.
    act(() => workspace!.onReviewChange!({ clipCount: 0, selected: null }));
    await screen.findByText("You have used all 5 clip suggestion runs on your plan this month.", undefined, { timeout: 3000 });
    expect(screen.getByRole("link", { name: "See plans" })).toBeTruthy();
    expect(start).not.toHaveBeenCalled();
  });

  it("a transcribed recording with no run yet stays on step 2 with Find clips as the one primary action", async () => {
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => suggestion({ job_id: null, job_status: null, suggested_count: 0 }))}
      />,
    );
    await screen.findByTestId("studio");
    act(() => workspace!.onReviewChange!({ clipCount: 0, selected: null }));
    const find = await screen.findByRole("button", { name: "Find clips" });
    expect(currentStep()).toMatch(/Transcribe and find clips/);
    expect(visiblePrimaries()).toEqual([find]);
  });

  it("a reload keeps the chosen clip from the address and the chain of Transcribe and find clips", async () => {
    window.history.replaceState(null, "", "/clients/c1/clips/r1?clip=k7");
    window.sessionStorage.setItem("personnapress.clipChain.r1", "1");
    const start = vi.fn(async () => suggestion({ job_status: "pending", windows_total: 3, windows_done: 0 }));
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => suggestion({ job_id: null, job_status: null, suggested_count: 0 }), start)}
        suggestionPollMs={10_000}
      />,
    );
    await screen.findByTestId("studio");
    expect(workspace!.initialClipId).toBe("k7");
    // The chain survives the reload: the first run starts by itself, once, and the chain is cleared.
    await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    expect(window.sessionStorage.getItem("personnapress.clipChain.r1")).toBeNull();
  });

  it("a Find clips again run that finishes does not pull the user back from Post", async () => {
    let status = suggestion({ job_status: "in_progress", windows_total: 2, windows_done: 1 });
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => status)}
        suggestionPollMs={20}
      />,
    );
    await screen.findByTestId("studio");
    act(() => workspace!.onReviewChange!({ clipCount: 2, selected: { id: "k1", export_state: null } as Clip }));
    expect(currentStep()).toMatch(/Transcribe and find clips/);
    fireEvent.click(screen.getByRole("button", { name: /Step 6: Post/ }));
    status = suggestion();
    await waitFor(() => expect(workspace!.clipsReloadKey).toBe(1));
    expect(currentStep()).toMatch(/Post/);
  });

  it("a finished run reloads the workspace's clips", async () => {
    let status = suggestion({ job_status: "in_progress", windows_total: 2, windows_done: 1 });
    wrap(
      <RecordingPage
        {...base}
        api={recordingsApi(vi.fn(async () => recording()))}
        suggestionsApi={suggestionsApi(() => status)}
        suggestionPollMs={20}
      />,
    );
    await screen.findByTestId("studio");
    await screen.findByText(/Finding clips/);
    expect(workspace!.clipsReloadKey).toBe(0);
    status = suggestion();
    await waitFor(() => expect(workspace!.clipsReloadKey).toBe(1));
  });
});
