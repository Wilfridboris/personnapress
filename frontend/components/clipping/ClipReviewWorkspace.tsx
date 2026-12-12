"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, ArrowRight, RotateCcw } from "lucide-react";
import { APIError } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { TabPanel, Tabs, type TabItem } from "@/components/ui/Tabs";
import {
  clipReviewApi,
  clipsApi,
  pauseCleanupApi,
  sortClipsByGroup,
  type Clip,
  type ClipReviewApi,
  type ClipsApi,
  type PauseCleanupApi,
  type RestoreTarget,
} from "@/lib/clipping/clipsApi";
import type { FileHandleStore } from "@/lib/clipping/fileHandles";
import { computeFileFingerprint } from "@/lib/clipping/fingerprint";
import type { WorkspaceStep } from "@/lib/clipping/library";
import { recordingsApi, type RecordingsApi, type SourceRecording } from "@/lib/clipping/recordingsApi";
import {
  transcriptionApi,
  type TranscriptionApi,
  type TranscriptSegment,
  type TranscriptWord,
} from "@/lib/clipping/transcriptionApi";
import { ClipDetailsForm, DISCARDED_REASON } from "./ClipDetailsForm";
import { ClipPlayer, type ClipPlayerHandle, type ClipPlayerOverlayContext } from "./ClipPlayer";
import { ClipReviewList } from "./ClipReviewList";
import { ClipTrimControl } from "./ClipTrimControl";
import { FileNeededBanner } from "./FileNeededBanner";
import { PauseCleanupControl } from "./PauseCleanupControl";
import { ReviewTranscript, type ReviewTranscriptHandle } from "./ReviewTranscript";

/** What the extension slots receive (31.7 reframe, 31.8 captions, 31.9 export, s41 post). */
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
  /** s41: show another step of the workspace (for example Export from Post). */
  goToStep?: (step: WorkspaceStep) => void;
}

/** What the recording page needs to know to tell its step (s41). */
export interface ClipReviewState {
  /** Null while the clips load or could not be loaded. */
  clipCount: number | null;
  selected: Clip | null;
}

export interface ClipReviewWorkspaceProps {
  clientId: string;
  recordingId: string;
  /** The recording file from `OpenRecording` in this session; without it the banner asks for it. */
  file?: File | null;
  /** Called when the user selects the matching file inside the workspace. */
  onFileSelected?: (file: File) => void;
  /**
   * s41: the step to show: 3 Pick clips, 4 Edit, 5 Export, 6 Post. When not
   * given the workspace keeps its own step (Pick clips, then Edit once a clip
   * is chosen).
   */
  step?: WorkspaceStep;
  /** Called when the workspace moves to another step (a clip chosen, "Next: Export"). */
  onStepChange?: (step: WorkspaceStep) => void;
  /** Called when the clip count or the selected clip changes. */
  onReviewChange?: (state: ClipReviewState) => void;
  /** Load the clips again whenever this changes (a Find clips run finished). */
  clipsReloadKey?: number;
  /** The clip to select once the clips first load (the page's `?clip=`, so a reload returns to it). */
  initialClipId?: string | null;
  /** Drawn over the video (31.7 crop overlay, 31.8 caption preview). */
  renderPlayerOverlay?: (ctx: ClipPlayerOverlayContext) => ReactNode;
  /** The Reframe tab of the Edit step (31.7). */
  renderReframe?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  /** The Captions tab of the Edit step (31.8). */
  renderCaptions?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  /** Extra settings under the Edit tabs. */
  renderClipSettings?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  /** The Export step (31.9 export with Local or Cloud). */
  renderClipActions?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  /** The Post step (31.10 Make a Campaign from this clip). */
  renderClipPost?: (ctx: ClipWorkspaceSlotContext) => ReactNode;
  clipsApi?: ClipsApi;
  reviewApi?: ClipReviewApi;
  cleanupApi?: PauseCleanupApi;
  transcriptApi?: TranscriptionApi;
  recordingApi?: RecordingsApi;
  fingerprint?: (file: Blob) => Promise<string>;
  /** Remembered file handles for the file banner (tests inject a fake). */
  fileHandleStore?: FileHandleStore;
  /** Words per transcript request. */
  transcriptPageSize?: number;
}

