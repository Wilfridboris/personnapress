/** Story 31.7, s41: the studio workspace plugs reframe, captions, export and post into the review workspace slots. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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

const goToStep = vi.fn();
const slotCtx = (): ClipWorkspaceSlotContext => ({
  clip: CLIP,
  file: new File([], "t.mp4"),
  words: NO_WORDS,
  segments: NO_SEGMENTS,
  onClipChange,
  seekClip,
  goToStep,
});

type Slot = (ctx: ClipWorkspaceSlotContext) => ReactNode;
vi.mock("@/components/clipping/ClipReviewWorkspace", () => ({
  ClipReviewWorkspace: (props: {
    renderPlayerOverlay: (ctx: ClipPlayerOverlayContext) => ReactNode;
    renderReframe: Slot;
    renderCaptions: Slot;
    renderClipSettings?: Slot;
    renderClipPost: Slot;
  }) => (
    <div>
      <div data-testid="overlay-slot">{props.renderPlayerOverlay(overlayCtx)}</div>
      <div data-testid="reframe-slot">{props.renderReframe(slotCtx())}</div>
      <div data-testid="captions-slot">{props.renderCaptions(slotCtx())}</div>
      <div data-testid="settings-slot">{props.renderClipSettings?.(slotCtx())}</div>
      <div data-testid="post-slot">{props.renderClipPost(slotCtx())}</div>
    </div>
  ),
}));

// Imported once here, after the mock (a dynamic import inside the test timed out on a cold cache).
import { ClipStudioWorkspace } from "@/components/clipping/ClipStudioWorkspace";

describe("ClipStudioWorkspace", () => {
  it("feeds the player into the crop overlay, saves through the slot, and keeps extra slots", async () => {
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
      loadCampaignTitle: async () => "Spring launch",
    };
    const client = new QueryClient();
    const ui = () => (
      <QueryClientProvider client={client}>
        <ClipStudioWorkspace {...props} />
      </QueryClientProvider>
    );
    const { rerender, unmount } = render(ui());
    expect(screen.queryByTestId("crop-frame")).toBeNull();
    overlayCtx = { ...overlayCtx, videoWidth: 1920, videoHeight: 1080 };
    rerender(ui());
    expect(await screen.findByTestId("crop-frame")).toHaveAttribute("data-fit", "crop");
    expect(screen.getByTestId("caption-overlay")).toBeInTheDocument();
    expect(screen.getByTestId("caption-settings")).toBeInTheDocument();
    // s41: reframe and captions each fill their own Edit tab.
    expect(within(screen.getByTestId("reframe-slot")).getByRole("heading", { name: "Vertical reframe" })).toBeTruthy();
    expect(within(screen.getByTestId("captions-slot")).getByRole("heading", { name: "Captions" })).toBeTruthy();
    // The Post step: a clip without an export offers the way to the Export step.
    const post = within(screen.getByTestId("post-slot"));
    expect(post.getByText("Export the clip first.")).toBeTruthy();
    fireEvent.click(post.getByRole("button", { name: "Go to Export" }));
    expect(goToStep).toHaveBeenCalledWith(5);
    fireEvent.click(screen.getByRole("radio", { name: "1:1 square" }));
    await waitFor(() => expect(onClipChange).toHaveBeenCalledWith(saved));
    await act(async () => unmount());
    expect(loadReframeWorker).not.toHaveBeenCalled();
  });
});
