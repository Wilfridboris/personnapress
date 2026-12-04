"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { FileVideo, RotateCcw } from "lucide-react";
import { APIError } from "@/lib/api";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  clipReviewApi,
  clipsApi,
  pauseCleanupApi,
  sortClipsForReview,
  type Clip,
  type ClipReviewApi,
  type ClipsApi,
  type PauseCleanupApi,
} from "@/lib/clipping/clipsApi";
import { computeFileFingerprint } from "@/lib/clipping/fingerprint";
import { recordingsApi, type RecordingsApi, type SourceRecording } from "@/lib/clipping/recordingsApi";
import {
  transcriptionApi,
  type TranscriptionApi,
  type TranscriptSegment,
  type TranscriptWord,
} from "@/lib/clipping/transcriptionApi";
import { ClipDetailsForm } from "./ClipDetailsForm";
import { ClipPlayer, type ClipPlayerHandle, type ClipPlayerOverlayContext } from "./ClipPlayer";
import { ClipReviewList } from "./ClipReviewList";
import { ClipSuggestionStatus } from "./ClipSuggestionStatus";
import { ClipTrimControl } from "./ClipTrimControl";
import { PauseCleanupControl } from "./PauseCleanupControl";
import { ReviewTranscript, type ReviewTranscriptHandle } from "./ReviewTranscript";

/** What the extension slots receive (31.7 reframe, 31.8 captions, 31.9 export). */
export interface ClipWorkspaceSlotContext {
  clip: Clip;
  /** The local recording, or null when it is not selected in this session. */
  file: File | null;
  /** Loaded transcript words (for captions). */
  words: readonly TranscriptWord[];
  /** Loaded transcript segments (31.8 natural caption breaks at `first_word`). */
  segments: readonly TranscriptSegment[];
  /** Seek the player to a clip time; does nothing while no player is shown. */
  seekClip: (clipTime: number) => void;
  /** Replace the clip in the workspace with a saved copy from the server. */
  onClipChange: (clip: Clip) => void;
}

export interface ClipReviewWorkspaceProps {
  clientId: string;
  recordingId: string;
  /** The recording file from `OpenRecording` in this session; without it the player asks for it. */
  file?: File | null;
  /** Called when the user selects the matching file inside the workspace. */
  onFileSelected?: (file: File) => void;
  /** Drawn over the video (31.7 crop overlay, 31.8 caption preview). */
  renderPlayerOverlay?: (ctx: ClipPlayerOverlayContext) => ReactNode;
  /** Extra clip settings under pause cleanup (31.7 reframe controls, 31.8 caption editor and styles). */
  renderClipSettings?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  /** Actions for the selected clip (31.9 export with Local or Cloud). */
  renderClipActions?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  clipsApi?: ClipsApi;
  reviewApi?: ClipReviewApi;
  cleanupApi?: PauseCleanupApi;
  transcriptApi?: TranscriptionApi;
  recordingApi?: RecordingsApi;
  fingerprint?: (file: Blob) => Promise<string>;
  /** Words per transcript request. */
  transcriptPageSize?: number;
  suggestionPollMs?: number;
}

const MISMATCH = "The file details do not match. Select the file again.";
const BUTTON =
  "inline-flex min-h-11 items-center gap-2 border-[1.5px] border-ink px-4 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50";
const PANEL = "border-[1.5px] border-ink bg-white p-4 sm:p-6";

type Load<T> = { state: "loading" } | { state: "error" } | { state: "ready"; value: T };

/**
 * Clip review workspace (Story 31.5): suggestion status and clip list, a
 * local-file player, trim, title and hook, pause cleanup, and a selectable
 * transcript. Story 31.12 mounts it on the Clips page inside the capability
 * gate. Without the file in this session everything that reads the server
 * still works and the player asks for the file (matched by fingerprint).
 */
