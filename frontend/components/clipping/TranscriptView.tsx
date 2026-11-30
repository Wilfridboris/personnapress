"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { ChevronDown, RotateCcw } from "lucide-react";
import {
  formatTimestamp,
  transcriptionApi,
  type TranscriptionApi,
  type TranscriptSegment,
  type TranscriptWord,
} from "@/lib/clipping/transcriptionApi";

interface TranscriptViewProps {
  clientId: string;
  recordingId: string;
  api?: TranscriptionApi;
  /** Words per request. */
  pageSize?: number;
}

export interface TranscriptLine {
  start: number;
  firstWord: number;
  words: TranscriptWord[];
}

/** Words without segments are grouped into lines of this many words. */
const WORDS_PER_LINE = 24;

/** Group words into lines at segment starts (or every WORDS_PER_LINE words). */
export function groupTranscriptLines(words: TranscriptWord[], segments: TranscriptSegment[]): TranscriptLine[] {
  const starts = new Set(segments.map((s) => s.first_word));
  const lines: TranscriptLine[] = [];
  for (const word of words) {
    const current = lines[lines.length - 1];
    const breakHere =
      !current ||
      (starts.size > 0 ? starts.has(word.i) : current.words.length >= WORDS_PER_LINE);
    if (breakHere) lines.push({ start: word.start, firstWord: word.i, words: [word] });
    else current.words.push(word);
  }
  return lines;
}

/**
 * Read-only transcript with timestamps (Story 31.3). Later stories (31.5 word
 * selection, 31.8 caption corrections) extend it; it only reads here.
 */
export function TranscriptView({ clientId, recordingId, api = transcriptionApi, pageSize = 2000 }: TranscriptViewProps) {
  const headingId = useId();
  const [words, setWords] = useState<TranscriptWord[]>([]);
  const [segments, setSegments] = useState<TranscriptSegment[]>([]);
  const [nextOffset, setNextOffset] = useState<number | null>(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [total, setTotal] = useState<number | null>(null);
  /** Bumped per recording and on unmount; older responses are ignored. */
  const genRef = useRef(0);
  const lineRef = useRef<HTMLParagraphElement>(null);

  const load = useCallback(
    async (gen: number, offset: number, replace: boolean) => {
      setLoading(true);
      setError(null);
      try {
        const page = await api.transcript(clientId, recordingId, { offset, limit: pageSize });
        if (gen !== genRef.current) return;
        setWords((prev) => (replace ? page.words : [...prev, ...page.words]));
        setSegments((prev) => {
          const seen = new Set((replace ? [] : prev).map((s) => s.first_word));
          return [...(replace ? [] : prev), ...page.segments.filter((s) => !seen.has(s.first_word))];
        });
        setNextOffset(page.next_offset);
        // "Show more" disappears after the last page: keep focus in the section.
        if (!replace && page.next_offset === null) lineRef.current?.focus();
        setTotal(page.word_count);
      } catch {
        if (gen === genRef.current) setError("The transcript could not be loaded. Try again.");
      } finally {
        if (gen === genRef.current) setLoading(false);
      }
    },
    [api, clientId, recordingId, pageSize],
  );

  useEffect(() => {
    const gen = ++genRef.current;
    void load(gen, 0, true);
    return () => {
      genRef.current += 1;
    };
  }, [load]);

  const lines = groupTranscriptLines(words, segments);

  return (
    <section
      aria-labelledby={headingId}
      className="border-[1.5px] border-ink bg-white p-6 shadow-[4px_4px_0px_#111111] sm:p-8"
    >
      <h2 id={headingId} className="text-xl font-semibold tracking-tight text-balance text-ink">
        Transcript
      </h2>
      <p
        ref={lineRef}
        tabIndex={-1}
        role="status"
        aria-live="polite"
        className="mt-3 max-w-full truncate font-mono text-sm text-graphite focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink"
      >
        {loading
          ? "Loading the transcript."
          : total === null
            ? ""
            : total === 0
              ? "No speech was found in this recording."
              : `Showing ${words.length.toLocaleString("en-US")} of ${total.toLocaleString("en-US")} words.`}
      </p>

      {lines.length > 0 && (
        <ol className="mt-6 space-y-4">
          {lines.map((line) => (
            <li key={line.firstWord} className="grid grid-cols-[4.5rem_1fr] gap-3">
              <span className="pt-0.5 font-mono text-xs text-graphite tabular-nums">
                <time dateTime={`PT${Math.floor(line.start)}S`}>{formatTimestamp(line.start)}</time>
              </span>
              <p className="text-sm text-pretty text-ink">{line.words.map((w) => w.text).join(" ")}</p>
            </li>
          ))}
        </ol>
      )}

      {error && (
        <p role="alert" className="mt-4 text-sm text-ink">
          {error}
        </p>
      )}

      {(nextOffset !== null && words.length > 0) || error ? (
        <button
          type="button"
          disabled={loading}
          onClick={() =>
            void load(
              genRef.current,
              error && words.length === 0 ? 0 : (nextOffset ?? 0),
              error !== null && words.length === 0,
            )
          }
          className="mt-6 inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink bg-paper px-4 text-sm font-medium text-ink transition-colors hover:bg-ink hover:text-paper focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"
        >
          {error ? (
            <RotateCcw className="size-4" aria-hidden="true" />
          ) : (
            <ChevronDown className="size-4" aria-hidden="true" />
          )}
          {error ? "Try again" : "Show more"}
        </button>
      ) : null}
    </section>
  );
}
