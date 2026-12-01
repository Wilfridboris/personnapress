"use client";

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { Captions, Play, RotateCcw } from "lucide-react";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import { timelineForClip } from "@/lib/clipping/clipTimeline";
import { parseClipCrop } from "@/lib/clipping/reframe/cropPath";
import { mapSourceRangeToClip } from "@/lib/clipping/timeline";
import type { TranscriptSegment, TranscriptWord } from "@/lib/clipping/transcriptionApi";
import { captionsApi, type CaptionsApi } from "@/lib/clipping/captions/captionsApi";
import type { CaptionsStore } from "@/lib/clipping/captions/captionsStore";
import { clipCaptionWords } from "@/lib/clipping/captions/clipCaptions";
import { truncateCodePoints } from "@/lib/clipping/captions/model";
import { fixedRatioMeasurer, layoutCaptions, type CaptionLayout, type CaptionWordInput } from "@/lib/clipping/captions/layout";
import {
  CAPTION_MAX_CORRECTION_CHARS,
  CAPTION_POSITIONS,
  CAPTION_SIZES,
  cleanCaptionText,
  correctionsWithin,
  defaultCaptions,
  parseClipCaptions,
  type CaptionPosition,
  type CaptionSize,
  type CaptionStyleId,
  type ClipCaptions,
} from "@/lib/clipping/captions/model";
import { createCanvasMeasurer, drawCue, type CaptionContext } from "@/lib/clipping/captions/render";
import { CAPTION_STYLE_LIST } from "@/lib/clipping/captions/styles";
import { formatClipTime } from "@/lib/clipping/playback";
import { useCaptionFonts, type FontState } from "./CaptionOverlay";

const SAVE_ERROR = "Captions could not be saved. Check your connection and try again.";
const FONT_ERROR = "The caption font could not load, so the preview is unavailable. Reload the page to try again.";
const POSITION_LABELS: Record<CaptionPosition, string> = { top: "Top", middle: "Middle", bottom: "Bottom" };
const SIZE_LABELS: Record<CaptionSize, string> = { small: "Small", medium: "Medium", large: "Large" };
const SAMPLE_LINE = "Watch this part";

interface CaptionControlProps {
  clientId: string;
  recordingId: string;
  clip: Clip;
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  store: CaptionsStore;
  onClipChange: (clip: Clip) => void;
  /** Seek the player to a clip time (selecting a caption group). */
  seekClip?: (clipTime: number) => void;
  api?: CaptionsApi;
  loadFonts?: () => Promise<void>;
  /** Wait after the last change before saving, in milliseconds. */
  debounceMs?: number;
}

interface WordGroup {
  start: number;
  words: { i: number; text: string }[];
}

/**
 * Groups of the clip's spoken words for the editor, one per caption cue of the
 * uncorrected layout (stable while the user edits). Every kept word is listed,
 * including words a correction hides; words in removed pauses are left out.
 */
export function wordGroups(clip: Clip, words: readonly TranscriptWord[], segments: readonly TranscriptSegment[]): WordGroup[] {
  const timeline = timelineForClip(clip);
  const clipWords: CaptionWordInput[] = clipCaptionWords(clip, words).filter(
    (w) => w.end >= w.start && mapSourceRangeToClip(timeline, { start: w.start, end: w.end }).length > 0,
  );
  if (clipWords.length === 0) return [];
  const aspect = parseClipCrop(clip.crop)?.aspect ?? "9:16";
  const layout: CaptionLayout = layoutCaptions({
    words: clipWords,
    segmentStarts: segments.map((s) => s.first_word),
    captions: { ...defaultCaptions(), corrections: {} },
    timeline,
    output: aspect === "16:9" ? { width: 1920, height: 1080 } : aspect === "1:1" ? { width: 1080, height: 1080 } : { width: 1080, height: 1920 },
    aspect,
    measure: fixedRatioMeasurer(),
  });
  const starts = layout.cues.map((c) => ({ i: c.lines[0].words[0].i, start: c.start }));
  const groups: WordGroup[] = starts.map((s) => ({ start: s.start, words: [] }));
  let g = 0;
  for (const w of clipWords) {
    while (g + 1 < starts.length && w.i >= starts[g + 1].i) g += 1;
    groups[g]?.words.push({ i: w.i, text: w.text });
  }
  return groups.filter((x) => x.words.length > 0);
}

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

