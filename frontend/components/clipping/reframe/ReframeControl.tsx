"use client";

import { useEffect, useId, useRef, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { Crop } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import { timelineForClip } from "@/lib/clipping/clipTimeline";
import { ClippingError } from "@/lib/clipping/engine";
import { CLIP_ASPECTS, type ClipAspect } from "@/lib/clipping/outputSpec";
import {
  cropCentreAt,
  cropWidthFraction,
  clampCentre,
  fitFor,
  parseClipCrop,
  type ClipCrop,
} from "@/lib/clipping/reframe/cropPath";
import {
  ASPECT_LABELS,
  reframeApi,
  reframeLine,
  type ReframeApi,
  type ReframeWorker,
} from "@/lib/clipping/reframe/reframeApi";
import type { ReframeStore } from "@/lib/clipping/reframe/reframeStore";
import { planReframeSamples } from "@/lib/clipping/reframe/smoothing";
import { sourceRangesForClip } from "@/lib/clipping/timeline";
import { previewCrop } from "./CropOverlay";

const SAVE_ERROR = "The crop could not be saved. Check your connection and try again.";
/** The reason next to Analyse faces while no recording file is loaded (the file banner offers it). */
export const ANALYSE_NEEDS_FILE = "Analyse faces needs the recording file.";
/** The reason next to every reframe control of a discarded clip. */
export const REFRAME_NEEDS_CLIP = "Reframe needs a clip that is not discarded.";
const ANALYSIS_ERROR = "Face analysis stopped. The saved crop is unchanged. Try again.";

async function loadDefaultWorker(): Promise<ReframeWorker> {
  const { createMediaWorkerClient } = await import("@/lib/clipping/client");
  return createMediaWorkerClient();
}

interface ReframeControlProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  file: File | null;
  store: ReframeStore;
  onClipChange: (clip: Clip) => void;
  api?: ReframeApi;
  /**
   * The media worker. `ClipStudioWorkspace` passes one shared for the whole
   * workspace (and terminates it); without it the control makes its own and
   * terminates it on unmount.
   */
  loadWorker?: () => Promise<ReframeWorker>;
  /** Wait after the last slider step before saving, in milliseconds. */
  debounceMs?: number;
}

/** The crop for another aspect: a path keeps its subject centres (clamped at evaluation); pad and none drop it. */
export function withAspect(base: ClipCrop, aspect: ClipAspect): ClipCrop {
  const fit = fitFor(base.source.width, base.source.height, aspect);
  if (fit !== "crop") {
    return { ...base, aspect, fit, mode: "auto", path: [], manual_x: null, analysis: { status: "not_needed", detector: null } };
  }
  const analysis = base.analysis?.status === "not_needed" ? null : base.analysis;
  return { ...base, aspect, fit, analysis };
}

const percent = (x: number) => Math.round(x * 100);

/** Arrow keys move the choice inside a radio group (one tab stop, roving focus). */
function radioKeys<T>(options: readonly T[], current: T, choose: (next: T) => void) {
  return (event: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const index = Math.max(0, options.indexOf(current));
    const next = options[(index + step + options.length) % options.length];
    choose(next);
    const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]');
    buttons[options.indexOf(next)]?.focus();
  };
}

/**
 * Vertical reframe settings for one clip (Story 31.7): target aspect, Analyse
 * (face analysis in the media worker, cancellable, bounded status line), Auto
 * or Manual, and a keyboard slider for the manual position. Dragging on the
 * player overlay also sets the manual position; this panel saves it. The
 * manual position wins at export and is labelled as such. Mounted with
 * `key={clip.id}`, so a different clip gets a fresh control.
 */
