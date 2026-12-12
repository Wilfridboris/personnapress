import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ClipPlayer } from "@/components/clipping/ClipPlayer";
import { ClipReviewWorkspace } from "@/components/clipping/ClipReviewWorkspace";
import { ClipTrimControl } from "@/components/clipping/ClipTrimControl";
import { ReviewTranscript } from "@/components/clipping/ReviewTranscript";
import { APIError } from "@/lib/api";
import type { Clip, ClipReviewApi, ClipsApi, PauseCleanupApi, SuggestionStatus } from "@/lib/clipping/clipsApi";
import type { FileHandleStore } from "@/lib/clipping/fileHandles";
import type { RecordingsApi, SourceRecording } from "@/lib/clipping/recordingsApi";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { TranscriptionApi, TranscriptWord } from "@/lib/clipping/transcriptionApi";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

function makeWords(n = 240): TranscriptWord[] {
  return Array.from({ length: n }, (_, k) => ({
    i: k,
    start: Math.round(k * 0.5 * 1e6) / 1e6,
    end: Math.round((k * 0.5 + 0.4) * 1e6) / 1e6,
    text: `w${k}`,
    raw: `w${k}`,
  }));
}
const WORDS = makeWords();

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    status: "suggested",
    origin: "suggested",
    start_seconds: 10,
    end_seconds: 30.4,
    duration_seconds: 20.4,
    effective_duration_seconds: 20.4,
    removed_seconds: 0,
    title: "First idea",
    hook: "Listen to this",
    score: 80,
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

// ── Fake media element ──────────────────────────────────────────────────────

const media = { currentTime: 0, paused: true, seeks: [] as number[] };

beforeEach(() => {
  media.currentTime = 0;
  media.paused = true;
  media.seeks = [];
  Object.defineProperty(HTMLMediaElement.prototype, "currentTime", {
    configurable: true,
    get: () => media.currentTime,
    set: (v: number) => {
      media.currentTime = v;
      media.seeks.push(v);
    },
  });
  Object.defineProperty(HTMLMediaElement.prototype, "paused", { configurable: true, get: () => media.paused });
  HTMLMediaElement.prototype.play = vi.fn(function (this: HTMLMediaElement) {
    media.paused = false;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  });
  HTMLMediaElement.prototype.pause = vi.fn(function (this: HTMLMediaElement) {
    media.paused = true;
    this.dispatchEvent(new Event("pause"));
  });
});

afterEach(() => vi.clearAllMocks());

const FILE = new File(["x"], "talk.mp4", { type: "video/mp4" });

function video(container: HTMLElement) {
  return container.querySelector("video") as HTMLVideoElement;
}