/** A preset drawn by the real renderer on a sample line, over a light and a dark half. */
function StyleSample({ style, fonts }: { style: CaptionStyleId; fonts: FontState }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useLayoutEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d") as (CaptionContext & { fillRect(...a: number[]): void }) | null | undefined;
    if (!canvas || !ctx || fonts !== "ready") return;
    const W = 480;
    const H = 120;
    canvas.width = W;
    canvas.height = H;
    ctx.fillStyle = "#F4F1EA";
    ctx.fillRect(0, 0, W / 2, H);
    ctx.fillStyle = "#1C1C1C";
    ctx.fillRect(W / 2, 0, W / 2, H);
    const words = SAMPLE_LINE.split(" ").map((text, k) => ({ i: k, start: k * 0.4, end: k * 0.4 + 0.3, text }));
    const layout = layoutCaptions({
      words,
      captions: { style, position: "middle", size: "medium", uppercase: CAPTION_STYLE_LIST.find((s) => s.id === style)!.uppercase, corrections: {} },
      timeline: { trim: { start: 0, end: 2 }, pieces: [{ sourceStart: 0, sourceEnd: 2, clipStart: 0, clipEnd: 2 }], duration: 2 },
      output: { width: W, height: H },
      aspect: "16:9",
      measure: createCanvasMeasurer(ctx),
    });
    const cue = layout.cues[0];
    if (cue) drawCue(ctx, { ...layout, cues: [{ ...cue, fontPx: cue.fontPx }] }, cue, 0.5);
  }, [style, fonts]);
  return <canvas ref={ref} aria-hidden="true" className="block h-auto w-full bg-graphite" width={480} height={120} />;
}

/**
 * Caption settings and word corrections for one clip (Story 31.8): on or off,
 * a style picked from presets drawn by the real renderer, position, size and
 * capitals, and a word editor grouped by caption. Changes show in the player
 * preview at once (through the captions store) and save debounced, in order.
 * Mounted with `key={clip.id}`.
 */