const MISMATCH = "The file details do not match. Select the file again.";
const PANEL = "border-[1.5px] border-ink bg-white p-4 sm:p-6";
/** The discard toast (kit 4.8); Undo returns the clip to its previous status. */
export const discardedToast = (title: string) => `${title} discarded.`;

/** What Undo did, from the status the server returned. */
function undoLine(clip: Clip): string {
  if (clip.status === "suggested") return `${clip.title} is back in To review.`;
  if (clip.status === "accepted") return `${clip.title} is kept.`;
  return `${clip.title} is still discarded. Try Restore.`;
}

type Load<T> = { state: "loading" } | { state: "error" } | { state: "ready"; value: T };
type EditTab = "trim" | "cleanup" | "reframe" | "captions";

/** Restore with a target status; the target is ignored by an API that does not take one. */
type RestoreTo = (clientId: string, recordingId: string, clipId: string, to?: RestoreTarget) => Promise<Clip>;

/**
 * Clip review workspace (Story 31.5, s41 steps 3 to 6). The clip list stays on
 * the left in every step; the middle shows the step: 3 Pick clips (player and
 * transcript), 4 Edit (tabs Trim, Clean up, Reframe, Captions), 5 Export,
 * 6 Post. Steps stay mounted while another is shown, so an export or an edit
 * keeps running. Without the file in this session everything that reads the
 * server still works and one banner asks for the file (matched by fingerprint)
 * when the step in view needs it.
 */
