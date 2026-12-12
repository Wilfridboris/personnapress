"use client";

import { useEffect, useRef, useState } from "react";
import { createReframeStore } from "@/lib/clipping/reframe/reframeStore";
import type { CaptionsApi } from "@/lib/clipping/captions/captionsApi";
import { createCaptionsStore } from "@/lib/clipping/captions/captionsStore";
import type { ReframeApi, ReframeWorker } from "@/lib/clipping/reframe/reframeApi";
import { ClipReviewWorkspace, type ClipReviewWorkspaceProps, type ClipWorkspaceSlotContext } from "./ClipReviewWorkspace";
import { CropOverlay, TimeBridge } from "./reframe/CropOverlay";
import { ReframeControl } from "./reframe/ReframeControl";
import { CaptionControl } from "./captions/CaptionControl";
import { CaptionOverlay } from "./captions/CaptionOverlay";
import { ClipExportPanel } from "./export/ClipExportPanel";
import { ClipCampaignAction } from "./export/ClipCampaignAction";
import type { ClippingSupport } from "@/lib/clipping/capabilities";
import type { ClipExportApi } from "@/lib/clipping/export/exportApi";
import type { ClipCampaignApi } from "@/lib/clipping/campaignApi";
import type { ExportWorker, RunClipExportOptions } from "@/lib/clipping/export/runExport";

export interface ClipStudioWorkspaceProps extends ClipReviewWorkspaceProps {
  reframeApi?: ReframeApi;
  loadReframeWorker?: () => Promise<ReframeWorker>;
  captionsApi?: CaptionsApi;
  /** Caption font loader (tests inject a fake; default loads the bundled fonts on the main thread). */
  loadCaptionFonts?: () => Promise<void>;
  /** The capability decision from `ClippingCapabilityGate` (31.9 picks the export target from it). */
  support?: ClippingSupport | null;
  exportApi?: ClipExportApi;
  /** Upload function (tests inject a fake; default is the resumable TUS upload). */
  exportUpload?: RunClipExportOptions["upload"];
  /** Clip to Campaign routes (31.10); injected in tests and the browser harness. */
  campaignApi?: ClipCampaignApi;
  /** The linked Campaign's title for the Post step (tests inject a fake). */
  loadCampaignTitle?: (campaignId: string) => Promise<string>;
}

/**
 * The clip editor as the Clips area mounts it (31.12, s41): the generic review
 * workspace (31.5) with each editing story plugged into its slots: the crop
 * overlay and the Reframe tab (31.7), the caption preview and the Captions tab
 * (31.8), the Export step (31.9) and the Post step with "Make a Campaign from
 * this clip" (31.10). Slots passed in props are rendered after the built-in ones.
 */
export function ClipStudioWorkspace({
  reframeApi,
  loadReframeWorker,
  captionsApi,
  loadCaptionFonts,
  support,
  exportApi,
  exportUpload,
  campaignApi,
  loadCampaignTitle,
  renderPlayerOverlay,
  renderReframe,
  renderCaptions,
  renderClipActions,
  renderClipPost,
  ...props
}: ClipStudioWorkspaceProps) {
  const [store] = useState(createReframeStore);
  const [captionsStore] = useState(createCaptionsStore);
  // The overlay slot has no transcript; keep the last words and segments the settings slot saw.
  const [transcript, setTranscript] = useState<Pick<ClipWorkspaceSlotContext, "words" | "segments">>({ words: [], segments: [] });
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
          <CaptionOverlay
            clip={ctx.clip}
            words={transcript.words}
            segments={transcript.segments}
            reframeStore={store}
            captionsStore={captionsStore}
            loadFonts={loadCaptionFonts}
          />
          {renderPlayerOverlay?.(ctx)}
        </>
      )}
      renderReframe={(ctx) => (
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
          {renderReframe?.(ctx)}
        </>
      )}
      renderCaptions={(ctx) => (
        <>
          <TranscriptBridge ctx={ctx} onChange={setTranscript} />
          <CaptionControl
            key={`captions-${ctx.clip.id}`}
            clientId={props.clientId}
            recordingId={props.recordingId}
            clip={ctx.clip}
            words={ctx.words}
            segments={ctx.segments}
            store={captionsStore}
            onClipChange={ctx.onClipChange}
            seekClip={ctx.seekClip}
            api={captionsApi}
            loadFonts={loadCaptionFonts}
          />
          {renderCaptions?.(ctx)}
        </>
      )}
      renderClipActions={(ctx) => (
        <>
          <ClipExportPanel
            key={`export-${ctx.clip.id}`}
            clientId={props.clientId}
            recordingId={props.recordingId}
            clip={ctx.clip}
            file={ctx.file}
            words={ctx.words}
            segments={ctx.segments}
            onClipChange={ctx.onClipChange}
            support={support}
            api={exportApi}
            upload={exportUpload}
            loadWorker={loadWorker as unknown as () => Promise<ExportWorker>}
          />
          {renderClipActions?.(ctx)}
        </>
      )}
      renderClipPost={(ctx) => (
        <>
          <ClipCampaignAction
            key={`campaign-${ctx.clip.id}`}
            clientId={props.clientId}
            recordingId={props.recordingId}
            clip={ctx.clip}
            onClipChange={ctx.onClipChange}
            api={campaignApi}
            loadCampaignTitle={loadCampaignTitle}
            onShowExport={ctx.goToStep ? () => ctx.goToStep?.(5) : undefined}
          />
          {renderClipPost?.(ctx)}
        </>
      )}
    />
  );
}

/** Hands the loaded transcript from the settings slot to the player overlay (renders nothing). */
function TranscriptBridge({
  ctx,
  onChange,
}: {
  ctx: ClipWorkspaceSlotContext;
  onChange: (next: Pick<ClipWorkspaceSlotContext, "words" | "segments">) => void;
}) {
  const { words, segments } = ctx;
  useEffect(() => {
    onChange({ words, segments });
  }, [words, segments, onChange]);
  return null;
}
