/** Story 31.8: the caption editor and the player preview, with fake APIs, fonts and canvas. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { TranscriptWord } from "@/lib/clipping/transcriptionApi";
import { CaptionControl, wordGroups } from "@/components/clipping/captions/CaptionControl";
import { CaptionOverlay } from "@/components/clipping/captions/CaptionOverlay";
import { createCaptionsStore } from "@/lib/clipping/captions/captionsStore";
import { createReframeStore } from "@/lib/clipping/reframe/reframeStore";
import { outputFrameOnScreen, clipCaptionWords } from "@/lib/clipping/captions/clipCaptions";
import { centreCrop } from "@/lib/clipping/reframe/cropPath";
import type { CaptionsApi } from "@/lib/clipping/captions/captionsApi";
import type { ClipCaptions } from "@/lib/clipping/captions/model";

const WORDS: TranscriptWord[] = "Hello there. This is a test of captions".split(" ").map((text, k) => ({
  i: 50 + k,
  start: 10 + k * 0.4,
  end: 10 + k * 0.4 + 0.3,
  text,
  raw: text.toLowerCase(),
}));
const SEGMENTS = [{ start: 10, end: 13, text: "x", first_word: 50 }];

function clipWith(captions: Partial<ClipCaptions> | null = null): Clip {
  return {
    id: "c1",
    recording_id: "r1",
    start_seconds: 10,
    end_seconds: 14,
    keep_segments: null,
    crop: null,
    captions: captions && { v: 1, enabled: true, style: "bold_outline", position: "bottom", size: "medium", uppercase: false, corrections: {}, ...captions },
    status: "accepted",
  } as unknown as Clip;
}

function fakeCtx() {
  const calls: string[] = [];
  return {
    calls,
    font: "",
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    lineJoin: "",
    textBaseline: "",
    textAlign: "",
    shadowColor: "",
    shadowBlur: 0,
    shadowOffsetX: 0,
    shadowOffsetY: 0,
    save: () => {},
    restore: () => {},
    scale: () => {},
    setTransform: () => {},
    clearRect: () => calls.push("clear"),
    fillRect: () => {},
    beginPath: () => {},
    roundRect: () => {},
    fill: () => {},
    fillText: (t: string) => calls.push(`fill:${t}`),
    strokeText: () => {},
    measureText: (t: string) => ({ width: t.length * 10 }),
  };
}

let ctx: ReturnType<typeof fakeCtx>;
beforeEach(() => {
  ctx = fakeCtx();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation((() => ctx) as never);
});
afterEach(() => vi.restoreAllMocks());

function setup(clip = clipWith(), apiOverride?: Partial<CaptionsApi>) {
  const store = createCaptionsStore();
  const saved: ClipCaptions[] = [];
  const api: CaptionsApi = {
    setCaptions: vi.fn(async (_c, _r, _id, captions: ClipCaptions) => {
      saved.push(captions);
      return { ...clip, captions } as unknown as Clip;
    }),
    clearCaptions: vi.fn(),
    ...apiOverride,
  };
  const onClipChange = vi.fn();
  const seekClip = vi.fn();
  function Harness() {
    const [current, setCurrent] = useState(clip);
    return (
      <CaptionControl
        clientId="k"
        recordingId="r1"
        clip={current}
        words={WORDS}
        segments={SEGMENTS}
        store={store}
        onClipChange={(c) => {
          onClipChange(c);
          setCurrent(c);
        }}
        seekClip={seekClip}
        api={api}
        loadFonts={() => Promise.resolve()}
        debounceMs={10}
      />
    );
  }
  const utils = render(<Harness />);
  return { ...utils, store, api, saved, onClipChange, seekClip };
}

describe("CaptionControl", () => {
  it("turns captions on and saves the versioned shape", async () => {
    const { saved, onClipChange } = setup();
    const toggle = screen.getByRole("switch", { name: "Show captions" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({ v: 1, enabled: true, style: "bold_outline", position: "bottom", size: "medium", uppercase: false, corrections: {} });
    expect(onClipChange).toHaveBeenCalled();
    expect(await screen.findByText("Captions saved.")).toHaveAttribute("aria-live", "polite");
  });

  it("offers six styles as a keyboard radio group; picking one sets its capitals default", async () => {
    const { saved } = setup(clipWith({}));
    const group = screen.getByRole("radiogroup", { name: "Style" });
    const radios = within(group).getAllByRole("radio");
    expect(radios).toHaveLength(6);
    expect(within(group).getByRole("radio", { name: /Bold outline/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.keyDown(group, { key: "ArrowRight" });
    expect(within(group).getByRole("radio", { name: /Boxed/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(group).getByRole("radio", { name: /Word highlight/ }));
    await waitFor(() => expect(saved.at(-1)?.style).toBe("karaoke"));
    expect(saved.at(-1)?.uppercase).toBe(true);
    // Debounced: the intermediate "boxed" choice is not saved on its own.
    expect(saved.map((s) => s.style)).toEqual(["karaoke"]);
  });

  it("changes position, size and capitals", async () => {
    const { saved } = setup(clipWith({}));
    fireEvent.click(screen.getByRole("radio", { name: "Top" }));
    fireEvent.click(screen.getByRole("radio", { name: "Large" }));
    fireEvent.click(screen.getByRole("switch", { name: "Capital letters" }));
    await waitFor(() => expect(saved.at(-1)).toMatchObject({ position: "top", size: "large", uppercase: true }));
  });

  it("corrects a word inline: Enter saves, Escape cancels, a mark and undo appear", async () => {
    const { saved } = setup(clipWith({}));
    fireEvent.click(screen.getByRole("button", { name: "test" }));
    const input = screen.getByRole("textbox", { name: 'Correct "test"' });
    fireEvent.change(input, { target: { value: "trial" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(saved).toHaveLength(0);
    // Focus goes back to the word, not the page.
    expect(screen.getByRole("button", { name: "test" })).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "test" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "  demo\u0000 " } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    await waitFor(() => expect(saved.at(-1)?.corrections).toEqual({ "55": "demo" }));
    const marked = screen.getByRole("button", { name: "demo, corrected from test" });
    expect(marked).toHaveAttribute("data-corrected", "true");
    expect(marked).toHaveFocus();

    // The undo button sits next to the corrected word (reachable by Tab, no edit mode needed).
    fireEvent.click(screen.getByRole("button", { name: "Undo correction of test" }));
    await waitFor(() => expect(saved.at(-1)?.corrections).toEqual({}));
    expect(screen.getByRole("button", { name: "test" })).toHaveFocus();
  });

  it("hides a word with an empty correction and undoes all corrections", async () => {
    const { saved } = setup(clipWith({ corrections: { "50": "Hi", "999": "outside" } }));
    expect(screen.getByRole("button", { name: "Hi, corrected from Hello" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "a" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    // Corrections outside the clip are dropped before saving.
    await waitFor(() => expect(saved.at(-1)?.corrections).toEqual({ "50": "Hi", "54": "" }));
    expect(screen.getByRole("button", { name: "hidden, corrected from a" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo all corrections" }));
    await waitFor(() => expect(saved.at(-1)?.corrections).toEqual({}));
  });

  it("truncates a long correction by code points, never splitting an emoji", async () => {
    const { saved } = setup(clipWith({}));
    fireEvent.click(screen.getByRole("button", { name: "test" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "a".repeat(39) + "\u{1F44D}\u{1F44D}" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    await waitFor(() => expect(saved.at(-1)?.corrections["55"]).toBe("a".repeat(39) + "\u{1F44D}"));
  });

  it("keeps stored corrections while the transcript has not loaded", async () => {
    const store = createCaptionsStore();
    const sent: ClipCaptions[] = [];
    const clip = clipWith({ corrections: { "52": "These" } });
    render(
      <CaptionControl
        clientId="k"
        recordingId="r1"
        clip={clip}
        words={[]}
        segments={[]}
        store={store}
        onClipChange={vi.fn()}
        api={{ setCaptions: vi.fn(async (_c, _r, _i, c: ClipCaptions) => (sent.push(c), clip)), clearCaptions: vi.fn() }}
        loadFonts={() => Promise.resolve()}
        debounceMs={5}
      />,
    );
    fireEvent.click(screen.getByRole("radio", { name: "Top" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].corrections).toEqual({ "52": "These" });
  });

  it("keeps corrections for words in removed pauses and drops ones outside the trim", async () => {
    const clip = { ...clipWith({ corrections: { "52": "These", "40": "gone" } }), keep_segments: [[10, 10.7], [11.6, 14]] } as unknown as Clip;
    const { saved } = setup(clip);
    fireEvent.click(screen.getByRole("radio", { name: "Large" }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].corrections).toEqual({ "52": "These" });
  });

  it("flushes a pending change on unmount, and the next editor for the clip saves after it", async () => {
    const order: string[] = [];
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    const store = createCaptionsStore();
    const clip = clipWith({});
    const api: CaptionsApi = {
      setCaptions: vi.fn(async (_c, _r, _i, c: ClipCaptions) => {
        order.push(`start:${c.position}`);
        if (c.position === "top") await gate;
        order.push(`end:${c.position}`);
        return clipWith(c);
      }),
      clearCaptions: vi.fn(),
    };
    const props = { clientId: "k", recordingId: "r1", clip, words: WORDS, segments: SEGMENTS, store, onClipChange: vi.fn(), api, loadFonts: () => Promise.resolve(), debounceMs: 1000 };
    const first = render(<CaptionControl {...props} />);
    fireEvent.click(screen.getByRole("radio", { name: "Top" }));
    first.unmount();
    expect(store.getDraft("c1")?.position).toBe("top");
    render(<CaptionControl {...props} debounceMs={0} />);
    // The new editor shows the flushed draft, not the old saved clip.
    expect(screen.getByRole("radio", { name: "Top" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: "Middle" }));
    await new Promise((r) => setTimeout(r, 20));
    release();
    await waitFor(() => expect(order).toEqual(["start:top", "end:top", "start:middle", "end:middle"]));
  });

  it("is read-only for a discarded clip", () => {
    setup({ ...clipWith({}), status: "discarded" } as unknown as Clip);
    expect(screen.getByText("This clip was discarded. Restore it to edit captions.")).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("groups words by caption and seeks the player to a group", () => {
    const { seekClip } = setup(clipWith({}));
    const groups = screen.getAllByRole("listitem");
    expect(groups.length).toBe(2);
    expect(within(groups[0]).getByRole("button", { name: "there." })).toBeInTheDocument();
    fireEvent.click(within(groups[1]).getByRole("button", { name: /^Play from/ }));
    expect(seekClip).toHaveBeenCalledWith(0.8);
  });

  it("publishes the draft to the store at once for the preview", () => {
    const { store } = setup(clipWith({}));
    fireEvent.click(screen.getByRole("radio", { name: "Middle" }));
    expect(store.getDraft("c1")?.position).toBe("middle");
  });

  it("saves in order and shows a plain error", async () => {
    let fail = true;
    const { saved } = setup(clipWith({}), {
      setCaptions: vi.fn(async (_c, _r, _id, captions: ClipCaptions) => {
        if (fail) throw new Error("network");
        saved.push(captions);
        return clipWith(captions);
      }),
    });
    fireEvent.click(screen.getByRole("switch", { name: "Show captions" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Captions could not be saved.");
    fail = false;
    fireEvent.click(screen.getByRole("switch", { name: "Show captions" }));
    await waitFor(() => expect(saved).toHaveLength(1));
  });

  it("says plainly when the font cannot load", async () => {
    render(
      <CaptionControl
        clientId="k"
        recordingId="r1"
        clip={clipWith({})}
        words={WORDS}
        segments={SEGMENTS}
        store={createCaptionsStore()}
        onClipChange={vi.fn()}
        api={{ setCaptions: vi.fn(), clearCaptions: vi.fn() }}
        loadFonts={() => Promise.reject(new Error("x"))}
      />,
    );
    expect(await screen.findByText(/caption font could not load/)).toBeInTheDocument();
  });
});

describe("wordGroups", () => {
  it("leaves out words in removed pauses", () => {
    const clip = { ...clipWith({}), keep_segments: [[10, 10.7], [11.6, 14]] } as unknown as Clip;
    const ids = wordGroups(clip, WORDS, SEGMENTS).flatMap((g) => g.words.map((w) => w.i));
    expect(ids).not.toContain(52);
    expect(ids).toContain(50);
  });
});

describe("CaptionOverlay", () => {
  it("draws the cue at the playhead with the shared renderer and follows time without React renders", async () => {
    const reframeStore = createReframeStore();
    reframeStore.setPlayer({ sourceTime: 10.1, videoWidth: 1920, videoHeight: 1080 });
    const captionsStore = createCaptionsStore();
    render(
      <div style={{ width: 640, height: 360 }}>
        <CaptionOverlay
          clip={clipWith({ style: "clean" })}
          words={WORDS}
          segments={SEGMENTS}
          reframeStore={reframeStore}
          captionsStore={captionsStore}
          loadFonts={() => Promise.resolve()}
        />
      </div>,
    );
    const preview = await screen.findByTestId("caption-preview");
    const canvas = preview.querySelector("canvas")!;
    expect(canvas.dataset.cue).toBe("0");
    expect(ctx.calls).toContain("fill:Hello");
    act(() => reframeStore.setPlayer({ sourceTime: 11.3, videoWidth: 1920, videoHeight: 1080 }));
    expect(canvas.dataset.cue).toBe("1");
    expect(ctx.calls).toContain("fill:This");
    act(() => captionsStore.setDraft("c1", { ...clipWith({}).captions as unknown as ClipCaptions, enabled: false }));
    expect(screen.queryByTestId("caption-preview")).toBeNull();
  });
});

describe("clip caption geometry", () => {
  it("keeps the clip's words only", () => {
    expect(clipCaptionWords({ start_seconds: 10.5, end_seconds: 11.2 }, WORDS).map((w) => w.i)).toEqual([51, 52]);
  });

  it("maps the output frame onto the crop window, and past the video for pad", () => {
    const crop = centreCrop(1920, 1080, "9:16");
    const frame = outputFrameOnScreen(crop, 0, { width: 640, height: 360 }, { width: 1080, height: 1920 });
    expect(frame.height).toBeCloseTo(360, 6);
    expect(frame.left + frame.width / 2).toBeCloseTo(320, 0);
    const pad = centreCrop(1080, 1920, "16:9");
    const padded = outputFrameOnScreen(pad, 0, { width: 640, height: 360 }, { width: 1920, height: 1080 });
    expect(Math.abs(padded.width - 640)).toBeLessThan(3);
    expect(Math.abs(padded.top)).toBeLessThan(2);
  });
});
