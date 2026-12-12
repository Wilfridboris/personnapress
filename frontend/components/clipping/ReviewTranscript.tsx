"use client";

import {
  useEffect,
  useId,
  useImperativeHandle,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type Ref,
} from "react";
import { Plus, Scissors } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { APIError } from "@/lib/api";
import type { Clip } from "@/lib/clipping/clipsApi";
import { problemMessage, spanProblem, spanRange, wordAt, type WordSpan } from "@/lib/clipping/clipRange";
import { formatTimestamp, type TranscriptSegment, type TranscriptWord } from "@/lib/clipping/transcriptionApi";
import { DISCARDED_REASON } from "./ClipDetailsForm";
import { groupTranscriptLines } from "./TranscriptView";

/** Imperative playhead updates: no React render per frame. */
export interface ReviewTranscriptHandle {
  setPlayhead(sourceTime: number | null): void;
}

interface ReviewTranscriptProps {
  words: readonly TranscriptWord[];
  segments: readonly TranscriptSegment[];
  /** The clip being reviewed: its words are highlighted and "Set as clip range" applies to it. */
  selectedClip: Clip | null;
  /** Set the selected clip's range to an inclusive word span (word indexes `i`). */
  onSetRange: (firstWord: TranscriptWord, lastWord: TranscriptWord) => Promise<unknown>;
  /** Make a manual clip from an inclusive word span. */
  onCreate: (firstWord: TranscriptWord, lastWord: TranscriptWord) => Promise<unknown>;
  ref?: Ref<ReviewTranscriptHandle>;
}

/** Shown next to the other transcript action while one is saving. */
const TRANSCRIPT_BUSY_REASON = "Wait for the change to save.";

/**
 * Transcript with word selection (Story 31.5). One tab stop: a multi-select
 * listbox of words. Arrow keys move, Shift with arrows extends the selection,
 * Escape clears it; with a pointer, press and drag, or Shift and click. The
 * selection can become the selected clip's range or a new clip. The current
 * playback word is marked imperatively (`setPlayhead`), never by re-rendering
 * the list.
 */