export function ClipReviewWorkspace({
  clientId,
  recordingId,
  file = null,
  onFileSelected,
  step,
  onStepChange,
  onReviewChange,
  clipsReloadKey = 0,
  initialClipId = null,
  renderPlayerOverlay,
  renderReframe,
  renderCaptions,
  renderClipSettings,
  renderClipActions,
  renderClipPost,
  clipsApi: listApi = clipsApi,
  reviewApi = clipReviewApi,
  cleanupApi = pauseCleanupApi,
  transcriptApi = transcriptionApi,
  recordingApi = recordingsApi,
  fingerprint = computeFileFingerprint,
  fileHandleStore,
  transcriptPageSize = 5000,
}: ClipReviewWorkspaceProps) {
  const headingId = useId();
  const tabsId = `edit-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const bannerId = useId();
  const addToast = useUIStore((s) => s.addToast);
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
  const [ownStep, setOwnStep] = useState<WorkspaceStep | null>(null);
  const [editTab, setEditTab] = useState<EditTab>("trim");
  const transcriptRef = useRef<ReviewTranscriptHandle>(null);
  // The player's imperative handle, kept in state (a callback ref) so slots never read a ref during render.
  const [player, setPlayer] = useState<ClipPlayerHandle | null>(null);
  const genRef = useRef(0);
  const listRef = useRef<HTMLDivElement>(null);
  /** The id of a clip whose row moved to another group: focus follows it if the move dropped focus. */
  const focusClipRef = useRef<string | null>(null);
  /** The address's clip, applied once, on the first load. */
  const initialClipRef = useRef(initialClipId);
  /** The latest clips, for Undo to see whether the clip was already brought back. */
  const clipsRef = useRef<Clip[]>([]);
  const recordingKeyRef = useRef(`${clientId}:${recordingId}`);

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
        const sorted = sortClipsByGroup(list.clips);
        setClips({ state: "ready", value: sorted });
        // Choosing a clip is the user's move (s41 step 3); keep the choice while it still exists.
        const wanted = initialClipRef.current;
        initialClipRef.current = null;
        setSelectedId((current) => {
          if (current && sorted.some((c) => c.id === current)) return current;
          return wanted && sorted.some((c) => c.id === wanted) ? wanted : null;
        });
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
        const page = await transcriptApi.transcript(clientId, recordingId, {
          offset,
          limit: transcriptPageSize,
        });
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
    setOwnStep(null);
  }

  useEffect(() => {
    recordingKeyRef.current = recordingKey;
  }, [recordingKey]);

  useEffect(() => {
    genRef.current += 1;
    const gen = genRef.current;
    recordingApi.get(clientId, recordingId).then(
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

  // A finished Find clips run (on the recording page) brings new clips.
  const lastReloadKey = useRef(clipsReloadKey);
  useEffect(() => {
    if (lastReloadKey.current === clipsReloadKey) return;
    lastReloadKey.current = clipsReloadKey;
    void loadClips();
  }, [clipsReloadKey, loadClips]);

  const clipList = clips.state === "ready" ? clips.value : [];
  const selected = clipList.find((c) => c.id === selectedId) ?? null;
  const view: WorkspaceStep = step ?? ownStep ?? (selected ? 4 : 3);
  useEffect(() => {
    clipsRef.current = clips.state === "ready" ? clips.value : [];
  }, [clips]);

  // Tell the recording page what it needs for its step.
  const onReviewChangeRef = useRef(onReviewChange);
  useEffect(() => {
    onReviewChangeRef.current = onReviewChange;
  }, [onReviewChange]);
  const clipCount = clips.state === "ready" ? clips.value.length : null;
  useEffect(() => {
    onReviewChangeRef.current?.({ clipCount, selected });
  }, [clipCount, selected]);

  function goToStep(next: WorkspaceStep) {
    if (onStepChange) onStepChange(next);
    else setOwnStep(next);
  }

  /** Choosing a clip while picking clips moves on to editing it (s41). */
  function selectClip(id: string) {
    setSelectedId(id);
    if (view === 3) goToStep(4);
  }

  // Keep, Discard, Restore and Undo move a clip to another group, which remounts its row.
  // When that drops focus, put it back on the same clip's row (or the list).
  useEffect(() => {
    const id = focusClipRef.current;
    if (!id) return;
    focusClipRef.current = null;
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected) return;
    const list = listRef.current;
    if (!list) return;
    const row = list.querySelector<HTMLElement>(`[data-clip-id="${CSS.escape(id)}"]`);
    (row?.querySelector<HTMLElement>("button[aria-pressed]") ?? row ?? list).focus();
  }, [clips]);

  /** Replace a clip whose status changed; focus follows it once the list is redrawn. */
  function moveClip(updated: Clip) {
    setClips((prev) => {
      if (prev.state !== "ready") return prev;
      focusClipRef.current = updated.id;
      const others = prev.value.filter((c) => c.id !== updated.id);
      return { state: "ready", value: sortClipsByGroup([...others, updated]) };
    });
  }

  function replaceClip(updated: Clip) {
    setClips((prev) => {
      if (prev.state !== "ready") return prev;
      const others = prev.value.filter((c) => c.id !== updated.id);
      return { state: "ready", value: sortClipsByGroup([...others, updated]) };
    });
  }

  function setBusy(id: string, busy: boolean) {
    setBusyIds((s) => {
      const next = new Set(s);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function changeStatus(clip: Clip, action: "accept" | "discard" | "restore") {
    const key = recordingKeyRef.current;
    setBusy(clip.id, true);
    setNotice(null);
    try {
      const updated = await reviewApi[action](clientId, recordingId, clip.id);
      if (recordingKeyRef.current !== key) return;
      moveClip(updated);
      if (action === "discard") {
        // Undo puts the clip back where it was: To review or Kept.
        const previous: RestoreTarget = clip.status === "accepted" ? "accepted" : "suggested";
        addToast(discardedToast(updated.title), "info", {
          action: {
            label: "Undo",
            kind: "undo",
            onClick: () => void undoDiscard(clip.id, previous, key),
          },
        });
      } else {
        setNotice(`${updated.title} ${action === "accept" ? "kept" : "restored"}.`);
      }
    } catch (e) {
      if (recordingKeyRef.current !== key) return;
      setNotice(e instanceof APIError ? e.message : "That change could not be saved. Try again.");
    } finally {
      setBusy(clip.id, false);
    }
  }

  async function undoDiscard(clipId: string, previous: RestoreTarget, key: string) {
    if (recordingKeyRef.current !== key) return;
    const current = clipsRef.current.find((c) => c.id === clipId);
    if (!current) return;
    // Restored (or kept) in the meantime: nothing to undo, say where it is.
    if (current.status !== "discarded") {
      setNotice(`${current.title} is already back.`);
      return;
    }
    setBusy(clipId, true);
    try {
      const restore: RestoreTo = reviewApi.restore;
      // Only a To review clip needs a target; without one the server keeps the clip (Kept).
      const updated = await restore(clientId, recordingId, clipId, previous === "suggested" ? "suggested" : undefined);
      if (recordingKeyRef.current !== key) return;
      moveClip(updated);
      setNotice(undoLine(updated));
    } catch (e) {
      if (recordingKeyRef.current !== key) return;
      addToast(e instanceof APIError ? e.message : "The clip could not be brought back. Try again.", "error");
    } finally {
      setBusy(clipId, false);
    }
  }

  async function trim(start: number, end: number): Promise<Clip> {
    if (!selected) throw new Error("no clip");
    const updated = await reviewApi.trim(clientId, recordingId, selected.id, start, end);
    replaceClip(updated);
    return updated;
  }

  async function createFromWords(first: TranscriptWord, last: TranscriptWord) {
    const created = await reviewApi.createClip(clientId, recordingId, {
      first_word: first.i,
      last_word: last.i,
    });
    replaceClip(created);
    selectClip(created.id);
    setNotice(`${created.title} made from the transcript.`);
  }

  /** Checks a chosen or reopened file against the recording; false when it is not this recording's file. */
  async function selectFile(candidate: File): Promise<boolean> {
    if (!recording) return false;
    setCheckingFile(true);
    setFileError(null);
    try {
      const fp = await fingerprint(candidate);
      if (fp !== recording.fingerprint) {
        setFileError(MISMATCH);
        return false;
      }
      setLocalFile(candidate);
      onFileSelected?.(candidate);
      return true;
    } catch {
      setFileError("The file could not be read. Select it again.");
      return false;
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
        goToStep,
      }
    : null;
  const discarded = selected?.status === "discarded";
  // Preview (3, 4), reframe analysis (4) and export (5) read the file; posting (6) does not.
  const needsFile = !localFile && !!selected && view !== 6;
  const showPlayer = view === 3 || view === 4;

  // A new clip starts on Trim (adjusted during render).
  const [seenSelectedId, setSeenSelectedId] = useState(selectedId);
  if (seenSelectedId !== selectedId) {
    setSeenSelectedId(selectedId);
    setEditTab("trim");
  }

  const editTabs: TabItem<EditTab>[] = [
    { value: "trim", label: "Trim" },
    { value: "cleanup", label: "Clean up" },
    ...(renderReframe ? [{ value: "reframe" as const, label: "Reframe" }] : []),
    ...(renderCaptions ? [{ value: "captions" as const, label: "Captions" }] : []),
  ];
  // A tab whose panel is not given (no Reframe or Captions here) falls back to Trim.
  const tab: EditTab = editTabs.some((t) => t.value === editTab) ? editTab : "trim";

  return (
    <section aria-labelledby={headingId} className="min-w-0 space-y-4">
      <h3 id={headingId} className="sr-only">
        Clips of this recording
      </h3>

      {needsFile && (
        <FileNeededBanner
          id={bannerId}
          recordingId={recordingId}
          fileName={recording?.file_name ?? null}
          onFile={selectFile}
          checking={checkingFile}
          error={fileError}
          disabledReason={
            recording
              ? undefined
              : recordingFailed
                ? "The recording details could not be loaded."
                : "Loading the recording details."
          }
          store={fileHandleStore}
        />
      )}
      {needsFile && recordingFailed && (
        <div role="alert" className="space-y-3 text-sm text-ink">
          <p>The recording details could not be loaded, so the file cannot be checked.</p>
          <Button
            variant="secondary"
            iconStart={RotateCcw}
            onClick={() => {
              setRecordingFailed(false);
              setRecordingAttempt((n) => n + 1);
            }}
          >
            Load the recording again
          </Button>
        </div>
      )}

      <div
        className={
          "grid min-w-0 gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]" +
          (view <= 4 ? " 2xl:grid-cols-[20rem_minmax(0,1fr)_26rem]" : "")
        }
      >
        {/* Clip list: every step, so the clip in hand can change */}
        <div className="min-w-0 space-y-4">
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
              <Button
                variant="secondary"
                iconStart={RotateCcw}
                onClick={() => {
                  setClips({ state: "loading" });
                  void loadClips();
                }}
              >
                Try again
              </Button>
            </div>
          )}
          {clips.state === "ready" && clipList.length === 0 && (
            <EmptyState
              variant="inline"
              title="No clips yet."
              body="Find clips in step 2, or select words in the transcript and choose Create clip."
            />
          )}
          {clipList.length > 0 && (
            <div
              ref={listRef}
              role="group"
              tabIndex={-1}
              aria-label="Clips to pick from"
              className="focus-visible:outline-none"
            >
              <ClipReviewList
                clips={clipList}
                selectedId={selectedId}
                onSelect={(c) => selectClip(c.id)}
                onAccept={(c) => void changeStatus(c, "accept")}
                onDiscard={(c) => void changeStatus(c, "discard")}
                onRestore={(c) => void changeStatus(c, "restore")}
                busyIds={busyIds}
              />
            </div>
          )}
        </div>

        {/* The step in view for the selected clip */}
        <div className="min-w-0 space-y-6">
          {showPlayer && (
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
                <p className="text-sm text-ink text-pretty">
                  The preview needs the recording file. Choose it in the banner above.
                </p>
              )}
            </div>
          )}

          {view === 3 && selected && (
            <Button variant="primary" iconEnd={ArrowRight} onClick={() => goToStep(4)}>
              Next: Edit
            </Button>
          )}

          {!selected && view !== 3 && (
            <div className="space-y-3">
              <p className="text-sm text-ink">Choose a clip in step 3 first.</p>
              <Button variant="secondary" iconStart={ArrowLeft} onClick={() => goToStep(3)}>
                Go to Pick clips
              </Button>
            </div>
          )}

          {selected && slotContext && (
            <>
              <div hidden={view !== 4} data-step-panel="4" className="space-y-6">
                {discarded && <p className="text-sm text-ink">This clip was discarded. Restore it to edit it.</p>}
                <div className={PANEL} data-slot="clip-settings">
                  <Tabs label="Edit the clip" tabs={editTabs} value={tab} onChange={setEditTab} idBase={tabsId} />
                  <TabPanel idBase={tabsId} value="trim" selected={tab === "trim"} className="mt-6 space-y-6">
                    <ClipTrimControl clip={selected} words={words} onSave={trim} disabled={discarded} />
                    <ClipDetailsForm
                      clip={selected}
                      disabled={discarded}
                      onSave={async (text) => {
                        const updated = await reviewApi.updateText(clientId, recordingId, selected.id, text);
                        replaceClip(updated);
                        return updated;
                      }}
                    />
                  </TabPanel>
                  <TabPanel idBase={tabsId} value="cleanup" selected={tab === "cleanup"} className="mt-6">
                    {discarded ? (
                      <p className="text-sm text-graphite">{DISCARDED_REASON}</p>
                    ) : (
                      <PauseCleanupControl
                        clientId={clientId}
                        recordingId={recordingId}
                        clip={selected}
                        api={cleanupApi}
                        onChange={replaceClip}
                      />
                    )}
                  </TabPanel>
                  {renderReframe && (
                    <TabPanel idBase={tabsId} value="reframe" selected={tab === "reframe"} className="mt-6">
                      {renderReframe(slotContext)}
                    </TabPanel>
                  )}
                  {renderCaptions && (
                    <TabPanel idBase={tabsId} value="captions" selected={tab === "captions"} className="mt-6">
                      {renderCaptions(slotContext)}
                    </TabPanel>
                  )}
                  {renderClipSettings && <div className="mt-6 space-y-6">{renderClipSettings(slotContext)}</div>}
                </div>
                <Button variant="secondary" iconEnd={ArrowRight} onClick={() => goToStep(5)}>
                  Next: Export
                </Button>
              </div>

              <div hidden={view !== 5} data-step-panel="5" className="space-y-6">
                {renderClipActions && <div data-slot="clip-actions">{renderClipActions(slotContext)}</div>}
                <Button variant="secondary" iconEnd={ArrowRight} onClick={() => goToStep(6)}>
                  Next: Post
                </Button>
              </div>

              <div hidden={view !== 6} data-step-panel="6" className={PANEL}>
                {renderClipPost?.(slotContext)}
              </div>
            </>
          )}
        </div>

        {/* Transcript: picking and trimming read it (steps 3 and 4) */}
        <div hidden={view >= 5} className="min-w-0 lg:col-span-2 2xl:col-span-1">
          {transcriptState === "error" ? (
            <div role="alert" className={PANEL + " space-y-3 text-sm text-ink"}>
              <p>The transcript could not be loaded.</p>
              <Button
                variant="secondary"
                iconStart={RotateCcw}
                onClick={() => {
                  setTranscriptState("loading");
                  void loadTranscript();
                }}
              >
                Try again
              </Button>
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
