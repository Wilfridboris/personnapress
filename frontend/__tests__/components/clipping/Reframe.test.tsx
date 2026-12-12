import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CropOverlay, previewCrop } from "@/components/clipping/reframe/CropOverlay";
import { ReframeControl } from "@/components/clipping/reframe/ReframeControl";
import { ClippingError } from "@/lib/clipping/engine";
import type { Clip } from "@/lib/clipping/clipsApi";
import { centreCrop, type ClipCrop } from "@/lib/clipping/reframe/cropPath";
import { reframeApi, reframeLine, type ReframeApi, type ReframeWorker } from "@/lib/clipping/reframe/reframeApi";
import { createReframeStore } from "@/lib/clipping/reframe/reframeStore";
import { fetchAPI } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, fetchAPI: vi.fn(async () => ({})) };
});

function clip(over: Partial<Clip> = {}): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    status: "accepted",
    origin: "suggested",
    start_seconds: 10,
    end_seconds: 30,
    duration_seconds: 20,
    effective_duration_seconds: 20,
    removed_seconds: 0,
    title: "A moment",
    hook: null,
    score: 80,
    reason: null,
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

const AUTO: ClipCrop = {
  ...centreCrop(1920, 1080, "9:16", { status: "faces", detector: "fake@1" }),
  path: [
    [10, 0.3],
    [12, 0.7],
  ],
};

function fakeApi(): ReframeApi & { saved: (ClipCrop | null)[] } {
  const saved: (ClipCrop | null)[] = [];
  return {
    saved,
    setCrop: vi.fn(async (_c, _r, _id, crop: ClipCrop) => {
      saved.push(crop);
      return clip({ crop: crop as unknown as Record<string, unknown>, updated_at: `t${saved.length}` });
    }),
    clearCrop: vi.fn(async () => {
      saved.push(null);
      return clip({ crop: null, updated_at: "cleared" });
    }),
  };
}

function setup(over: Partial<Parameters<typeof ReframeControl>[0]> = {}) {
  const store = createReframeStore();
  store.setPlayer({ sourceTime: 10, videoWidth: 1920, videoHeight: 1080 });
  const api = fakeApi();
  const onClipChange = vi.fn();
  const utils = render(
    <ReframeControl
      clientId="k"
      recordingId="r1"
      clip={clip()}
      file={new File([], "talk.mp4")}
      store={store}
      onClipChange={onClipChange}
      api={api}
      debounceMs={0}
      {...over}
    />,
  );
  return { store, api, onClipChange, ...utils };
}

