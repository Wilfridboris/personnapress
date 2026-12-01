"use client";

import { useEffect, useRef, useState } from "react";
import { createReframeStore } from "@/lib/clipping/reframe/reframeStore";
import type { ReframeApi, ReframeWorker } from "@/lib/clipping/reframe/reframeApi";
import { ClipReviewWorkspace, type ClipReviewWorkspaceProps } from "./ClipReviewWorkspace";
import { CropOverlay, TimeBridge } from "./reframe/CropOverlay";
import { ReframeControl } from "./reframe/ReframeControl";

export interface ClipStudioWorkspaceProps extends ClipReviewWorkspaceProps {
  reframeApi?: ReframeApi;
  loadReframeWorker?: () => Promise<ReframeWorker>;
}

/**
 * The clip editor as the Clips area mounts it (31.12): the generic review
 * workspace (31.5) with each editing story plugged into its slots. 31.7 adds
 * the crop overlay and the reframe settings here; 31.8 adds its caption
 * preview to the overlay and its editor to the settings, and 31.9 its export
 * panel to `renderClipActions`, alongside these. Slots passed in props are
 * rendered after the built-in ones.
 */
export function ClipStudioWorkspace({
  reframeApi,
  loadReframeWorker,
  renderPlayerOverlay,
  renderClipSettings,
  ...props
}: ClipStudioWorkspaceProps) {
  const [store] = useState(createReframeStore);
  // One media worker for the whole workspace: switching clips keeps the loaded detector files cached.
  const workerRef = useRef<Promise<ReframeWorker> | null>(null);
  useEffect(
    () => () => {
      void workerRef.current?.then((w) => w.terminate()).catch(() => {});
      workerRef.current = null;
    },
    [],
  );
  const loadWorker = () => {
    if (!workerRef.current) {
      const load =
        loadReframeWorker ??
        (async () => (await import("@/lib/clipping/client")).createMediaWorkerClient() as ReframeWorker);
      workerRef.current = load().catch((err) => {
        workerRef.current = null;
        throw err;
      });
    }
    return workerRef.current;
  };
  return (
    <ClipReviewWorkspace
      {...props}
      renderPlayerOverlay={(ctx) => (
        <>
          <TimeBridge store={store} ctx={ctx} />
          <CropOverlay clip={ctx.clip} store={store} />
          {renderPlayerOverlay?.(ctx)}
        </>
      )}
      renderClipSettings={(ctx) => (
        <>
          <ReframeControl
            key={ctx.clip.id}
            clientId={props.clientId}
            recordingId={props.recordingId}
            clip={ctx.clip}
            file={ctx.file}
            store={store}
            onClipChange={ctx.onClipChange}
            api={reframeApi}
            loadWorker={loadWorker}
          />
          {renderClipSettings?.(ctx)}
        </>
      )}
    />
  );
}