export function ClipReviewWorkspace({
  clientId,
  recordingId,
  file = null,
  onFileSelected,
  renderPlayerOverlay,
  renderClipSettings,
  renderClipActions,
  clipsApi: listApi = clipsApi,
  reviewApi = clipReviewApi,
  cleanupApi = pauseCleanupApi,
  transcriptApi = transcriptionApi,
  recordingApi = recordingsApi,
  fingerprint = computeFileFingerprint,
  transcriptPageSize = 5000,
  suggestionPollMs,
}: ClipReviewWorkspaceProps) {
  const headingId = useId();
  const fileInputId = useId();
  const [recording, setRecording] = useState<SourceRecording | null>(null);
  const [clips, setClips] = useState<Load<Clip[]>>({ state: "loading" });
  const [words, setWords] = useState<TranscriptWord[]>([]);
  const [segments, setSegments] = useState<TranscriptSegment[]>([]);
  const [transcriptState, setTranscriptState] = useState<"loading" | "error" | "ready">("loading");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busyIds, setBusyIds] = useState<ReadonlySet<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const [localFile, setLocalFile] = useState<File | null>(file);
  const [fileError, setFileError] = useState<string | null>(null);
  const [checkingFile, setCheckingFile] = useState(false);
  const [recordingFailed, setRecordingFailed] = useState(false);
  const [recordingAttempt, setRecordingAttempt] = useState(0);
  const transcriptRef = useRef<ReviewTranscriptHandle>(null);
  // The player's imperative handle, kept in state (a callback ref) so slots never read a ref during render.
  const [player, setPlayer] = useState<ClipPlayerHandle | null>(null);
  const genRef = useRef(0);

  const [seenFile, setSeenFile] = useState(file);
  if (seenFile !== file) {
    setSeenFile(file);
    if (file) setLocalFile(file);
  }

  const loadClips = useCallback(() => {
    const gen = genRef.current;
    return listApi.listClips(clientId, recordingId).then(
      (list) => {
        if (gen !== genRef.current) return;
        const sorted = sortClipsForReview(list.clips);
        setClips({ state: "ready", value: sorted });
        setSelectedId((current) =>
          current && sorted.some((c) => c.id === current)
            ? current
            : ((sorted.find((c) => c.status !== "discarded") ?? sorted[0])?.id ?? null),
        );
      },
      () => {
        if (gen === genRef.current) setClips({ state: "error" });
      },
    );
  }, [listApi, clientId, recordingId]);

  const loadTranscript = useCallback(() => {
    const gen = genRef.current;
    /** Every page of the transcript (trim snapping needs the words around each clip). */
    const fetchAll = async () => {
      const all: TranscriptWord[] = [];
      const segs: TranscriptSegment[] = [];
      const seen = new Set<number>();
      let offset: number | null = 0;
      while (offset !== null && gen === genRef.current) {
        const page = await transcriptApi.transcript(clientId, recordingId, { offset, limit: transcriptPageSize });
        // A page that does not move forward ends the read (never loop).
        if (page.next_offset !== null && page.next_offset <= offset) throw new Error("transcript paging stalled");
        all.push(...page.words);
        for (const s of page.segments) {
          if (seen.has(s.first_word)) continue;
          seen.add(s.first_word);
          segs.push(s);
        }
        offset = page.next_offset;
      }
      return { all, segs };
    };
    return fetchAll().then(
      ({ all, segs }) => {
        if (gen !== genRef.current) return;
        setWords(all);
        setSegments(segs);
        setTranscriptState("ready");
      },
      () => {
        if (gen === genRef.current) setTranscriptState("error");
      },
    );
  }, [transcriptApi, clientId, recordingId, transcriptPageSize]);

  // Another recording starts from a clean slate (adjusted during render, not in the effect).
  const recordingKey = `${clientId}:${recordingId}`;
  const [seenRecording, setSeenRecording] = useState(recordingKey);
  if (seenRecording !== recordingKey) {
    setSeenRecording(recordingKey);
    setClips({ state: "loading" });
    setRecording(null);
    setWords([]);
    setSegments([]);
    setTranscriptState("loading");
    setSelectedId(null);
    setNotice(null);
    setLocalFile(file);
    setFileError(null);
    setBusyIds(new Set());
    setCheckingFile(false);
    setRecordingFailed(false);
  }

  useEffect(() => {
    genRef.current += 1;
    const gen = genRef.current;
    recordingApi
      .get(clientId, recordingId)
      .then(
        (r) => {
          if (gen === genRef.current) setRecording(r);
        },
        () => {
          if (gen === genRef.current) setRecordingFailed(true);
        },
      );
    void loadClips();
    void loadTranscript();
    return () => {
      genRef.current += 1;
    };
    // recordingAttempt: "Try again" after a failed recording read re-runs the loads.
  }, [recordingApi, clientId, recordingId, loadClips, loadTranscript, recordingAttempt]);

  const clipList = clips.state === "ready" ? clips.value : [];
  const selected = clipList.find((c) => c.id === selectedId) ?? null;

  function replaceClip(updated: Clip) {
    setClips((prev) => {
      if (prev.state !== "ready") return prev;
      const others = prev.value.filter((c) => c.id !== updated.id);
      return { state: "ready", value: sortClipsForReview([...others, updated]) };
    });
  }

  async function changeStatus(clip: Clip, action: "accept" | "discard" | "restore") {
    setBusyIds((s) => new Set(s).add(clip.id));
    setNotice(null);
    try {
      const updated = await reviewApi[action](clientId, recordingId, clip.id);
      replaceClip(updated);
      const verb = action === "accept" ? "accepted" : action === "discard" ? "discarded" : "restored";
      setNotice(`${updated.title} ${verb}.`);
    } catch (e) {
      setNotice(e instanceof APIError ? e.message : "That change could not be saved. Try again.");
    } finally {
      setBusyIds((s) => {
        const next = new Set(s);
        next.delete(clip.id);
        return next;
      });
    }
  }

  async function trim(start: number, end: number): Promise<Clip> {
    if (!selected) throw new Error("no clip");
    const updated = await reviewApi.trim(clientId, recordingId, selected.id, start, end);
    replaceClip(updated);
    return updated;
  }

  async function createFromWords(first: TranscriptWord, last: TranscriptWord) {
    const created = await reviewApi.createClip(clientId, recordingId, { first_word: first.i, last_word: last.i });
    replaceClip(created);
    setSelectedId(created.id);
    setNotice(`${created.title} made from the transcript.`);
  }

  async function selectFile(candidate: File) {
    if (!recording) return;
    setCheckingFile(true);
    setFileError(null);
    try {
      const fp = await fingerprint(candidate);
      if (fp !== recording.fingerprint) {
        setFileError(MISMATCH);
        return;
      }
      setLocalFile(candidate);
      onFileSelected?.(candidate);
    } catch {
      setFileError("The file could not be read. Select it again.");
    } finally {
      setCheckingFile(false);
    }
  }

  const slotContext: ClipWorkspaceSlotContext | null = selected
    ? {
        clip: selected,
        file: localFile,
        words,
        segments,
        onClipChange: replaceClip,
        seekClip: (t: number) => player?.seekClip(t),
      }
    : null;
  const discarded = selected?.status === "discarded";

  return (
    <section aria-labelledby={headingId} className="min-w-0">
      <h2 id={headingId} className="sr-only">
        Review clips
      </h2>
      <div className="grid min-w-0 gap-6 lg:grid-cols-[20rem_minmax(0,1fr)] 2xl:grid-cols-[20rem_minmax(0,1fr)_26rem]">
        {/* Clip list */}
        <div className="min-w-0 space-y-4">
          <ClipSuggestionStatus
            clientId={clientId}
            recordingId={recordingId}
            api={listApi}
            pollMs={suggestionPollMs}
            onComplete={() => void loadClips()}
          />
          <p role="status" aria-live="polite" className="font-mono text-sm text-graphite text-pretty">
            {notice ??
              (clips.state === "loading"
                ? "Loading clips."
                : clips.state === "ready"
                  ? clipList.length === 1
                    ? "1 clip."
                    : `${clipList.length} clips.`
                  : "")}
          </p>
          {clips.state === "error" && (
            <div role="alert" className="space-y-3 text-sm text-ink">
              <p>The clips could not be loaded.</p>
              <button
                type="button"
                onClick={() => {
                  setClips({ state: "loading" });
                  void loadClips();
                }}
                className={BUTTON + " bg-paper text-ink hover:bg-ink hover:text-paper"}
              >
                <RotateCcw className="size-4" aria-hidden="true" />
                Try again
              </button>
            </div>
          )}
          {clips.state === "ready" && clipList.length === 0 && (
            <EmptyState
              variant="inline"
              title="No clips yet."
              body="Find clips above, or select words in the transcript and choose Create clip."
            />
          )}
          {clipList.length > 0 && (
            <ClipReviewList
              clips={clipList}
              selectedId={selectedId}
              onSelect={(c) => setSelectedId(c.id)}
              onAccept={(c) => void changeStatus(c, "accept")}
              onDiscard={(c) => void changeStatus(c, "discard")}
              onRestore={(c) => void changeStatus(c, "restore")}
              busyIds={busyIds}
            />
          )}
        </div>

        {/* Player and editing of the selected clip */}
        <div className="min-w-0 space-y-6">
          <div className={PANEL} data-slot="player">
            {!selected ? (
              <p className="text-sm text-graphite">Choose a clip to preview it.</p>
            ) : localFile ? (
              <ClipPlayer
                ref={setPlayer}
                file={localFile}
                clip={selected}
                overlay={renderPlayerOverlay}
                onSourceTime={(t) => transcriptRef.current?.setPlayhead(t)}
              />
            ) : (
              <div className="space-y-3">
                <p className="text-sm text-ink text-pretty">
                  To preview clips, select the video file of this recording again. It stays on your computer.
                  {recording ? ` The file is ${recording.file_name}.` : ""}
                </p>
                <input
                  id={fileInputId}
                  type="file"
                  accept="video/*,.mp4,.mov,.webm,.mkv,.m4v"
                  className="sr-only"
                  disabled={!recording || checkingFile}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (f) void selectFile(f);
                  }}
                />
                <label
                  htmlFor={fileInputId}
                  aria-disabled={!recording || checkingFile}
                  className={
                    BUTTON +
                    " cursor-pointer bg-ink text-paper hover:bg-paper hover:text-ink has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ink has-[:focus-visible]:ring-offset-2" +
                    (!recording || checkingFile ? " pointer-events-none opacity-50" : "")
                  }
                >
                  <FileVideo className="size-4" aria-hidden="true" />
                  Select the video file
                </label>
                <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
                  {checkingFile ? "Checking the file." : ""}
                </p>
                {recordingFailed && (
                  <div role="alert" className="space-y-3 text-sm text-ink">
                    <p>The recording details could not be loaded, so the file cannot be checked.</p>
                    <button
                      type="button"
                      onClick={() => {
                        setRecordingFailed(false);
                        setRecordingAttempt((n) => n + 1);
                      }}
                      className={BUTTON + " bg-paper text-ink hover:bg-ink hover:text-paper"}
                    >
                      <RotateCcw className="size-4" aria-hidden="true" />
                      Load the recording again
                    </button>
                  </div>
                )}
                {fileError && (
                  <p role="alert" className="text-sm text-ink">
                    {fileError}
                  </p>
                )}
              </div>
            )}
          </div>

          {selected && (
            <>
              {discarded && (
                <p className="text-sm text-ink">This clip was discarded. Restore it to edit it.</p>
              )}
              <ClipTrimControl clip={selected} words={words} onSave={trim} disabled={discarded} />
              <div className={PANEL} data-slot="clip-settings">
                <h3 className="text-base font-semibold text-ink">Clip settings</h3>
                <div className="mt-4 space-y-6">
                  <ClipDetailsForm
                    clip={selected}
                    disabled={discarded}
                    onSave={async (text) => {
                      const updated = await reviewApi.updateText(clientId, recordingId, selected.id, text);
                      replaceClip(updated);
                      return updated;
                    }}
                  />
                  {!discarded && (
                    <PauseCleanupControl
                      clientId={clientId}
                      recordingId={recordingId}
                      clip={selected}
                      api={cleanupApi}
                      onChange={replaceClip}
                    />
                  )}
                  {slotContext && renderClipSettings?.(slotContext)}
                </div>
              </div>
              {slotContext && renderClipActions && <div data-slot="clip-actions">{renderClipActions(slotContext)}</div>}
            </>
          )}
        </div>

        {/* Transcript */}
        <div className="min-w-0 lg:col-span-2 2xl:col-span-1">
          {transcriptState === "error" ? (
            <div role="alert" className={PANEL + " space-y-3 text-sm text-ink"}>
              <p>The transcript could not be loaded.</p>
              <button
                type="button"
                onClick={() => {
                  setTranscriptState("loading");
                  void loadTranscript();
                }}
                className={BUTTON + " bg-paper text-ink hover:bg-ink hover:text-paper"}
              >
                <RotateCcw className="size-4" aria-hidden="true" />
                Try again
              </button>
            </div>
          ) : transcriptState === "loading" ? (
            <p role="status" aria-live="polite" className={PANEL + " font-mono text-sm text-graphite"}>
              Loading the transcript.
            </p>
          ) : (
            <ReviewTranscript
              ref={transcriptRef}
              words={words}
              segments={segments}
              selectedClip={selected}
              onCreate={createFromWords}
              onSetRange={(first, last) => trim(first.start, last.end)}
            />
          )}
        </div>
      </div>
    </section>
  );
}
