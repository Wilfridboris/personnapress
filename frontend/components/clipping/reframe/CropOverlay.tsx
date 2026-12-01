"use client";

import { memo, useLayoutEffect, useMemo, useRef, useSyncExternalStore, type PointerEvent } from "react";
import type { Clip } from "@/lib/clipping/clipsApi";
import type { ClipPlayerOverlayContext } from "../ClipPlayer";
import {
  centreCrop,
  clampCentre,
  cropRectAt,
  cropWidthFraction,
  parseClipCrop,
  type ClipCrop,
} from "@/lib/clipping/reframe/cropPath";
import type { ReframeStore } from "@/lib/clipping/reframe/reframeStore";

/**
 * Publishes the playhead and video size into the reframe store. It renders
 * nothing; it is the only part of the overlay that re-renders every frame.
 */
export function TimeBridge({ store, ctx }: { store: ReframeStore; ctx: ClipPlayerOverlayContext }) {
  const { sourceTime, videoWidth, videoHeight } = ctx;
  useLayoutEffect(() => {
    store.setPlayer({ sourceTime, videoWidth, videoHeight });
  }, [store, sourceTime, videoWidth, videoHeight]);
  return null;
}

/** The crop the preview shows: the saved crop, a centre crop when none is saved, and a live drag on top. */
export function previewCrop(clip: Clip, width: number, height: number, draft: number | undefined): ClipCrop | null {
  const saved = parseClipCrop(clip.crop);
  const base = saved ?? (width > 0 && height > 0 ? centreCrop(width, height, "9:16") : null);
  if (!base || draft === undefined || base.fit !== "crop") return base;
  return { ...base, mode: "manual", manual_x: draft };
}

interface CropOverlayProps {
  clip: Clip;
  store: ReframeStore;
}

/**
 * The kept area drawn over the player (Story 31.7): a frame around what the
 * export keeps, everything outside dimmed. It follows the auto path while the
 * video plays by setting its position from a store listener, so the frame
 * never makes React render per frame. Dragging sets a fixed manual position,
 * which the settings panel saves (the slider there is the keyboard way).
 */
export const CropOverlay = memo(function CropOverlay({ clip, store }: CropOverlayProps) {
  const size = useSyncExternalStore(
    store.subscribePlayer,
    () => `${store.getPlayer().videoWidth}x${store.getPlayer().videoHeight}`,
    () => "0x0",
  );
  const draft = useSyncExternalStore(
    store.subscribeDraft,
    () => store.getDraft(clip.id),
    () => undefined,
  );
  const [w, h] = size.split("x").map(Number);
  // Stable between renders, so the player listener is not re-subscribed on every pointer move.
  const crop = useMemo(() => previewCrop(clip, w, h, draft), [clip, w, h, draft]);
  const boxRef = useRef<HTMLDivElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const draggingRef = useRef(false);

  useLayoutEffect(() => {
    const box = boxRef.current;
    const frame = frameRef.current;
    if (!box || !frame || !crop) return;
    const place = () => {
      const rect = cropRectAt(crop, store.getPlayer().sourceTime);
      const cw = box.clientWidth;
      const ch = box.clientHeight;
      const scale = Math.min(cw / crop.source.width, ch / crop.source.height) || 0;
      const ox = (cw - crop.source.width * scale) / 2;
      const oy = (ch - crop.source.height * scale) / 2;
      frame.style.left = `${ox + rect.x * scale}px`;
      frame.style.top = `${oy + rect.y * scale}px`;
      frame.style.width = `${rect.width * scale}px`;
      frame.style.height = `${rect.height * scale}px`;
      frame.dataset.cropX = String(rect.x);
    };
    place();
    return store.subscribePlayer(place);
  }, [crop, store]);

  if (!crop) return null;
  const cropping = crop.fit === "crop";

  function fractionAt(event: PointerEvent<HTMLDivElement>): number {
    const box = event.currentTarget.getBoundingClientRect();
    const scale = Math.min(box.width / crop!.source.width, box.height / crop!.source.height) || 1;
    const left = box.left + (box.width - crop!.source.width * scale) / 2;
    const x = (event.clientX - left) / (crop!.source.width * scale);
    const fraction = cropWidthFraction(crop!.source.width, crop!.source.height, crop!.aspect);
    return Math.round(clampCentre(x, fraction) * 1000) / 1000;
  }

  return (
    <div
      ref={boxRef}
      data-testid="crop-overlay"
      className={`absolute inset-0 select-none ${cropping ? "cursor-ew-resize touch-none" : "pointer-events-none"}`}
      onPointerDown={(e) => {
        if (!cropping) return;
        draggingRef.current = true;
        e.currentTarget.setPointerCapture?.(e.pointerId);
        store.setDraft(clip.id, fractionAt(e));
      }}
      onPointerMove={(e) => {
        if (draggingRef.current) store.setDraft(clip.id, fractionAt(e));
      }}
      onPointerUp={(e) => {
        if (!draggingRef.current) return;
        draggingRef.current = false;
        store.commit(clip.id, fractionAt(e));
      }}
      onPointerCancel={() => {
        draggingRef.current = false;
        store.setDraft(clip.id, undefined);
      }}
      onLostPointerCapture={() => {
        if (!draggingRef.current) return;
        draggingRef.current = false;
        store.setDraft(clip.id, undefined);
      }}
    >
      <div
        ref={frameRef}
        data-testid="crop-frame"
        data-mode={crop.mode}
        data-fit={crop.fit}
        className={`absolute ${cropping ? "border-2 border-paper shadow-[0_0_0_9999px_rgba(17,17,17,0.6)]" : "border-2 border-dashed border-paper"}`}
      >
        <span className="absolute top-0 left-0 bg-ink px-1.5 py-0.5 font-mono text-xs text-paper">
          {!cropping ? `${crop.aspect} whole frame` : crop.mode === "manual" ? `${crop.aspect} manual` : `${crop.aspect} auto`}
        </span>
      </div>
    </div>
  );
});