export function CaptionControl({
  clientId,
  recordingId,
  clip,
  words,
  segments,
  store,
  onClipChange,
  seekClip,
  api = captionsApi,
  loadFonts,
  debounceMs = 500,
}: CaptionControlProps) {
  const headingId = useId();
  const styleId = useId();
  const positionId = useId();
  const sizeId = useId();
  const wordsId = useId();
  const fonts = useCaptionFonts(loadFonts);
  const draft = useSyncExternalStore(store.subscribe, () => store.getDraft(clip.id), () => undefined);
  const saved = useMemo(() => parseClipCaptions(clip.captions), [clip.captions]);
  const current = draft ?? saved ?? defaultCaptions();
  const [saving, setSaving] = useState(0);
  const [line, setLine] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [editText, setEditText] = useState("");
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);
  const clipRef = useRef(clip);
  const onChangeRef = useRef(onClipChange);
  const groups = useMemo(() => wordGroups(clip, words, segments), [clip, words, segments]);
  // Corrections are kept for every word in the trim range (the server's rule), also words in removed pauses.
  const rangeWordIds = useMemo(() => clipCaptionWords(clip, words).map((w) => w.i), [clip, words]);
  const wordRefs = useRef(new Map<number, HTMLButtonElement>());
  // After an edit closes, focus returns to the word (set in the handler, applied after the next render).
  const focusWordRef = useRef<number | null>(null);
  const setFocusWord = (i: number) => {
    focusWordRef.current = i;
  };
  useEffect(() => {
    const i = focusWordRef.current;
    if (i === null) return;
    focusWordRef.current = null;
    wordRefs.current.get(i)?.focus();
  });

  useEffect(() => {
    clipRef.current = clip;
    onChangeRef.current = onClipChange;
  });

  useEffect(() => {
    mountedRef.current = true;
    const id = clip.id;
    return () => {
      mountedRef.current = false;
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
        // Flush a pending change rather than lose it; the save clears the draft when it lands.
        const pending = store.getDraft(id);
        if (pending) void persist(id, pending);
      }
    };
    // `persist` reads only refs and stable props.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clip.id, store]);

  /** Saves run one at a time, in order; the saved clip always reaches the workspace. */
  function persist(id: string, next: ClipCaptions): Promise<void> {
    setSaving((n) => n + 1);
    setError(null);
    return store.enqueue(id, async () => {
      try {
        const updated = await api.setCaptions(clientId, recordingId, id, next);
        onChangeRef.current(updated);
        // Drop the draft only when nothing newer is waiting.
        if (store.getDraft(id) === next) store.setDraft(id, undefined);
        if (mountedRef.current) setLine(next.enabled ? "Captions saved." : "Captions are off.");
      } catch (err) {
        if (store.getDraft(id) === next) store.setDraft(id, undefined);
        if (mountedRef.current) {
          setLine(null);
          setError(err instanceof APIError && err.message ? err.message : SAVE_ERROR);
        }
      } finally {
        if (mountedRef.current) setSaving((n) => n - 1);
      }
    });
  }

  function change(patch: Partial<ClipCaptions>, immediate = false) {
    const id = clip.id;
    const next: ClipCaptions = {
      ...current,
      ...patch,
      v: 1,
      // Until the transcript has loaded, keep every stored correction as it is.
      corrections:
        rangeWordIds.length > 0
          ? correctionsWithin(patch.corrections ?? current.corrections, rangeWordIds)
          : (patch.corrections ?? current.corrections),
    };
    setLine(null);
    store.setDraft(id, next);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = null;
    if (immediate) {
      void persist(id, next);
      return;
    }
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      const latest = store.getDraft(id);
      if (latest) void persist(id, latest);
    }, debounceMs);
  }

  function startEdit(i: number, shown: string) {
    setEditing(i);
    setEditText(shown);
  }

  function commitEdit(i: number, original: string) {
    const text = truncateCodePoints(cleanCaptionText(editText), CAPTION_MAX_CORRECTION_CHARS);
    const corrections = { ...current.corrections };
    if (text === original) delete corrections[String(i)];
    else corrections[String(i)] = text;
    setEditing(null);
    setFocusWord(i);
    change({ corrections }, true);
  }

  function cancelEdit(i: number) {
    setEditing(null);
    setFocusWord(i);
  }

  function revert(i: number) {
    const corrections = { ...current.corrections };
    delete corrections[String(i)];
    setEditing(null);
    setFocusWord(i);
    change({ corrections }, true);
  }

  const correctedCount = Object.keys(current.corrections).filter((k) => rangeWordIds.includes(Number(k))).length;
  const status =
    fonts === "failed"
      ? FONT_ERROR
      : saving > 0
        ? "Saving captions."
        : (line ?? (current.enabled ? `Captions on. ${correctedCount} ${correctedCount === 1 ? "word" : "words"} corrected.` : "Captions are off."));
  const buttonBase =
    "inline-flex min-h-11 items-center justify-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50";
  const styleIds = CAPTION_STYLE_LIST.map((s) => s.id);
  if (clip.status === "discarded") {
    return (
      <section
        aria-labelledby={headingId}
        className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
      >
        <div className="flex items-start gap-4">
          <Captions className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
          <div className="min-w-0 flex-1">
            <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
              Captions
            </h2>
            <p className="mt-2 text-sm text-pretty text-graphite">This clip was discarded. Restore it to edit captions.</p>
          </div>
        </div>
      </section>
    );
  }
  const switchClass =
    "relative inline-flex h-7 w-12 shrink-0 items-center border-[1.5px] border-ink bg-paper transition-colors aria-checked:bg-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2";
  const knobClass = (on: boolean) =>
    `inline-block size-4 border-[1.5px] border-ink transition-transform motion-reduce:transition-none ${on ? "translate-x-6 bg-paper" : "translate-x-1 bg-ink"}`;

  return (
    <section
      aria-labelledby={headingId}
      className="max-w-xl border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <div className="flex items-start gap-4">
        <Captions className="mt-0.5 size-6 shrink-0 text-ink" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
            Captions
          </h2>

          <label className="mt-4 flex min-h-11 cursor-pointer items-center justify-between gap-4">
            <span className="text-sm font-medium text-ink">Show captions</span>
            <button
              type="button"
              role="switch"
              aria-checked={current.enabled}
              onClick={() => change({ enabled: !current.enabled }, true)}
              className={`${switchClass} -my-2 p-0 before:absolute before:-inset-2 before:content-['']`}
            >
              <span className={knobClass(current.enabled)} />
            </button>
          </label>

          <p id={styleId} className="mt-4 text-sm font-medium text-ink">
            Style
          </p>
          <div
            role="radiogroup"
            aria-labelledby={styleId}
            onKeyDown={radioKeys(styleIds, current.style, (s) => pickStyle(s))}
            className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2"
          >
            {CAPTION_STYLE_LIST.map((s) => (
              <button
                key={s.id}
                type="button"
                role="radio"
                aria-checked={current.style === s.id}
                aria-describedby={`${styleId}-${s.id}`}
                tabIndex={current.style === s.id ? 0 : -1}
                onClick={() => pickStyle(s.id)}
                className="flex flex-col border-[1.5px] border-ink bg-paper p-2 text-left text-ink transition-colors hover:bg-ink/5 aria-checked:bg-ink aria-checked:text-paper aria-checked:hover:bg-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
              >
                <StyleSample style={s.id} fonts={fonts} />
                <span className="mt-2 text-sm font-semibold">{s.label}</span>
                <span id={`${styleId}-${s.id}`} className="text-xs text-pretty opacity-80">
                  {s.description}
                </span>
              </button>
            ))}
          </div>

          <p id={positionId} className="mt-4 text-sm font-medium text-ink">
            Position
          </p>
          <div
            role="radiogroup"
            aria-labelledby={positionId}
            onKeyDown={radioKeys(CAPTION_POSITIONS, current.position, (p) => change({ position: p }))}
            className="mt-2 flex flex-wrap gap-2"
          >
            {CAPTION_POSITIONS.map((p) => (
              <button
                key={p}
                type="button"
                role="radio"
                aria-checked={current.position === p}
                tabIndex={current.position === p ? 0 : -1}
                onClick={() => change({ position: p })}
                className={`${buttonBase} bg-paper text-ink aria-checked:bg-ink aria-checked:text-paper`}
              >
                {POSITION_LABELS[p]}
              </button>
            ))}
          </div>

          <p id={sizeId} className="mt-4 text-sm font-medium text-ink">
            Size
          </p>
          <div
            role="radiogroup"
            aria-labelledby={sizeId}
            onKeyDown={radioKeys(CAPTION_SIZES, current.size, (z) => change({ size: z }))}
            className="mt-2 flex flex-wrap gap-2"
          >
            {CAPTION_SIZES.map((z) => (
              <button
                key={z}
                type="button"
                role="radio"
                aria-checked={current.size === z}
                tabIndex={current.size === z ? 0 : -1}
                onClick={() => change({ size: z })}
                className={`${buttonBase} bg-paper text-ink aria-checked:bg-ink aria-checked:text-paper`}
              >
                {SIZE_LABELS[z]}
              </button>
            ))}
          </div>

          <label className="mt-4 flex min-h-11 cursor-pointer items-center justify-between gap-4">
            <span className="text-sm font-medium text-ink">Capital letters</span>
            <button
              type="button"
              role="switch"
              aria-checked={current.uppercase}
              onClick={() => change({ uppercase: !current.uppercase })}
              className={`${switchClass} -my-2 p-0 before:absolute before:-inset-2 before:content-['']`}
            >
              <span className={knobClass(current.uppercase)} />
            </button>
          </label>

          <div className="mt-6 flex flex-wrap items-baseline justify-between gap-2">
            <h3 id={wordsId} className="text-base font-semibold text-ink">
              Words
            </h3>
            {correctedCount > 0 && (
              <button
                type="button"
                onClick={() => change({ corrections: {} }, true)}
                className={`${buttonBase} bg-paper text-ink`}
              >
                <RotateCcw className="size-4" aria-hidden="true" />
                Undo all corrections
              </button>
            )}
          </div>
          <p className="mt-1 text-sm text-pretty text-graphite">
            Select a word to correct it. Enter saves, Escape cancels. Leave it empty to hide the word. Timing stays the same.
          </p>
          {groups.length === 0 ? (
            <p className="mt-3 text-sm text-graphite">No spoken words in this clip yet.</p>
          ) : (
            <ol aria-labelledby={wordsId} className="mt-3 max-h-96 space-y-3 overflow-y-auto pr-1">
              {groups.map((group) => (
                <li key={group.words[0].i} className="border-l-4 border-ink pl-3">
                  <button
                    type="button"
                    onClick={() => seekClip?.(group.start)}
                    aria-label={`Play from ${formatClipTime(group.start)}`}
                    className="inline-flex min-h-11 items-center gap-1 font-mono text-xs text-graphite hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
                  >
                    <Play className="size-3" aria-hidden="true" />
                    {formatClipTime(group.start)}
                  </button>
                  <div className="flex flex-wrap gap-1">
                    {group.words.map((w) => {
                      const key = String(w.i);
                      const corrected = Object.prototype.hasOwnProperty.call(current.corrections, key);
                      const shown = corrected ? current.corrections[key] : w.text;
                      if (editing === w.i) {
                        return (
                          <span key={w.i} className="inline-flex flex-wrap items-center gap-1">
                            <input
                              autoFocus
                              value={editText}
                              maxLength={CAPTION_MAX_CORRECTION_CHARS * 2}
                              aria-label={`Correct "${w.text}"`}
                              onChange={(e) => setEditText(e.currentTarget.value)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  e.preventDefault();
                                  commitEdit(w.i, w.text);
                                } else if (e.key === "Escape") {
                                  e.preventDefault();
                                  cancelEdit(w.i);
                                }
                              }}
                              onBlur={() => setEditing((cur) => (cur === w.i ? null : cur))}
                              className="min-h-11 w-40 border-[1.5px] border-ink bg-white px-2 text-sm text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
                            />
                          </span>
                        );
                      }
                      return (
                        <span key={w.i} className="inline-flex items-center">
                        <button
                          ref={(el) => {
                            if (el) wordRefs.current.set(w.i, el);
                            else wordRefs.current.delete(w.i);
                          }}
                          type="button"
                          data-corrected={corrected || undefined}
                          aria-label={corrected ? `${shown || "hidden"}, corrected from ${w.text}` : undefined}
                          onClick={() => startEdit(w.i, shown)}
                          className={`min-h-11 min-w-11 px-2 text-sm transition-colors hover:bg-ink/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink ${
                            corrected ? "border-b-[3px] border-ink font-semibold" : ""
                          } ${corrected && !shown ? "text-graphite line-through" : "text-ink"}`}
                        >
                          {corrected && !shown ? w.text : shown}
                        </button>
                        {corrected && (
                          <button
                            type="button"
                            onClick={() => revert(w.i)}
                            aria-label={`Undo correction of ${w.text}`}
                            className="inline-flex size-11 items-center justify-center text-graphite transition-colors hover:bg-ink/5 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
                          >
                            <RotateCcw className="size-4" aria-hidden="true" />
                          </button>
                        )}
                        </span>
                      );
                    })}
                  </div>
                </li>
              ))}
            </ol>
          )}

          <p role="status" aria-live="polite" className="mt-4 line-clamp-2 max-w-full font-mono text-sm break-words text-graphite">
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

  function pickStyle(id: CaptionStyleId) {
    if (id === current.style) return;
    const style = CAPTION_STYLE_LIST.find((s) => s.id === id)!;
    change({ style: id, uppercase: style.uppercase });
  }
}