describe("ReframeControl", () => {
  it("asks for the file before analysing, with the reason next to the button", () => {
    setup({ file: null });
    const analyse = screen.getByRole("button", { name: "Analyse faces" });
    expect(analyse).toHaveAttribute("aria-disabled", "true");
    expect(analyse).toHaveAccessibleDescription("Analyse faces needs the recording file.");
    fireEvent.click(analyse);
    expect(screen.queryByText(/Analysing faces/)).toBeNull();
  });

  it("analyses in the worker with progress, then saves the path", async () => {
    let progress: ((f: number) => void) | undefined;
    let finish: (v: unknown) => void = () => {};
    const run = vi.fn((_op, _params, opts) => {
      progress = opts?.onProgress;
      return new Promise((r) => (finish = r));
    });
    const worker: ReframeWorker = { run: run as ReframeWorker["run"], terminate: vi.fn() };
    const { api, onClipChange } = setup({ loadWorker: async () => worker });
    fireEvent.click(screen.getByRole("button", { name: "Analyse faces" }));
    await waitFor(() => expect(run).toHaveBeenCalled());
    const params = run.mock.calls[0][1];
    expect(params.aspect).toBe("9:16");
    expect(params.timestamps.length).toBe(60);
    expect(params.timestamps.every((t: number) => t >= 10 && t < 30)).toBe(true);
    act(() => progress?.(0.42));
    expect(screen.getByRole("status")).toHaveTextContent("Analysing faces. 40 percent.");
    expect(screen.getByRole("button", { name: "Cancel analysis" })).toBeInTheDocument();
    await act(async () => finish({ crop: AUTO, samples: 60, framesRead: 60, framesWithFaces: 60, people: "multiple" }));
    await waitFor(() => expect(onClipChange).toHaveBeenCalled());
    expect(api.saved[0]).toMatchObject({ mode: "auto", path: AUTO.path, aspect: "9:16" });
    expect(screen.getByRole("status")).toHaveTextContent("Following the speaker. 1 camera move. More than one person");
  });

  it("cancels an analysis and keeps the saved crop", async () => {
    const run = vi.fn(
      (_op, _p, opts: { signal: AbortSignal }) =>
        new Promise((_r, reject) =>
          opts.signal.addEventListener("abort", () => reject(new ClippingError("aborted"))),
        ),
    );
    const worker: ReframeWorker = { run: run as unknown as ReframeWorker["run"], terminate: vi.fn() };
    const { api } = setup({ loadWorker: async () => worker });
    fireEvent.click(screen.getByRole("button", { name: "Analyse faces" }));
    await waitFor(() => expect(run).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Cancel analysis" }));
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Analysis cancelled. The saved crop is unchanged."),
    );
    expect(api.saved).toEqual([]);
  });

  it("shows a plain error when the worker fails", async () => {
    const worker: ReframeWorker = {
      run: vi.fn(async () => Promise.reject(new ClippingError("cannot_decode"))) as unknown as ReframeWorker["run"],
      terminate: vi.fn(),
    };
    setup({ loadWorker: async () => worker });
    fireEvent.click(screen.getByRole("button", { name: "Analyse faces" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The saved crop is unchanged");
  });

  it("changes the aspect, padding a source that is too narrow", async () => {
    const { api } = setup();
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    await waitFor(() => expect(api.saved).toHaveLength(1));
    expect(api.saved[0]).toMatchObject({ aspect: "1:1", fit: "crop" });
    fireEvent.click(screen.getByRole("radio", { name: "16:9 wide" }));
    await waitFor(() => expect(api.saved).toHaveLength(2));
    expect(api.saved[1]).toMatchObject({ aspect: "16:9", fit: "none", path: [], mode: "auto" });
  });

  it("sets a manual position from the slider and labels that it wins at export", async () => {
    const { api, rerender, store, onClipChange } = setup();
    const slider = screen.getByRole("slider", { name: "Crop position" });
    expect(slider).toHaveAttribute("aria-valuetext", "Crop centre 50 percent from the left");
    fireEvent.change(slider, { target: { value: "30" } });
    await waitFor(() => expect(api.saved).toHaveLength(1));
    expect(api.saved[0]).toMatchObject({ mode: "manual", manual_x: 0.3 });
    const saved = onClipChange.mock.calls[0][0] as Clip;
    rerender(
      <ReframeControl clientId="k" recordingId="r1" clip={saved} file={null} store={store} onClipChange={onClipChange} api={api} />,
    );
    expect(screen.getByText(/Manual position is used at export/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Manual, fixed position" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: "Auto, follow the speaker" }));
    await waitFor(() => expect(api.saved).toHaveLength(2));
    expect(api.saved[1]).toMatchObject({ mode: "auto", manual_x: 0.3 });
  });

  it("saves a position dragged on the overlay, and resets", async () => {
    const { api, store, rerender, onClipChange } = setup({ clip: clip({ crop: AUTO as unknown as Record<string, unknown> }) });
    act(() => store.commit("c1", 0.62));
    await waitFor(() => expect(api.saved).toHaveLength(1));
    expect(api.saved[0]).toMatchObject({ mode: "manual", manual_x: 0.62, path: AUTO.path });
    rerender(
      <ReframeControl
        clientId="k" recordingId="r1" clip={onClipChange.mock.calls[0][0]} file={null} store={store}
        onClipChange={onClipChange} api={api}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Reset crop" }));
    await waitFor(() => expect(api.saved).toEqual([expect.anything(), null]));
  });

  it("moves the shape choice with arrow keys, one tab stop per group", async () => {
    const { api } = setup();
    const vertical = screen.getByRole("radio", { name: "9:16 vertical" });
    expect(vertical).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "1:1 square" })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(vertical, { key: "ArrowRight" });
    await waitFor(() => expect(api.saved).toHaveLength(1));
    expect(api.saved[0]).toMatchObject({ aspect: "1:1" });
  });

  it("keeps the saved clip in the workspace even when the control unmounts mid save", async () => {
    let finish: (c: Clip) => void = () => {};
    const api = fakeApi();
    api.setCrop = vi.fn(() => new Promise<Clip>((r) => (finish = r)));
    const { unmount, onClipChange } = setup({ api });
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    await waitFor(() => expect(api.setCrop).toHaveBeenCalled());
    unmount();
    await act(async () => finish(clip({ updated_at: "late" })));
    expect(onClipChange).toHaveBeenCalledWith(expect.objectContaining({ updated_at: "late" }));
  });

  it("drops a pending slider save when the aspect changes first", async () => {
    const { api } = setup({ debounceMs: 50 });
    fireEvent.change(screen.getByRole("slider", { name: "Crop position" }), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    await new Promise((r) => setTimeout(r, 80));
    expect(api.saved).toHaveLength(1);
    expect(api.saved[0]).toMatchObject({ aspect: "1:1" });
  });

  it("reports a save refusal plainly", async () => {
    const api = fakeApi();
    api.setCrop = vi.fn(async () => Promise.reject(new Error("offline")));
    setup({ api });
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The crop could not be saved.");
  });
});

describe("CropOverlay", () => {
  it("follows the path from the store without re-rendering", () => {
    const store = createReframeStore();
    store.setPlayer({ sourceTime: 9, videoWidth: 1920, videoHeight: 1080 });
    render(<CropOverlay clip={clip({ crop: AUTO as unknown as Record<string, unknown> })} store={store} />);
    const frame = screen.getByTestId("crop-frame");
    expect(frame.dataset.cropX).toBe("274");
    expect(frame).toHaveTextContent("9:16 auto");
    act(() => store.setPlayer({ sourceTime: 13, videoWidth: 1920, videoHeight: 1080 }));
    expect(frame.dataset.cropX).toBe("1042");
    expect(screen.getByTestId("crop-frame")).toBe(frame);
  });

  it("shows a live drag as manual and commits on release", () => {
    const store = createReframeStore();
    store.setPlayer({ sourceTime: 10, videoWidth: 1920, videoHeight: 1080 });
    const commit = vi.fn();
    store.onCommit(commit);
    render(<CropOverlay clip={clip()} store={store} />);
    const overlay = screen.getByTestId("crop-overlay");
    overlay.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1920, height: 1080, right: 1920, bottom: 1080, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(overlay, { clientX: 480, pointerId: 1 });
    expect(store.getDraft("c1")).toBe(0.25);
    expect(screen.getByTestId("crop-frame")).toHaveAttribute("data-mode", "manual");
    fireEvent.pointerUp(overlay, { clientX: 576, pointerId: 1 });
    expect(commit).toHaveBeenCalledWith("c1", 0.3);
  });

  it("drops a drag nobody saves, and a lost pointer capture", () => {
    const store = createReframeStore();
    store.setPlayer({ sourceTime: 10, videoWidth: 1920, videoHeight: 1080 });
    render(<CropOverlay clip={clip()} store={store} />);
    const overlay = screen.getByTestId("crop-overlay");
    overlay.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1920, height: 1080, right: 1920, bottom: 1080, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(overlay, { clientX: 480, pointerId: 1 });
    fireEvent.pointerUp(overlay, { clientX: 480, pointerId: 1 });
    expect(store.getDraft("c1")).toBeUndefined();
    fireEvent.pointerDown(overlay, { clientX: 480, pointerId: 1 });
    fireEvent(overlay, new Event("lostpointercapture", { bubbles: true }));
    expect(store.getDraft("c1")).toBeUndefined();
  });

  it("draws the whole frame for a source already at the aspect", () => {
    const store = createReframeStore();
    store.setPlayer({ sourceTime: 0, videoWidth: 1920, videoHeight: 1080 });
    const crop = centreCrop(1920, 1080, "16:9");
    render(<CropOverlay clip={clip({ crop: crop as unknown as Record<string, unknown> })} store={store} />);
    expect(screen.getByTestId("crop-frame")).toHaveAttribute("data-fit", "none");
    expect(screen.getByTestId("crop-frame")).toHaveTextContent("16:9 whole frame");
  });

  it("renders nothing until the video size is known", () => {
    expect(previewCrop(clip(), 0, 0, undefined)).toBeNull();
    const { container } = render(<CropOverlay clip={clip()} store={createReframeStore()} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("reframe api and lines", () => {
  it("calls the crop routes", async () => {
    await reframeApi.setCrop("k", "r", "c", AUTO);
    await reframeApi.clearCrop("k", "r", "c");
    const calls = vi.mocked(fetchAPI).mock.calls;
    expect(calls[0][0]).toBe("/clients/k/recordings/r/clips/c/crop");
    expect(calls[0][1]).toMatchObject({ method: "PUT" });
    expect(calls[1][1]).toMatchObject({ method: "DELETE" });
  });

  it("describes every state without dashes", () => {
    const lines = [
      reframeLine(null),
      reframeLine(centreCrop(1920, 1080, "16:9")),
      reframeLine(centreCrop(1080, 1920, "16:9")),
      reframeLine({ ...AUTO, mode: "manual", manual_x: 0.2 }),
      reframeLine({ ...AUTO, path: [] }),
      reframeLine({ ...AUTO, analysis: { status: "no_faces", detector: "x" } }),
      reframeLine({ ...AUTO, analysis: { status: "detector_unavailable", detector: null } }),
      reframeLine({ ...AUTO, analysis: null }),
    ];
    expect(lines[6]).toBe("Face detection could not load. Using a centre crop.");
    for (const l of lines) expect(l).not.toMatch(/—|--/);
  });
});
