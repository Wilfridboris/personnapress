import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { decideClippingSupport, type ClippingCapabilities } from "@/lib/clipping/capabilities";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import { markClientNavigation, resetNavigationFocus } from "@/lib/navigation-focus";

vi.mock("next/navigation", () => ({
  usePathname: () => "/clients/c1/clips/r1",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));
let libraryAvailable = true;
vi.mock("@/lib/routes", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/routes")>();
  return {
    ...actual,
    clipsLibraryHref: (clientId: string) => actual.clipsLibraryHref(clientId, libraryAvailable),
  };
});
// The studio and its steps have their own tests; this file is about the header.
vi.mock("@/components/clipping/ClipStudioWorkspace", () => ({ ClipStudioWorkspace: () => <p>studio</p> }));
vi.mock("@/components/clipping/TranscriptionStatus", () => ({ TranscriptionStatus: () => <p>transcription status</p> }));
vi.mock("@/components/clipping/TranscriptView", () => ({ TranscriptView: () => <p>read-only transcript</p> }));
vi.mock("@/components/clipping/OpenRecording", () => ({ OpenRecording: () => <p>open recording</p> }));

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

function fakeApi(get: RecordingsApi["get"]): RecordingsApi {
  return {
    getLimits: vi.fn(),
    list: vi.fn(async () => ({ items: [] })),
    match: vi.fn(),
    create: vi.fn(),
    get,
    issueUploadTargets: vi.fn(),
    confirmPart: vi.fn(),
    completeAudio: vi.fn(),
    abandonAudio: vi.fn(),
    remove: vi.fn(async () => undefined),
  } as RecordingsApi;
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
const props = { clientId: "c1", recordingId: "r1", detect: async () => decideClippingSupport(CAPS), usageApi, retries: 0 };

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  resetNavigationFocus();
  libraryAvailable = true;
  document.title = "Recording | PersonnaPress";
  window.history.pushState({}, "", "/clients/c1/clips/r1");
});
afterEach(() => {
  resetNavigationFocus();
});

describe("RecordingPage header", () => {
  it("keeps navigation focus on the same H1 from loading to the loaded recording", async () => {
    let resolve: (value: SourceRecording) => void = () => {};
    const api = fakeApi(vi.fn(() => new Promise<SourceRecording>((r) => (resolve = r))));
    markClientNavigation("/clients/c1/clips/r1");
    wrap(<RecordingPage {...props} api={api} />);

    const loadingHeading = screen.getByRole("heading", { level: 1, name: "Recording" });
    expect(document.activeElement).toBe(loadingHeading);

    await act(async () => resolve(recording()));
    const loaded = await screen.findByRole("heading", { level: 1, name: "Episode 12 pricing.mp4" });
    expect(loaded).toBe(loadingHeading);
    expect(document.activeElement).toBe(loaded);
  });

  it.each(["", "   "])("falls back to Recording when the file name is %j", async (fileName) => {
    wrap(<RecordingPage {...props} api={fakeApi(vi.fn(async () => recording({ file_name: fileName })))} />);
    await screen.findByText("studio");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Recording");
    expect(document.title).toBe("Recording | PersonnaPress");
  });

  it("names the tab after the recording and restores the route title on unmount", async () => {
    const { unmount } = wrap(<RecordingPage {...props} api={fakeApi(vi.fn(async () => recording()))} />);
    await screen.findByText("studio");
    expect(document.title).toBe("Episode 12 pricing.mp4 | PersonnaPress");
    unmount();
    expect(document.title).toBe("Recording | PersonnaPress");
  });

  it("goes back to Clips, or to Clients when the Clips page is not available", async () => {
    const first = wrap(<RecordingPage {...props} api={fakeApi(vi.fn(async () => recording()))} />);
    expect(screen.getByRole("link", { name: "Back to Clips" })).toHaveAttribute("href", "/clients/c1/clips");
    first.unmount();

    libraryAvailable = false;
    wrap(<RecordingPage {...props} api={fakeApi(vi.fn(async () => recording()))} />);
    expect(screen.getByRole("link", { name: "Back to Clients" })).toHaveAttribute("href", "/clients");
    expect(screen.queryByRole("link", { name: "Back to Clips" })).toBeNull();
  });
});