describe("ClipPlayer", () => {
  it("plays from an object URL, skips removed gaps, and stops at the clip end", async () => {
    const create = vi.fn(() => "blob:local");
    const revoke = vi.fn();
    const onSourceTime = vi.fn();
    const withCuts = clip({ keep_segments: [[10, 20], [25, 30.4]], pause_threshold: 0.6, effective_duration_seconds: 15.4 });
    const { container, unmount } = render(
      <ClipPlayer file={FILE} clip={withCuts} createObjectURL={create} revokeObjectURL={revoke} onSourceTime={onSourceTime} />,
    );
    const v = video(container);
    expect(create).toHaveBeenCalledWith(FILE);
    expect(v.getAttribute("src")).toBe("blob:local");
    expect(v.hasAttribute("autoplay")).toBe(false);
    expect(media.currentTime).toBe(10);

    fireEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();

    media.currentTime = 20.01; // the playhead entered the removed pause
    fireEvent.timeUpdate(v);
    expect(media.seeks.at(-1)).toBe(25);
    expect(screen.getByRole("slider", { name: "Clip position" }).getAttribute("aria-valuetext")).toBe("0:10.0 of 0:15.4");

    media.currentTime = 30.45; // past the end
    fireEvent.timeUpdate(v);
    expect(media.paused).toBe(true);
    expect(media.seeks.at(-1)).toBe(30.4);
    expect(onSourceTime).toHaveBeenLastCalledWith(30.4);

    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:local");
  });

  it("toggles with space, seeks clip time with arrows, and restarts", () => {
    const { container } = render(<ClipPlayer file={FILE} clip={clip()} createObjectURL={() => "blob:x"} revokeObjectURL={() => {}} />);
    const group = screen.getByRole("group");
    fireEvent.keyDown(group, { key: " " });
    expect(media.paused).toBe(false);
    fireEvent.keyDown(group, { key: " " });
    expect(media.paused).toBe(true);
    fireEvent.keyDown(group, { key: "ArrowRight", shiftKey: true });
    expect(media.currentTime).toBe(15);
    fireEvent.keyDown(group, { key: "ArrowLeft" });
    expect(media.currentTime).toBe(14);
    fireEvent.click(screen.getByRole("button", { name: "Restart the clip" }));
    expect(media.currentTime).toBe(10);
    expect(video(container).getAttribute("tabindex")).toBe("-1");
  });

  it("shows a plain message when the element cannot play the codec", () => {
    const { container } = render(<ClipPlayer file={FILE} clip={clip()} createObjectURL={() => "blob:x"} revokeObjectURL={() => {}} />);
    const v = video(container);
    Object.defineProperty(v, "error", { value: { code: 4 } });
    fireEvent.error(v);
    expect(screen.getByRole("alert").textContent).toMatch(/cannot play this file's format/);
    // The message replaces the playback controls: no control is left without a reason.
    expect(screen.queryByRole("button", { name: "Play" })).toBeNull();
    expect(screen.queryByRole("slider", { name: "Clip position" })).toBeNull();
  });
});

describe("ClipTrimControl", () => {
  it("moves handles by words with the keyboard and announces time and word", async () => {
    const onSave = vi.fn(async (s: number, e: number) => clip({ start_seconds: s, end_seconds: e }));
    render(<ClipTrimControl clip={clip()} words={WORDS} onSave={onSave} />);
    const start = screen.getByRole("slider", { name: "Clip start" });
    const end = screen.getByRole("slider", { name: "Clip end" });
    expect(start.getAttribute("aria-valuetext")).toBe("Clip start 0:10.0, first word w20");
    fireEvent.keyDown(start, { key: "ArrowLeft" });
    expect(start.getAttribute("aria-valuetext")).toBe("Clip start 0:09.5, first word w19");
    fireEvent.keyDown(end, { key: "ArrowRight", shiftKey: true });
    expect(end.getAttribute("aria-valuetext")).toBe("Clip end 0:32.9, last word w65");
    expect(screen.getByText(/w19 w20 w21/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Save range/ }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(9.5, 32.9));
    await screen.findByText("Saved: 0:09.5 to 0:32.9.");
  });

  it("blocks a range the server would refuse and shows the server's refusal", async () => {
    const onSave = vi.fn(async () => {
      throw new APIError("A clip must be at least 15 seconds long.", "CLIP_TOO_SHORT", 422);
    });
    render(<ClipTrimControl clip={clip({ start_seconds: 10, end_seconds: 25.4 })} words={WORDS} onSave={onSave} />);
    const end = screen.getByRole("slider", { name: "Clip end" });
    fireEvent.keyDown(end, { key: "ArrowLeft", shiftKey: true });
    expect(screen.getByRole("status").textContent).toBe("A clip must be at least 15 seconds long.");
    const save = screen.getByRole("button", { name: /Save range/ });
    expect(save).toHaveAttribute("aria-disabled", "true");
    expect(save).toHaveAccessibleDescription("Save is off until the range can be a clip.");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.keyDown(end, { key: "ArrowRight" });
    fireEvent.click(screen.getByRole("button", { name: /Save range/ }));
    await screen.findByText("A clip must be at least 15 seconds long.");
  });

  it("snaps a dragged handle to the nearest word boundary", () => {
    render(<ClipTrimControl clip={clip()} words={WORDS} onSave={vi.fn()} />);
    const track = screen.getByTestId("trim-track");
    // Window: 0 (clamped) to 45.4 s over 454 px, so 1 px is 0.1 s.
    track.getBoundingClientRect = () => ({ left: 0, width: 454, top: 0, height: 48, right: 454, bottom: 48, x: 0, y: 0, toJSON() {} });
    const start = screen.getByRole("slider", { name: "Clip start" });
    fireEvent.pointerDown(start, { pointerId: 1, clientX: 100 });
    fireEvent.pointerMove(start, { pointerId: 1, clientX: 72 }); // 7.2 s: nearest word start 7.0
    fireEvent.pointerUp(start, { pointerId: 1 });
    expect(start.getAttribute("aria-valuenow")).toBe("7");
    expect(start.className).toMatch(/size-11/); // 44 px hit target
  });
});

describe("ReviewTranscript", () => {
  it("selects a word range by keyboard and creates a clip or sets the range", async () => {
    const onCreate = vi.fn(async () => undefined);
    const onSetRange = vi.fn(async () => undefined);
    render(
      <ReviewTranscript words={WORDS} segments={[]} selectedClip={clip()} onCreate={onCreate} onSetRange={onSetRange} />,
    );
    const list = screen.getByRole("listbox", { name: "Transcript words" });
    expect(list.getAttribute("aria-multiselectable")).toBe("true");
    fireEvent.pointerDown(screen.getByText("w40"));
    for (let k = 0; k < 40; k += 1) fireEvent.keyDown(list, { key: "ArrowRight", shiftKey: true });
    expect(screen.getByRole("status").textContent).toBe("41 words selected, 20.4 seconds.");
    expect(screen.getByText("w60").getAttribute("aria-selected")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Create clip" }));
    await waitFor(() => expect(onCreate).toHaveBeenCalledWith(WORDS[40], WORDS[80]));

    fireEvent.pointerDown(screen.getByText("w0"));
    fireEvent.pointerDown(screen.getByText("w50"), { shiftKey: true });
    fireEvent.click(screen.getByRole("button", { name: "Set as clip range" }));
    await waitFor(() => expect(onSetRange).toHaveBeenCalledWith(WORDS[0], WORDS[50]));
  });

  it("highlights the clip's words and marks the playhead word without re-rendering", () => {
    const ref = { current: null as null | { setPlayhead(t: number | null): void } };
    render(
      <ReviewTranscript ref={ref} words={WORDS} segments={[]} selectedClip={clip()} onCreate={vi.fn()} onSetRange={vi.fn()} />,
    );
    expect(screen.getByText("w20").getAttribute("data-in-clip")).toBe("true");
    expect(screen.getByText("w19").getAttribute("data-in-clip")).toBeNull();
    act(() => ref.current!.setPlayhead(12.1));
    expect(screen.getByText("w24").getAttribute("data-current")).toBe("true");
    act(() => ref.current!.setPlayhead(12.6));
    expect(screen.getByText("w24").getAttribute("data-current")).toBeNull();
    expect(screen.getByText("w25").getAttribute("data-current")).toBe("true");
  });

  it("refuses a too short selection before calling the server", () => {
    render(<ReviewTranscript words={WORDS} segments={[]} selectedClip={null} onCreate={vi.fn()} onSetRange={vi.fn()} />);
    fireEvent.pointerDown(screen.getByText("w1"));
    fireEvent.pointerDown(screen.getByText("w5"), { shiftKey: true });
    expect(screen.getByRole("status").textContent).toBe("A clip must be at least 15 seconds long.");
    const create = screen.getByRole("button", { name: "Create clip" });
    expect(create).toHaveAttribute("aria-disabled", "true");
    expect(create).toHaveAccessibleDescription("The selected words cannot make a clip.");
    const range = screen.getByRole("button", { name: "Set as clip range" });
    expect(range).toHaveAttribute("aria-disabled", "true");
    expect(range).toHaveAccessibleDescription("Choose a clip first.");
  });
});

// ── Workspace ───────────────────────────────────────────────────────────────

function status(): SuggestionStatus {
  return {
    recording_id: "r1", transcript_available: true, suggestions_available: true, job_id: "j", job_status: "complete",
    windows_done: 1, windows_total: 1, suggested_count: 2, failure_code: null, failure_message: null, runs_used: 1,
    runs_limit: 100,
  };
}

function apis(clips: Clip[]) {
  const list: ClipsApi = {
    startSuggestions: vi.fn(async () => status()),
    suggestionStatus: vi.fn(async () => status()),
    listClips: vi.fn(async () => ({ recording_id: "r1", clips })),
    getClip: vi.fn(),
  };
  const review: ClipReviewApi = {
    accept: vi.fn(async (_c, _r, id) => ({ ...clips.find((c) => c.id === id)!, status: "accepted" as const })),
    discard: vi.fn(async (_c, _r, id) => ({ ...clips.find((c) => c.id === id)!, status: "discarded" as const })),
    restore: vi.fn(async (_c, _r, id) => ({ ...clips.find((c) => c.id === id)!, status: "accepted" as const })),
    trim: vi.fn(async (_c, _r, id, s: number, e: number) => ({
      ...clips.find((c) => c.id === id)!,
      status: "accepted" as const,
      start_seconds: s,
      end_seconds: e,
    })),
    updateText: vi.fn(async (_c, _r, id, text: { title?: string; hook?: string }) => ({
      ...clips.find((c) => c.id === id)!,
      status: "accepted" as const,
      title: (text.title ?? "").replace(/\s*\u{1F680}/u, ""),
      hook: text.hook || null,
    })),
    createClip: vi.fn(async () => clip({ id: "m1", origin: "manual", status: "accepted", score: null, title: "w40 w41" })),
  };
  const cleanup: PauseCleanupApi = { enablePauseCleanup: vi.fn(), disablePauseCleanup: vi.fn() };
  const transcript: TranscriptionApi = {
    start: vi.fn(),
    status: vi.fn(),
    transcript: vi.fn(async (_c, _r, q) => {
      const offset = q?.offset ?? 0;
      const words = WORDS.slice(offset, offset + 100);
      return {
        recording_id: "r1", provider: "openai", model: "whisper-1", language: "en", duration_seconds: 120,
        word_count: WORDS.length, offset, next_offset: offset + 100 < WORDS.length ? offset + 100 : null,
        words, segments: [],
      };
    }),
  };
  const recording = { id: "r1", file_name: "talk.mp4", fingerprint: "v1:1:good" } as SourceRecording;
  const recordings = { get: vi.fn(async () => recording) } as unknown as RecordingsApi;
  return { list, review, cleanup, transcript, recordings };
}

const CLIPS = [
  clip({ id: "low", title: "Low score", score: 40, start_seconds: 50, end_seconds: 70.4 }),
  clip({ id: "man", title: "Mine", score: null, origin: "manual", status: "accepted", reason: null }),
  clip({ id: "high", title: "High score", score: 95 }),
];

/** A file handle store for a browser that cannot remember files (the plain picker). */
const NO_HANDLES: FileHandleStore = {
  canRemember: () => false,
  get: vi.fn(async () => null),
  remember: vi.fn(async () => undefined),
  forget: vi.fn(async () => undefined),
  reopen: vi.fn(async () => ({ status: "none" as const })),
  pick: vi.fn(async () => ({ status: "unsupported" as const })),
};

function renderWorkspace(
  a: ReturnType<typeof apis>,
  file: File | null,
  fingerprint: (f: Blob) => Promise<string> = async () => "v1:1:good",
  extra: Partial<Parameters<typeof ClipReviewWorkspace>[0]> = {},
) {
  return render(
    <ClipReviewWorkspace
      clientId="c1"
      recordingId="r1"
      file={file}
      clipsApi={a.list}
      reviewApi={a.review}
      cleanupApi={a.cleanup}
      transcriptApi={a.transcript}
      recordingApi={a.recordings}
      fingerprint={fingerprint}
      fileHandleStore={NO_HANDLES}
      transcriptPageSize={100}
      renderClipActions={({ clip: c }) => <p>Export slot for {c.title}</p>}
      renderClipPost={({ clip: c }) => <p>Post slot for {c.title}</p>}
      renderReframe={() => <p>Reframe slot</p>}
      renderCaptions={() => <p>Captions slot</p>}
      renderPlayerOverlay={({ clipTime }) => <span data-testid="overlay">{clipTime}</span>}
      {...extra}
    />,
  );
}

/** The select button of a clip row in the list. */
async function clipButton(title: string): Promise<HTMLElement> {
  const list = await screen.findByRole("list", { name: "Clips" });
  const found = within(list)
    .getAllByRole("button")
    .find((b) => b.hasAttribute("aria-pressed") && b.textContent?.startsWith(title));
  if (!found) throw new Error(`no clip ${title}`);
  return found;
}

/** Visible primary buttons (the hard shadow), outside hidden steps and tabs. */
function visiblePrimaries(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(".shadow-brutal")).filter((el) => !el.closest("[hidden]"));
}

describe("ClipReviewWorkspace", () => {
  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:ws");
    URL.revokeObjectURL = vi.fn();
    useUIStore.setState({ toasts: [] });
  });

  it("groups the clips, selects none on load, and moves to Edit once a clip is chosen (s41)", async () => {
    const a = apis(CLIPS);
    const onReviewChange = vi.fn();
    const { container } = renderWorkspace(a, FILE, undefined, { onReviewChange });
    const list = await screen.findByRole("list", { name: "Clips" });
    const titles = within(list).getAllByRole("button", { pressed: undefined }).filter((b) => b.hasAttribute("aria-pressed"));
    // Kept clips group at the top (34-42), then To review best first.
    expect(titles.map((b) => b.textContent?.split("Listen")[0])).toEqual(["Mine", "High score", "Low score"]);
    expect(within(list).getByRole("heading", { name: "Kept, 1 clip" })).toBeTruthy();
    expect(within(list).getByRole("heading", { name: "To review, 2 clips" })).toBeTruthy();
    expect(screen.getByText("Made by you")).toBeTruthy();
    // Step 3: nothing chosen yet.
    expect(titles.every((b) => b.getAttribute("aria-pressed") === "false")).toBe(true);
    expect(screen.getByText("Choose a clip to preview it.")).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();
    await waitFor(() => expect(onReviewChange).toHaveBeenLastCalledWith({ clipCount: 3, selected: null }));
    await waitFor(() => expect(a.transcript.transcript).toHaveBeenCalledTimes(3)); // every page
    expect(await screen.findByRole("listbox", { name: "Transcript words" })).toBeTruthy();

    fireEvent.click(await clipButton("High score"));
    // Step 4: the edit tabs, with the player and its overlay.
    const tabs = screen.getByRole("tablist", { name: "Edit the clip" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Trim", "Clean up", "Reframe", "Captions"]);
    expect(screen.getByTestId("overlay")).toBeTruthy();
    expect(onReviewChange).toHaveBeenLastCalledWith(expect.objectContaining({ selected: expect.objectContaining({ id: "high" }) }));
    fireEvent.click(within(tabs).getByRole("tab", { name: "Reframe" }));
    expect(screen.getByRole("tabpanel", { name: "Reframe" }).textContent).toBe("Reframe slot");
    // Every tab panel stays mounted.
    expect(screen.getByText("Captions slot")).toBeTruthy();
    expect(visiblePrimaries(container)).toHaveLength(0);

    // Step 5 and 6 come from the Next buttons; the player is not shown there.
    fireEvent.click(screen.getByRole("button", { name: "Next: Export" }));
    expect(screen.getByText("Export slot for High score").closest("[hidden]")).toBeNull();
    expect(container.querySelector('[data-slot="player"]')).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Next: Post" }));
    expect(screen.getByText("Post slot for High score").closest("[hidden]")).toBeNull();
    expect(screen.getByText("Export slot for High score").closest("[hidden]")).not.toBeNull();

    // Another clip from the list keeps the step.
    fireEvent.click(await clipButton("Low score"));
    expect(screen.getByText("Post slot for Low score").closest("[hidden]")).toBeNull();
  });

  it("follows the step it is given, and asks to pick a clip first in later steps", async () => {
    const a = apis(CLIPS);
    const onStepChange = vi.fn();
    const { rerender } = renderWorkspace(a, FILE, undefined, { step: 5, onStepChange });
    await screen.findByRole("list", { name: "Clips" });
    expect(screen.getByText("Choose a clip in step 3 first.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Go to Pick clips" }));
    expect(onStepChange).toHaveBeenCalledWith(3);
    rerender(
      <ClipReviewWorkspace
        clientId="c1"
        recordingId="r1"
        file={FILE}
        clipsApi={a.list}
        reviewApi={a.review}
        cleanupApi={a.cleanup}
        transcriptApi={a.transcript}
        recordingApi={a.recordings}
        fileHandleStore={NO_HANDLES}
        step={3}
        onStepChange={onStepChange}
      />,
    );
    fireEvent.click(await clipButton("High score"));
    expect(onStepChange).toHaveBeenLastCalledWith(4);
  });

  it("loads the clips again when the reload key changes", async () => {
    const a = apis(CLIPS);
    const { rerender } = renderWorkspace(a, FILE, undefined, { clipsReloadKey: 0 });
    await screen.findByRole("list", { name: "Clips" });
    expect(a.list.listClips).toHaveBeenCalledTimes(1);
    rerender(
      <ClipReviewWorkspace
        clientId="c1"
        recordingId="r1"
        file={FILE}
        clipsApi={a.list}
        reviewApi={a.review}
        cleanupApi={a.cleanup}
        transcriptApi={a.transcript}
        recordingApi={a.recordings}
        fileHandleStore={NO_HANDLES}
        transcriptPageSize={100}
        clipsReloadKey={1}
      />,
    );
    await waitFor(() => expect(a.list.listClips).toHaveBeenCalledTimes(2));
  });

  it("keeps and restores with a status line, and keeps focus on the moved clip", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE);
    const keep = await screen.findByRole("button", { name: "Keep High score" });
    keep.focus();
    fireEvent.click(keep);
    await waitFor(() => expect(a.review.accept).toHaveBeenCalledWith("c1", "r1", "high"));
    await screen.findByText("High score kept.");
    // The row moved to Kept and remounted; focus is on the same clip, not lost.
    await waitFor(() => expect(document.activeElement?.textContent).toMatch(/^High score/));
    expect(within(screen.getByRole("list", { name: "Clips" })).getByRole("heading", { name: "Kept, 2 clips" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Discard Low score" }));
    fireEvent.click(await screen.findByRole("button", { name: "Restore Low score" }));
    await waitFor(() => expect(a.review.restore).toHaveBeenCalledWith("c1", "r1", "low"));
    await screen.findByText("Low score restored.");
  });

  it("discards with an Undo toast that puts a To review clip back to To review", async () => {
    const a = apis(CLIPS);
    a.review.restore = vi.fn(async (_c, _r, id, to?: string) => ({
      ...CLIPS.find((c) => c.id === id)!,
      status: (to ?? "accepted") as Clip["status"],
    }));
    renderWorkspace(a, FILE);
    fireEvent.click(await screen.findByRole("button", { name: "Discard Low score" }));
    await screen.findByRole("button", { name: "Restore Low score" });
    const toast = useUIStore.getState().toasts.at(-1)!;
    expect(toast.message).toBe("Low score discarded.");
    expect(toast.action).toEqual(expect.objectContaining({ label: "Undo", kind: "undo" }));
    // No status-line notice for a discard: the toast says it.
    expect(screen.queryByText("Low score discarded.")).toBeNull();
    await act(async () => toast.action!.onClick!());
    expect(a.review.restore).toHaveBeenCalledWith("c1", "r1", "low", "suggested");
    await screen.findByRole("button", { name: "Keep Low score" });
    // Undo says what actually happened, from the status the server returned.
    expect(screen.getByText("Low score is back in To review.")).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Clips" })).getByRole("heading", { name: "To review, 2 clips" })).toBeTruthy();
  });

  it("Undo of a discarded Kept clip keeps it (no target sent), and a refused Undo says so in an error toast", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE);
    fireEvent.click(await screen.findByRole("button", { name: "Discard Mine" }));
    await screen.findByRole("button", { name: "Restore Mine" });
    const undo = useUIStore.getState().toasts.at(-1)!.action!.onClick!;
    await act(async () => undo());
    expect(a.review.restore).toHaveBeenCalledWith("c1", "r1", "man", undefined);
    await screen.findByText("Mine is kept.");

    a.review.restore = vi.fn(async () => {
      throw new APIError("This clip was deleted.", "NOT_FOUND", 404);
    });
    fireEvent.click(await screen.findByRole("button", { name: "Discard High score" }));
    await screen.findByRole("button", { name: "Restore High score" });
    await act(async () => useUIStore.getState().toasts.at(-1)!.action!.onClick!());
    await waitFor(() =>
      expect(useUIStore.getState().toasts.at(-1)).toEqual(
        expect.objectContaining({ message: "This clip was deleted.", type: "error" }),
      ),
    );
  });

  it("Undo does nothing but say so when the clip was already restored", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE);
    fireEvent.click(await screen.findByRole("button", { name: "Discard Low score" }));
    fireEvent.click(await screen.findByRole("button", { name: "Restore Low score" }));
    await screen.findByText("Low score restored.");
    const undo = useUIStore.getState().toasts.at(-1)!.action!.onClick!;
    (a.review.restore as ReturnType<typeof vi.fn>).mockClear();
    await act(async () => undo());
    expect(a.review.restore).not.toHaveBeenCalled();
    expect(screen.getByText("Low score is already back.")).toBeTruthy();
  });

  it("says why when a Keep is refused, and keeps the clip where it was", async () => {
    const a = apis(CLIPS);
    a.review.accept = vi.fn(async () => {
      throw new APIError("This clip changed in another tab. Reload to see it.", "CONFLICT", 409);
    });
    renderWorkspace(a, FILE);
    fireEvent.click(await screen.findByRole("button", { name: "Keep High score" }));
    expect(await screen.findByText("This clip changed in another tab. Reload to see it.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Keep High score" })).toBeTruthy();
  });

  it("selects the clip from the address once the clips load, and opens Edit", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE, undefined, { initialClipId: "low" });
    expect(await screen.findByRole("tablist", { name: "Edit the clip" })).toBeTruthy();
    expect((await clipButton("Low score")).getAttribute("aria-pressed")).toBe("true");
  });

  it("ignores an address clip that no longer exists", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE, undefined, { initialClipId: "gone" });
    await screen.findByRole("list", { name: "Clips" });
    expect(screen.getByText("Choose a clip to preview it.")).toBeTruthy();
  });

  it("keeps Export or Post when another clip is picked there", async () => {
    const a = apis(CLIPS);
    const onStepChange = vi.fn();
    renderWorkspace(a, FILE, undefined, { step: 6, onStepChange });
    fireEvent.click(await clipButton("High score"));
    expect(onStepChange).not.toHaveBeenCalled();
    expect(screen.getByText("Post slot for High score").closest("[hidden]")).toBeNull();
  });

  it("falls back to Trim when the chosen tab's panel is missing, and starts a new clip on Trim", async () => {
    const a = apis(CLIPS);
    const { rerender } = renderWorkspace(a, FILE);
    fireEvent.click(await clipButton("High score"));
    fireEvent.click(screen.getByRole("tab", { name: "Reframe" }));
    expect(screen.getByRole("tab", { name: "Reframe" })).toHaveAttribute("aria-selected", "true");
    // Another clip starts on Trim.
    fireEvent.click(await clipButton("Low score"));
    expect(screen.getByRole("tab", { name: "Trim" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "Captions" }));
    // Without a Captions slot the tab is gone, and Trim shows.
    rerender(
      <ClipReviewWorkspace
        clientId="c1"
        recordingId="r1"
        file={FILE}
        clipsApi={a.list}
        reviewApi={a.review}
        cleanupApi={a.cleanup}
        transcriptApi={a.transcript}
        recordingApi={a.recordings}
        fileHandleStore={NO_HANDLES}
        transcriptPageSize={100}
      />,
    );
    expect(screen.queryByRole("tab", { name: "Captions" })).toBeNull();
    expect(screen.getByRole("tab", { name: "Trim" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("slider", { name: "Clip end" })).toBeTruthy();
  });

  it("with a store that remembers files, a file that does not match is not remembered", async () => {
    const a = apis(CLIPS);
    const handle = { name: "other.mp4" } as FileSystemFileHandle;
    const store: FileHandleStore = {
      canRemember: () => true,
      get: vi.fn(async () => null),
      remember: vi.fn(async () => undefined),
      forget: vi.fn(async () => undefined),
      reopen: vi.fn(async () => ({ status: "none" as const })),
      pick: vi.fn(async () => ({ status: "picked" as const, file: new File(["y"], "other.mp4"), handle })),
    };
    const fingerprint = vi.fn(async () => "v1:1:other");
    renderWorkspace(a, null, fingerprint, { fileHandleStore: store });
    fireEvent.click(await clipButton("High score"));
    await screen.findByText(/The file is talk.mp4/);
    fireEvent.click(screen.getByRole("button", { name: /Choose the file/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("The file details do not match. Select the file again.");
    expect(store.remember).not.toHaveBeenCalled();
  });

  it("a remembered file that does not match is forgotten", async () => {
    const a = apis(CLIPS);
    const handle = { name: "talk.mp4" } as FileSystemFileHandle;
    const store: FileHandleStore = {
      canRemember: () => true,
      get: vi.fn(async () => handle),
      remember: vi.fn(async () => undefined),
      forget: vi.fn(async () => undefined),
      reopen: vi.fn(async () => ({ status: "opened" as const, file: new File(["y"], "talk.mp4"), handle })),
      pick: vi.fn(async () => ({ status: "cancelled" as const })),
    };
    renderWorkspace(a, null, async () => "v1:1:changed", { fileHandleStore: store });
    fireEvent.click(await clipButton("High score"));
    fireEvent.click(await screen.findByRole("button", { name: /Reopen talk.mp4/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("The file details do not match. Select the file again.");
    await waitFor(() => expect(store.forget).toHaveBeenCalledWith("r1"));
    expect(store.remember).not.toHaveBeenCalled();
  });

  it("without the file shows one banner when a step needs it, and checks the chosen file", async () => {
    const a = apis(CLIPS);
    const fingerprint = vi.fn(async (f: Blob) => ((f as File).name === "talk.mp4" ? "v1:1:good" : "v1:1:other"));
    const onFileSelected = vi.fn();
    const { container } = renderWorkspace(a, null, fingerprint, { onFileSelected });
    await screen.findByRole("list", { name: "Clips" });
    expect(await screen.findByRole("listbox", { name: "Transcript words" })).toBeTruthy();
    // Nothing chosen: no step needs the file yet.
    expect(screen.queryByText("This step needs the recording file.")).toBeNull();
    fireEvent.click(await clipButton("High score"));
    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByText("This step needs the recording file.")).toBeTruthy();
    await screen.findByText(/The file is talk.mp4/);
    expect(screen.getByText("The preview needs the recording file. Choose it in the banner above.")).toBeTruthy();
    const input = container.querySelector('[data-file-needed] input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["y"], "other.mp4")] } });
    expect((await screen.findByRole("alert")).textContent).toBe("The file details do not match. Select the file again.");
    fireEvent.change(input, { target: { files: [FILE] } });
    await waitFor(() => expect(container.querySelector("video")).not.toBeNull());
    expect(onFileSelected).toHaveBeenCalledWith(FILE);
    expect(screen.queryByText("This step needs the recording file.")).toBeNull();
    // Read-only actions still work without the file.
    fireEvent.click(screen.getByRole("button", { name: "Discard Low score" }));
    await waitFor(() => expect(a.review.discard).toHaveBeenCalled());
  });

  it("Post does not need the file: no banner in step 6", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, null, undefined, { step: 6, onStepChange: vi.fn() });
    fireEvent.click(await clipButton("High score"));
    expect(screen.getByText("Post slot for High score")).toBeTruthy();
    expect(screen.queryByText("This step needs the recording file.")).toBeNull();
  });

  it("shows empty and error states", async () => {
    const empty = apis([]);
    const { unmount } = renderWorkspace(empty, FILE);
    await screen.findByText(/No clips yet/);
    unmount();
    const failing = apis(CLIPS);
    failing.list.listClips = vi.fn(async () => {
      throw new Error("down");
    });
    renderWorkspace(failing, FILE);
    await screen.findByText("The clips could not be loaded.");
    failing.list.listClips = vi.fn(async () => ({ recording_id: "r1", clips: CLIPS }));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("list", { name: "Clips" });
  });

  it("saves a trim and the title and hook through the API and shows the server's answer", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE);
    fireEvent.click(await clipButton("High score"));
    const end = await screen.findByRole("slider", { name: "Clip end" });
    fireEvent.keyDown(end, { key: "ArrowRight" });
    fireEvent.click(screen.getByRole("button", { name: /Save range/ }));
    await waitFor(() => expect(a.review.trim).toHaveBeenCalledWith("c1", "r1", "high", 10, 30.9));
    await screen.findByText("Saved: 0:10.0 to 0:30.9.");

    const title = screen.getByLabelText("Title") as HTMLInputElement;
    fireEvent.change(title, { target: { value: "Better \u{1F680}" } });
    fireEvent.change(screen.getByLabelText("Hook"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Save title and hook/ }));
    await waitFor(() => expect(a.review.updateText).toHaveBeenCalledWith("c1", "r1", "high", { title: "Better \u{1F680}", hook: "" }));
    await screen.findByText("Title and hook saved.");
    expect(title.value).toBe("Better"); // the cleaned text the server stored
    expect(within(screen.getByRole("list", { name: "Clips" })).getByText("Better")).toBeTruthy();
  });

  it("keeps Save disabled for a blank or unchanged title and shows a refusal", async () => {
    const a = apis(CLIPS);
    a.review.updateText = vi.fn(async () => {
      throw new APIError("Give the clip a title.", "TITLE_REQUIRED", 422);
    });
    renderWorkspace(a, FILE);
    fireEvent.click(await clipButton("High score"));
    const save = await screen.findByRole("button", { name: /Save title and hook/ });
    expect(save).toHaveAttribute("aria-disabled", "true");
    expect(save).toHaveAccessibleDescription("Save is off until you change the title or hook.");
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "  " } });
    const blank = screen.getByRole("button", { name: /Save title and hook/ });
    expect(blank).toHaveAttribute("aria-disabled", "true");
    expect(blank).toHaveAccessibleDescription("Add a title to save.");
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /Save title and hook/ }));
    await screen.findByText("Give the clip a title.");
  });

  it("creates a manual clip from the transcript, selects it and moves to Edit", async () => {
    const a = apis(CLIPS);
    renderWorkspace(a, FILE);
    await screen.findByRole("listbox", { name: "Transcript words" });
    fireEvent.pointerDown(screen.getByText("w100"));
    fireEvent.pointerDown(screen.getByText("w140"), { shiftKey: true });
    fireEvent.click(screen.getByRole("button", { name: "Create clip" }));
    await waitFor(() => expect(a.review.createClip).toHaveBeenCalledWith("c1", "r1", { first_word: 100, last_word: 140 }));
    await screen.findByText("Export slot for w40 w41");
    expect(screen.getByRole("tablist", { name: "Edit the clip" })).toBeTruthy();
  });
});