export function ReframeControl({
  clientId,
  recordingId,
  clip,
  file,
  store,
  onClipChange,
  api = reframeApi,
  loadWorker,
  debounceMs = 400,
}: ReframeControlProps) {
  const headingId = useId();
  const aspectId = useId();
  const modeId = useId();
  const sliderId = useId();
  const editReasonId = useId();
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [line, setLine] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(0);
  const controllerRef = useRef<AbortController | null>(null);
  const ownWorkerRef = useRef<ReframeWorker | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const chainRef = useRef<Promise<void>>(Promise.resolve());
  const mountedRef = useRef(true);
  const clipRef = useRef(clip);
  const onChangeRef = useRef(onClipChange);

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
  const saved = parseClipCrop(clip.crop);
  const shown = previewCrop(clip, w, h, draft);
  // Re-renders only when the whole percent changes, not every frame.
  const playheadPercent = useSyncExternalStore(
    store.subscribePlayer,
    () => (shown && shown.fit === "crop" ? percent(cropCentreAt(shown, store.getPlayer().sourceTime)) : 50),
    () => 50,
  );

  useEffect(() => {
    clipRef.current = clip;
    onChangeRef.current = onClipChange;
  });

  useEffect(() => {
    mountedRef.current = true;
    const id = clip.id;
    return () => {
      mountedRef.current = false;
      controllerRef.current?.abort();
      controllerRef.current = null;
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = null;
      store.setDraft(id, undefined);
      ownWorkerRef.current?.terminate();
      ownWorkerRef.current = null;
    };
  }, [clip.id, store]);

  function cancelPendingSlide() {
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
  }

  /**
   * Saves run one at a time, in order, so an older change never lands after a
   * newer one. The saved clip always reaches the workspace (it replaces the
   * clip by id), also after this control unmounted.
   */
  function save(next: ClipCrop | null, successLine: string | null = null): Promise<void> {
    const id = clipRef.current.id;
    setSaving((n) => n + 1);
    setError(null);
    const run = async () => {
      try {
        const updated = next
          ? await api.setCrop(clientId, recordingId, id, next)
          : await api.clearCrop(clientId, recordingId, id);
        onChangeRef.current(updated);
        if (mountedRef.current) setLine(successLine);
      } catch (err) {
        if (mountedRef.current) setError(err instanceof APIError && err.message ? err.message : SAVE_ERROR);
      } finally {
        store.setDraft(id, undefined);
        if (mountedRef.current) setSaving((n) => n - 1);
      }
    };
    chainRef.current = chainRef.current.then(run);
    return chainRef.current;
  }

  useEffect(
    () =>
      store.onCommit((clipId, x) => {
        if (clipId !== clipRef.current.id) return;
        const player = store.getPlayer();
        const base = previewCrop(clipRef.current, player.videoWidth, player.videoHeight, undefined);
        if (!base || base.fit !== "crop") {
          store.setDraft(clipId, undefined);
          return;
        }
        cancelPendingSlide();
        void save({ ...base, mode: "manual", manual_x: x });
      }),
    // `save` reads only refs and stable props.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [store],
  );

  async function analyse() {
    if (!file || busy) return;
    cancelPendingSlide();
    const controller = new AbortController();
    controllerRef.current = controller;
    setBusy(true);
    setProgress(0);
    setError(null);
    setLine(null);
    const aspect = saved?.aspect ?? "9:16";
    try {
      let worker: ReframeWorker;
      if (loadWorker) worker = await loadWorker();
      else worker = ownWorkerRef.current ?? (ownWorkerRef.current = await loadDefaultWorker());
      const timestamps = planReframeSamples(sourceRangesForClip(timelineForClip(clip)));
      const result = await worker.run(
        "analyze-reframe",
        { file, timestamps, aspect },
        { signal: controller.signal, onProgress: (f) => setProgress(f) },
      );
      if (controller.signal.aborted || !mountedRef.current) return;
      const latest = parseClipCrop(clipRef.current.crop);
      const keepManual = result.crop.fit === "crop" ? (latest?.manual_x ?? null) : null;
      const next: ClipCrop = { ...result.crop, mode: "auto", manual_x: keepManual };
      await save(next, reframeLine(next, result.people));
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof ClippingError && err.code === "aborted") {
        setLine("Analysis cancelled. The saved crop is unchanged.");
      } else {
        setError(err instanceof ClippingError ? `${err.message} ${ANALYSIS_ERROR}` : ANALYSIS_ERROR);
      }
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      if (mountedRef.current) setBusy(false);
    }
  }

  function chooseAspect(aspect: ClipAspect) {
    if (!shown || aspect === shown.aspect) return;
    cancelPendingSlide();
    void save(withAspect({ ...shown, mode: saved?.mode ?? "auto", manual_x: saved?.manual_x ?? null }, aspect));
  }

  function chooseMode(mode: "auto" | "manual") {
    if (!shown || shown.fit !== "crop" || mode === (saved?.mode ?? "auto")) return;
    cancelPendingSlide();
    if (mode === "auto") {
      void save({ ...shown, mode: "auto", manual_x: saved?.manual_x ?? null });
      return;
    }
    const x = saved?.manual_x ?? cropCentreAt(shown, store.getPlayer().sourceTime);
    void save({ ...shown, mode: "manual", manual_x: x });
  }

  function slide(value: number) {
    if (!shown || shown.fit !== "crop") return;
    const fraction = cropWidthFraction(shown.source.width, shown.source.height, shown.aspect);
    const x = Math.round(clampCentre(value / 100, fraction) * 1000) / 1000;
    const id = clip.id;
    store.setDraft(id, x);
    cancelPendingSlide();
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      // Built from the latest saved clip when the timer fires, not from this render.
      const player = store.getPlayer();
      const base = previewCrop(clipRef.current, player.videoWidth, player.videoHeight, undefined);
      if (!base || base.fit !== "crop") {
        store.setDraft(id, undefined);
        return;
      }
      void save({ ...base, mode: "manual", manual_x: x });
    }, debounceMs);
  }

  function reset() {
    cancelPendingSlide();
    void save(null);
  }

  // The live region changes at most every 10 percent during analysis.
  const status = busy
    ? `Analysing faces. ${Math.floor(progress * 10) * 10} percent.`
    : saving > 0
      ? "Saving the crop."
      : (line ?? (saved ? reframeLine(saved) : shown && shown.fit !== "crop" ? reframeLine(shown) : reframeLine(null)));
  const cropping = shown?.fit === "crop";
  const mode = saved?.mode ?? "auto";
  const aspect = shown?.aspect ?? "9:16";
  const sliderValue = draft !== undefined ? percent(draft) : playheadPercent;
  const discarded = clip.status === "discarded";
  const disabledEdit = !shown || busy || discarded;
  // One reason line for the shape and position choices and the slider while they cannot be used.
  const editReason = discarded
    ? REFRAME_NEEDS_CLIP
    : busy
      ? "Wait for face analysis to finish."
      : !shown
        ? file
          ? "Load the video in the player, or analyse faces, to set a position."
          : "Reframe needs the recording file."
        : null;
  const editDescribedBy = editReason ? editReasonId : undefined;
  const savingReason = saving > 0 ? "Wait for the crop to save." : undefined;
  const buttonBase =
    "inline-flex min-h-11 items-center justify-center border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 aria-disabled:cursor-not-allowed aria-disabled:opacity-50";
  const modes = ["auto", "manual"] as const;

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <Crop className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h3 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Vertical reframe
          </h3>

          <p id={aspectId} className="mt-4 text-sm font-medium text-ink">
            Shape
          </p>
          <div
            role="radiogroup"
            aria-labelledby={aspectId}
            onKeyDown={(e) => !disabledEdit && radioKeys(CLIP_ASPECTS, aspect, chooseAspect)(e)}
            className="mt-2 flex flex-wrap gap-2"
          >
            {CLIP_ASPECTS.map((a) => (
              <button
                key={a}
                type="button"
                role="radio"
                aria-checked={aspect === a}
                tabIndex={aspect === a ? 0 : -1}
                aria-disabled={disabledEdit || undefined}
                aria-describedby={editDescribedBy}
                onClick={() => !disabledEdit && chooseAspect(a)}
                className={`${buttonBase} bg-paper text-ink aria-checked:bg-ink aria-checked:text-paper`}
              >
                {ASPECT_LABELS[a]}
              </button>
            ))}
          </div>

          <div className="mt-4 flex flex-wrap items-start gap-2">
            {busy ? (
              <Button type="button" variant="secondary" onClick={() => controllerRef.current?.abort()}>
                Cancel analysis
              </Button>
            ) : (
              <Button
                type="button"
                variant="secondary"
                onClick={() => void analyse()}
                disabledReason={discarded ? REFRAME_NEEDS_CLIP : !file ? ANALYSE_NEEDS_FILE : savingReason}
              >
                Analyse faces
              </Button>
            )}
            {saved && !busy && (
              <Button type="button" variant="quiet" onClick={reset} disabledReason={discarded ? REFRAME_NEEDS_CLIP : savingReason}>
                Reset crop
              </Button>
            )}
          </div>
          {editReason && (
            <p id={editReasonId} className="mt-2 text-sm text-pretty text-graphite">
              {editReason}
            </p>
          )}

          {cropping && (
            <>
              <p id={modeId} className="mt-4 text-sm font-medium text-ink">
                Position
              </p>
              <div
                role="radiogroup"
                aria-labelledby={modeId}
                onKeyDown={(e) => !disabledEdit && radioKeys(modes, mode, chooseMode)(e)}
                className="mt-2 flex flex-wrap gap-2"
              >
                {modes.map((m) => (
                  <button
                    key={m}
                    type="button"
                    role="radio"
                    aria-checked={mode === m}
                    tabIndex={mode === m ? 0 : -1}
                    aria-disabled={disabledEdit || undefined}
                    aria-describedby={editDescribedBy}
                    onClick={() => !disabledEdit && chooseMode(m)}
                    className={`${buttonBase} bg-paper text-ink aria-checked:bg-ink aria-checked:text-paper`}
                  >
                    {m === "auto" ? "Auto, follow the speaker" : "Manual, fixed position"}
                  </button>
                ))}
              </div>

              <div className="mt-4">
                <div className="flex items-baseline justify-between gap-4">
                  <label htmlFor={sliderId} className="text-sm font-medium text-ink">
                    Crop position
                  </label>
                  <span aria-hidden="true" className="font-mono text-sm text-ink">
                    {sliderValue} percent
                  </span>
                </div>
                <input
                  id={sliderId}
                  type="range"
                  min={0}
                  max={100}
                  step={1}
                  value={sliderValue}
                  aria-disabled={disabledEdit || undefined}
                  aria-describedby={editDescribedBy}
                  aria-valuetext={`Crop centre ${sliderValue} percent from the left`}
                  onChange={(e) => !disabledEdit && slide(Number(e.currentTarget.value))}
                  className="mt-2 h-11 w-full cursor-pointer aria-disabled:cursor-not-allowed aria-disabled:opacity-50 accent-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
                />
                <p className="text-sm text-pretty text-graphite">
                  Moving the slider, or dragging on the video, sets a fixed position.
                </p>
              </div>
              {mode === "manual" && (
                <p className="mt-3 border-l-4 border-ink pl-3 text-sm font-medium text-pretty text-ink">
                  Manual position is used at export, in place of the automatic path.
                </p>
              )}
            </>
          )}

          <p
            role="status"
            aria-live="polite"
            className="mt-4 max-w-full font-mono text-sm break-words text-graphite"
          >
            {status}
          </p>
          {error && (
            <p role="alert" className="mt-3 text-sm text-pretty text-ink">
              {error}
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
