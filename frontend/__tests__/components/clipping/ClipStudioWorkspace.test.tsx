/** Story 31.7: the studio workspace plugs reframe into the review workspace slots. */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { ReframeApi, ReframeWorker } from "@/lib/clipping/reframe/reframeApi";
import type { ClipPlayerOverlayContext } from "@/components/clipping/ClipPlayer";
import type { ClipWorkspaceSlotContext } from "@/components/clipping/ClipReviewWorkspace";

const CLIP = {
  id: "c1",
  recording_id: "r1",
  start_seconds: 10,
  end_seconds: 30,
  keep_segments: null,
  crop: null,
  updated_at: "a",
} as unknown as Clip;

const onClipChange = vi.fn();
const NO_WORDS: never[] = [];
const NO_SEGMENTS: never[] = [];
const seekClip = vi.fn();
let overlayCtx: ClipPlayerOverlayContext = {
  clip: CLIP,
  timeline: { trim: { start: 10, end: 30 }, pieces: [], duration: 20 },
  sourceTime: 10,
  clipTime: 0,
  videoWidth: 0,
  videoHeight: 0,
  playing: false,
};

vi.mock("@/components/clipping/ClipReviewWorkspace", () => ({
  ClipReviewWorkspace: (props: {
    renderPlayerOverlay: (ctx: ClipPlayerOverlayContext) => ReactNode;
    renderClipSettings: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  }) => (
    <div>
      <div data-testid="overlay-slot">{props.renderPlayerOverlay(overlayCtx)}</div>
      <div data-testid="settings-slot">
        {props.renderClipSettings({
          clip: CLIP,
          file: new File([], "t.mp4"),
          words: NO_WORDS,
          segments: NO_SEGMENTS,
          onClipChange,
          seekClip,
        })}
      </div>
    </div>
  ),
}));

describe("ClipStudioWorkspace", () => {
  it("feeds the player into the crop overlay, saves through the slot, and keeps extra slots", async () => {
    const { ClipStudioWorkspace } = await import("@/components/clipping/ClipStudioWorkspace");
    const saved = { ...CLIP, crop: { v: 1 }, updated_at: "b" } as unknown as Clip;
    const api: ReframeApi = { setCrop: vi.fn(async () => saved), clearCrop: vi.fn(async () => saved) };
    const terminate = vi.fn();
    const worker: ReframeWorker = { run: vi.fn(), terminate } as unknown as ReframeWorker;
    const loadReframeWorker = vi.fn(async () => worker);
    const props = {
      clientId: "k",
      recordingId: "r1",
      reframeApi: api,
      loadReframeWorker,
      loadCaptionFonts: () => Promise.resolve(),
      renderPlayerOverlay: () => <span data-testid="caption-overlay" />,
      renderClipSettings: () => <span data-testid="caption-settings" />,
    };
    const { rerender, unmount } = render(<ClipStudioWorkspace {...props} />);
    expect(screen.queryByTestId("crop-frame")).toBeNull();
    overlayCtx = { ...overlayCtx, videoWidth: 1920, videoHeight: 1080 };
    rerender(<ClipStudioWorkspace {...props} />);
    expect(await screen.findByTestId("crop-frame")).toHaveAttribute("data-fit", "crop");
    expect(screen.getByTestId("caption-overlay")).toBeInTheDocument();
    expect(screen.getByTestId("caption-settings")).toBeInTheDocument();
    // Story 31.8: the caption editor sits after the reframe control in the settings slot.
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual(["Vertical reframe", "Captions"]);
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    await waitFor(() => expect(onClipChange).toHaveBeenCalledWith(saved));
    await act(async () => unmount());
    expect(loadReframeWorker).not.toHaveBeenCalled();
  });
});