export function ReviewTranscript({ words, segments, selectedClip, onSetRange, onCreate, ref }: ReviewTranscriptProps) {
  const baseId = useId();
  const headingId = useId();
  const [anchor, setAnchor] = useState<number | null>(null);
  const [focus, setFocus] = useState<number | null>(null);
  const [busy, setBusy] = useState<"range" | "create" | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const draggingRef = useRef(false);
  const currentRef = useRef<HTMLElement | null>(null);
  const currentIndexRef = useRef(-1);
  const wordsRef = useRef(words);
  useEffect(() => {
    wordsRef.current = words;
  }, [words]);

  const wordId = (position: number) => `${baseId}-w${position}`;

  useImperativeHandle(
    ref,
    () => ({
      setPlayhead(t) {
        const position = t === null ? -1 : wordAt(wordsRef.current, t);
        if (position === currentIndexRef.current) return; // throttled to word changes
        currentIndexRef.current = position;
        currentRef.current?.removeAttribute("data-current");
        const el = position >= 0 ? document.getElementById(wordId(position)) : null;
        el?.setAttribute("data-current", "true");
        currentRef.current = el;
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [baseId],
  );

  // Bring the selected clip's first word into view when another clip is chosen.
  const clipId = selectedClip?.id ?? null;
  const clipStart = selectedClip?.start_seconds ?? null;
  useEffect(() => {
    if (clipId === null || clipStart === null) return;
    const position = wordAt(wordsRef.current, clipStart);
    const el = position >= 0 ? document.getElementById(wordId(position)) : null;
    // Scroll the transcript box only: scrollIntoView would also scroll the
    // page, which jumped to the transcript on load (31.12 browser check).
    const box = el?.closest<HTMLElement>("[data-transcript-scroll]");
    if (el && box) {
      const top = el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
      if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - el.offsetHeight) {
        box.scrollTop = Math.max(0, top - box.clientHeight / 3);
      }
    } else {
      el?.scrollIntoView?.({ block: "nearest" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clipId]);

  const span: WordSpan | null =
    anchor !== null && focus !== null ? { first: Math.min(anchor, focus), last: Math.max(anchor, focus) } : null;
  const problem = span ? spanProblem(words, span) : null;
  const clipEditable = selectedClip !== null && selectedClip.status !== "discarded";
  const selectionReason = !span
    ? "Select words in the transcript first."
    : problem !== null
      ? "The selected words cannot make a clip."
      : undefined;
  const rangeReason =
    selectedClip === null
      ? "Choose a clip first."
      : selectedClip.status === "discarded"
        ? DISCARDED_REASON
        : selectionReason;
  const createReason = selectionReason;

  function select(position: number, extend: boolean) {
    setMessage(null);
    if (extend && anchor !== null) setFocus(position);
    else {
      setAnchor(position);
      setFocus(position);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (words.length === 0) return;
    const current = focus ?? -1;
    let next: number | null = null;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") next = Math.min(words.length - 1, current + 1);
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = Math.max(0, current - 1);
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = words.length - 1;
    else if (event.key === "Escape") {
      setAnchor(null);
      setFocus(null);
      return;
    }
    if (next === null) return;
    event.preventDefault();
    select(next, event.shiftKey);
    document.getElementById(wordId(next))?.scrollIntoView?.({ block: "nearest" });
  }

  function positionOf(event: PointerEvent<HTMLElement>): number | null {
    const target = (event.target as HTMLElement).closest?.("[data-pos]");
    const value = target?.getAttribute("data-pos");
    return value === null || value === undefined ? null : Number(value);
  }

  async function run(action: "range" | "create") {
    if (!span || problem || busy) return;
    if (action === "range" && !clipEditable) return;
    setBusy(action);
    setMessage(null);
    try {
      const first = words[span.first];
      const last = words[span.last];
      await (action === "range" ? onSetRange(first, last) : onCreate(first, last));
      setMessage(action === "range" ? "The clip now uses the selected words." : "A new clip was made from the selected words.");
      setAnchor(null);
      setFocus(null);
    } catch (e) {
      setMessage(e instanceof APIError ? e.message : "That change could not be saved. Try again.");
    } finally {
      setBusy(null);
    }
  }

  const lines = groupTranscriptLines(words as TranscriptWord[], segments as TranscriptSegment[]);
  const positionByIndex = new Map<number, number>();
  words.forEach((w, k) => positionByIndex.set(w.i, k));
  const inClip = (w: TranscriptWord) =>
    selectedClip !== null && w.start >= selectedClip.start_seconds && w.end <= selectedClip.end_seconds;

  const selectionLine = span
    ? problem
      ? problemMessage(problem)
      : `${span.last - span.first + 1} words selected, ${(spanRange(words, span).end - spanRange(words, span).start).toFixed(1)} seconds.`
    : "Select words to set a clip range or make a new clip.";

  return (
    <section aria-labelledby={headingId} className="border-[1.5px] border-ink bg-white p-4 sm:p-6">
      <h3 id={headingId} className="text-base font-semibold text-ink">
        Transcript
      </h3>
      <p role="status" aria-live="polite" className="mt-2 font-mono text-sm text-graphite text-pretty">
        {message ?? selectionLine}
      </p>
      <div className="mt-3 flex flex-wrap items-start gap-3">
        <Button
          type="button"
          variant="secondary"
          iconStart={Scissors}
          loading={busy === "range"}
          disabledReason={busy === "create" ? TRANSCRIPT_BUSY_REASON : rangeReason}
          onClick={() => void run("range")}
        >
          Set as clip range
        </Button>
        <Button
          type="button"
          variant="secondary"
          iconStart={Plus}
          loading={busy === "create"}
          disabledReason={busy === "range" ? TRANSCRIPT_BUSY_REASON : createReason}
          onClick={() => void run("create")}
        >
          Create clip
        </Button>
      </div>

      {words.length === 0 ? (
        <p className="mt-4 text-sm text-graphite">No words to show yet.</p>
      ) : (
        <div
          role="listbox"
          aria-multiselectable="true"
          aria-label="Transcript words"
          aria-activedescendant={focus !== null ? wordId(focus) : undefined}
          tabIndex={0}
          onKeyDown={onKeyDown}
          onPointerDown={(e) => {
            const p = positionOf(e);
            if (p === null) return;
            draggingRef.current = true;
            select(p, e.shiftKey);
          }}
          onPointerOver={(e) => {
            if (!draggingRef.current || (e.buttons & 1) === 0) return;
            const p = positionOf(e);
            if (p !== null && p !== focus) setFocus(p);
          }}
          onPointerUp={() => {
            draggingRef.current = false;
          }}
          data-transcript-scroll=""
          className="mt-4 max-h-[28rem] select-none overflow-y-auto border-[1.5px] border-ink bg-paper p-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2"
        >
          {lines.map((line) => (
            <div
              key={line.firstWord}
              role="group"
              aria-label={formatTimestamp(line.start)}
              className="grid grid-cols-[3.5rem_1fr] gap-2 py-1 [contain-intrinsic-size:auto_2.5rem] [content-visibility:auto]"
            >
              <span aria-hidden="true" className="pt-0.5 font-mono text-xs text-graphite tabular-nums">
                {formatTimestamp(line.start)}
              </span>
              <p className="text-sm leading-relaxed text-ink break-words">
                {line.words.map((w) => {
                  const position = positionByIndex.get(w.i) ?? -1;
                  if (position < 0) return <span key={w.i}>{w.text} </span>;
                  const selected = span !== null && position >= span.first && position <= span.last;
                  return (
                    <span key={w.i}>
                      <span
                        id={wordId(position)}
                        role="option"
                        aria-selected={selected}
                        data-pos={position}
                        data-in-clip={inClip(w) ? "true" : undefined}
                        className={
                          "cursor-pointer px-0.5 data-[current=true]:underline data-[current=true]:decoration-2 data-[in-clip=true]:bg-ink/10 " +
                          (selected ? "bg-ink text-paper" : "") +
                          (position === focus ? " outline outline-2 outline-ink" : "")
                        }
                      >
                        {w.text}
                      </span>{" "}
                    </span>
                  );
                })}
              </p>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