describe("ReviewTranscript scroll on clip change (Story 31.12)", () => {
  it("scrolls only the transcript box to the clip's first word, never the page", () => {
    const pageScroll = vi.fn();
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = pageScroll;
    const rects = new Map<Element, number>();
    const getRect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const top = rects.get(this) ?? 0;
      return { top, bottom: top + 20, left: 0, right: 0, width: 0, height: 20, x: 0, y: top, toJSON: () => ({}) };
    });
    try {
      const { container, rerender } = render(
        <ReviewTranscript words={WORDS} segments={[]} selectedClip={clip({ id: "a", start_seconds: 1 })} onSetRange={vi.fn()} onCreate={vi.fn()} />,
      );
      const box = container.querySelector("[data-transcript-scroll]") as HTMLElement;
      expect(box).toBeTruthy();
      Object.defineProperty(box, "clientHeight", { value: 300, configurable: true });
      rects.set(box, 100);
      // Word 200 (100 s) sits 2,000 px down the box: out of view.
      const word = container.querySelector(`[data-transcript-scroll] [id$="-200"], [data-transcript-scroll] [id*="200"]`) as HTMLElement;
      rects.set(word, 2100);
      Object.defineProperty(word, "offsetHeight", { value: 20, configurable: true });
      rerender(<ReviewTranscript words={WORDS} segments={[]} selectedClip={clip({ id: "b", start_seconds: 100 })} onSetRange={vi.fn()} onCreate={vi.fn()} />);
      expect(box.scrollTop).toBe(2000 - 100);
      expect(pageScroll).not.toHaveBeenCalled();
      // Already visible: left alone.
      box.scrollTop = 1950;
      rects.set(word, 2100 - 1950 + 1950 - 1950 + 150);
      rerender(<ReviewTranscript words={WORDS} segments={[]} selectedClip={clip({ id: "c", start_seconds: 100 })} onSetRange={vi.fn()} onCreate={vi.fn()} />);
      expect(box.scrollTop).toBe(1950);
    } finally {
      Element.prototype.scrollIntoView = original;
      getRect.mockRestore();
    }
  });
});
