"use client";

import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { Clip } from "@/lib/clipping/clipsApi";
import { timelineForClip } from "@/lib/clipping/clipTimeline";
import { getClipOutputSpec } from "@/lib/clipping/outputSpec";
import type { ReframeStore } from "@/lib/clipping/reframe/reframeStore";
import { sourceToClipTime } from "@/lib/clipping/timeline";
import type { TranscriptSegment, TranscriptWord } from "@/lib/clipping/transcriptionApi";
import type { CaptionsStore } from "@/lib/clipping/captions/captionsStore";
import { layoutForClip, outputFrameOnScreen } from "@/lib/clipping/captions/clipCaptions";
import { loadCaptionFonts } from "@/lib/clipping/captions/fonts";
import { parseClipCaptions } from "@/lib/clipping/captions/model";
import { createCanvasMeasurer, drawCaptions, type CaptionContext } from "@/lib/clipping/captions/render";
import { previewCrop } from "../reframe/CropOverlay";

export type FontState = "loading" | "ready" | "failed";

/** Loads the bundled caption fonts on the main thread once; nothing is drawn before "ready". */
export function useCaptionFonts(load: () => Promise<void> = () => loadCaptionFonts()): FontState {
  const [state, setState] = useState<FontState>("loading");
  const loadRef = useRef(load);
  useEffect(() => {
    let live = true;
    loadRef.current().then(
      () => live && setState("ready"),
      () => live && setState("failed"),
    );
    return () => {
      live = false;
    };
  }, []);
  return state;
}

interface CaptionOverlayProps {
  clip: Clip;
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  reframeStore: ReframeStore;
  captionsStore: CaptionsStore;
  loadFonts?: () => Promise<void>;
}

/** Device pixel ratio for the preview canvas, capped so a big player stays cheap. */
const MAX_PIXEL_RATIO = 2;

/**
 * Live caption preview over the player (Story 31.8). It draws with the SAME
 * renderer as the export (`drawCaptions`) on a canvas laid over the exported
 * picture (the crop window from 31.7), scaled from output pixels to the screen,
 * so preview and export match by construction. It redraws from a store
 * listener as the playhead moves, never through a React render per frame.
 */
export const CaptionOverlay = memo(function CaptionOverlay({
  clip,
  words,
  segments,
  reframeStore,
  captionsStore,
  loadFonts,
}: CaptionOverlayProps) {
  const fonts = useCaptionFonts(loadFonts);
  const size = useSyncExternalStore(
    reframeStore.subscribePlayer,
    () => `${reframeStore.getPlayer().videoWidth}x${reframeStore.getPlayer().videoHeight}`,
    () => "0x0",
  );
  const cropDraft = useSyncExternalStore(
    reframeStore.subscribeDraft,
    () => reframeStore.getDraft(clip.id),
    () => undefined,
  );
  const draft = useSyncExternalStore(
    captionsStore.subscribe,
    () => captionsStore.getDraft(clip.id),
    () => undefined,
  );
  const [w, h] = size.split("x").map(Number);
  const crop = useMemo(() => previewCrop(clip, w, h, cropDraft), [clip, w, h, cropDraft]);
  const captions = useMemo(() => draft ?? parseClipCaptions(clip.captions), [draft, clip.captions]);
  const boxRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const layout = useMemo(() => {
    if (fonts !== "ready" || !crop || !captions?.enabled) return null;
    const scratch = typeof document !== "undefined" ? document.createElement("canvas").getContext("2d") : null;
    if (!scratch) return null;
    return layoutForClip({
      clip,
      captions,
      words,
      segments,
      aspect: crop.aspect,
      measure: createCanvasMeasurer(scratch as unknown as CaptionContext),
    });
  }, [fonts, crop, captions, clip, words, segments]);

  useLayoutEffect(() => {
    const box = boxRef.current;
    const canvas = canvasRef.current;
    if (!box || !canvas || !layout || !crop) return;
    const timeline = timelineForClip(clip);
    const ctx = canvas.getContext("2d") as unknown as (CaptionContext & { setTransform(...a: number[]): void; clearRect(...a: number[]): void }) | null;
    if (!ctx) return;
    const draw = () => {
      const sourceTime = reframeStore.getPlayer().sourceTime;
      const frame = outputFrameOnScreen(crop, sourceTime, { width: box.clientWidth, height: box.clientHeight }, layout.output);
      canvas.style.left = `${frame.left}px`;
      canvas.style.top = `${frame.top}px`;
      canvas.style.width = `${frame.width}px`;
      canvas.style.height = `${frame.height}px`;
      const ratio = Math.min(MAX_PIXEL_RATIO, typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1);
      const pw = Math.max(1, Math.round(frame.width * ratio));
      const ph = Math.max(1, Math.round(frame.height * ratio));
      if (canvas.width !== pw) canvas.width = pw;
      if (canvas.height !== ph) canvas.height = ph;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, pw, ph);
      const t = sourceToClipTime(timeline, sourceTime, true);
      const cue = t === null ? -1 : drawCaptions(ctx, layout, t, pw / layout.output.width);
      canvas.dataset.cue = String(cue);
    };
    draw();
    const unsubscribe = reframeStore.subscribePlayer(draw);
    // A resized player (window or panel) moves the picture while paused: redraw then too.
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => draw()) : null;
    observer?.observe(box);
    return () => {
      unsubscribe();
      observer?.disconnect();
    };
  }, [layout, crop, clip, reframeStore]);

  if (!layout || !crop) return null;
  const spec = getClipOutputSpec(crop.aspect, "1080p");
  return (
    <div ref={boxRef} data-testid="caption-preview" className="pointer-events-none absolute inset-0 overflow-hidden">
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        data-output={`${spec.width}x${spec.height}`}
        className="absolute"
      />
    </div>
  );
});
