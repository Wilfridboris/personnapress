"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, RotateCcw } from "lucide-react";
import { APIError } from "@/lib/api";
import { recordingsApi as defaultRecordingsApi, type RecordingsApi } from "@/lib/clipping/recordingsApi";
import type { TranscriptionApi } from "@/lib/clipping/transcriptionApi";
import type { ClippingUsageApi } from "@/lib/clipping/usageApi";
import type { OpenRecordingResult } from "@/lib/clipping/openRecording";
import { isSuggestionRunning, type Clip, type ClipsApi, type SuggestionStatus } from "@/lib/clipping/clipsApi";
import {
  STUDIO_STEPS,
  currentStudioStep,
  keepChosenStep,
  formatCreatedDate,
  formatRecordingDuration,
  recordingStage,
  recordingStatusText,
  studioStepInfo,
  type RecordingStage,
  type StudioStep,
  type StudioSuggestionState,
  type WorkspaceStep,
} from "@/lib/clipping/library";
import { setSessionFile, useSessionFile } from "@/lib/clipping/sessionFiles";
import { recordingDisplayStatus } from "@/lib/status";
import { clipsLibraryHref, clipsRecordingHref } from "@/lib/routes";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { cn } from "@/lib/utils";
import { ClippingCapabilityGate, type DetectClippingSupport } from "../ClippingCapabilityGate";
import { ClipStudioWorkspace, type ClipStudioWorkspaceProps } from "../ClipStudioWorkspace";
import { ClipSuggestionStatus } from "../ClipSuggestionStatus";
import { OpenRecording, type CreateMediaRunner } from "../OpenRecording";
import { TranscriptionStatus } from "../TranscriptionStatus";
import { TranscriptView } from "../TranscriptView";
import { recordingsQueryKey } from "./ClipsLibrary";

export const recordingQueryKey = (clientId: string, recordingId: string) =>
  ["clip-recording", clientId, recordingId] as const;

const PANEL = "min-w-0 border-[1.5px] border-ink bg-white p-4 shadow-[4px_4px_0px_#111111] sm:p-6";

/** One line under each step heading: what the step is for. */
const STEP_HELP: Record<StudioStep, string> = {
  1: "",
  2: "Transcription finds every word with its time. Clips are then suggested from it, and trimmed on word boundaries.",
  3: "Keep the clips worth posting and discard the rest. Choose a clip to preview and edit it.",
  4: "Trim the clip, clean up its pauses, reframe it and add captions.",
  5: "Create the video for this clip.",
  6: "Make a Campaign that posts this clip. Nothing is published until you approve it.",
};

/** " · Added 3 Dec 2026" for the header line, or nothing when the date is unknown. */
function recordingCreatedLine(recording: { created_at: string }): string {
  const created = formatCreatedDate(recording.created_at);
  return created ? ` · Added ${created}` : "";
}

/** "Transcribe and find clips" was pressed for this recording (kept per tab, so a reload keeps it). */
const chainKey = (recordingId: string) => `personnapress.clipChain.${recordingId}`;

function readChain(recordingId: string): boolean {
  try {
    return typeof window !== "undefined" && window.sessionStorage.getItem(chainKey(recordingId)) === "1";
  } catch {
    return false;
  }
}

function writeChain(recordingId: string, on: boolean) {
  try {
    if (on) window.sessionStorage.setItem(chainKey(recordingId), "1");
    else window.sessionStorage.removeItem(chainKey(recordingId));
  } catch {
    /* storage refused: the chain only lasts for this page */
  }
}

/** The clip chosen in the address (`?clip=`), so a reload returns to it. */
function readClipParam(): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get("clip");
}

function writeClipParam(clipId: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if ((url.searchParams.get("clip") ?? null) === clipId) return;
  if (clipId) url.searchParams.set("clip", clipId);
  else url.searchParams.delete("clip");
  window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
}

/** A 404, or a 422 for an id that is not a UUID: the recording cannot exist. */
function isMissing(err: unknown): boolean {
  return err instanceof APIError && (err.status === 404 || err.status === 422);
}

/** Tells the page the clip editor is unavailable while the gate shows its unsupported message. */
function ReportEditorUnsupported({ onChange }: { onChange: (unsupported: boolean) => void }) {
  useEffect(() => {
    onChange(true);
    return () => onChange(false);
  }, [onChange]);
  return null;
}

function suggestionState(status: SuggestionStatus | null, failedToLoad: boolean): StudioSuggestionState | null {
  // A status that cannot be read counts as no run yet: step 2 shows the reason and Try again.
  if (!status) return failedToLoad ? { running: false, hasRun: false, failed: true } : null;
  return {
    running: isSuggestionRunning(status),
    hasRun: status.job_status !== null,
    failed: status.job_status === "failed",
  };
}

export interface RecordingPageProps {
  clientId: string;
  recordingId: string;
  api?: RecordingsApi;
  transcriptionApi?: TranscriptionApi;
  usageApi?: ClippingUsageApi;
  detect?: DetectClippingSupport;
  createRunner?: CreateMediaRunner;
  fingerprint?: (file: Blob) => Promise<string>;
  /** Poll interval of the transcription status. */
  transcriptionPollMs?: number;
  /** Retries of a failed recording read (a 404 is never retried). */
  retries?: number;
  /** Injected APIs and loaders for the studio workspace (tests). */
  workspaceProps?: Partial<
    Omit<
      ClipStudioWorkspaceProps,
      "clientId" | "recordingId" | "file" | "onFileSelected" | "support" | "step" | "onStepChange" | "onReviewChange"
    >
  >;
  /** The clip suggestion API of step 2 (tests); defaults to the workspace's or the real one. */
  suggestionsApi?: ClipsApi;
  /** Poll interval of the clip suggestion status. */
  suggestionPollMs?: number;
}

/**
 * One recording in the Clips area (Story 31.12, s41): six steps in order,
 * with one emphasised next action at a time. 1 Prepare the sound (open the
 * file, which also resumes an unfinished upload), 2 Transcribe and find clips
 * (one button runs both), 3 Pick clips, 4 Edit, 5 Export, 6 Post. Steps 3 to
 * 6 can be chosen at any time; the step the recording is on is current until
 * then. The file chosen in this tab is kept in memory (`sessionFiles`); after a
 * reload the workspace's banner asks for it, or reopens it where the browser
 * remembers it.
 */
export function RecordingPage({
  clientId,
  recordingId,
  api = defaultRecordingsApi,
  transcriptionApi,
  usageApi,
  detect,
  createRunner,
  fingerprint,
  transcriptionPollMs,
  retries = 2,
  workspaceProps,
  suggestionsApi,
  suggestionPollMs,
}: RecordingPageProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const file = useSessionFile(recordingId);
  const stepHeadingRef = useRef<HTMLHeadingElement>(null);
  const stepHeadingId = useId();
  const query = useQuery({
    queryKey: recordingQueryKey(clientId, recordingId),
    queryFn: () => api.get(clientId, recordingId),
    retry: (count, err) => !isMissing(err) && count < retries,
  });
  const recording = query.data;
  const stage = recording ? recordingStage(recording.status) : null;

  const [suggestion, setSuggestion] = useState<SuggestionStatus | null>(null);
  const [suggestionFailed, setSuggestionFailed] = useState(false);
  const [review, setReview] = useState<{ clipCount: number | null; selected: Clip | null }>({
    clipCount: null,
    selected: null,
  });
  /** "Transcribe and find clips" was pressed: find clips starts when the transcript is ready. */
  const [chain, setChainState] = useState(() => readChain(recordingId));
  const setChain = (on: boolean) => {
    writeChain(recordingId, on);
    setChainState(on);
  };
  /** The clip in the address when the page opened; the workspace selects it once the clips load. */
  const [initialClipId] = useState(readClipParam);
  const [clipsReloadKey, setClipsReloadKey] = useState(0);
  const [chosenStep, setChosenStep] = useState<StudioStep | null>(null);
  /** The capability gate found no clip editor here (a phone or an unsupported browser). */
  const [editorUnsupported, setEditorUnsupported] = useState(false);

  const autoStep = recording
    ? currentStudioStep({
        recordingStatus: recording.status,
        suggestion: suggestionState(suggestion, suggestionFailed),
        clipCount: review.clipCount,
        selected: !!review.selected,
      })
    : 1;
  // The step the recording is on moved forward past the chosen one (sound ready,
  // clips found): show it. A chosen later step (Export, Post) stays.
  const [seenAuto, setSeenAuto] = useState(autoStep);
  if (seenAuto !== autoStep) {
    setSeenAuto(autoStep);
    const kept = keepChosenStep(chosenStep, seenAuto, autoStep);
    if (kept !== chosenStep) setChosenStep(kept);
  }
  /**
   * Null while a transcribed recording's clips and suggestion status are loading.
   * Without the editor the clip count never arrives (the workspace reports it), so
   * step 3 shows why the editor is missing and the transcript instead of loading forever.
   */
  const step: StudioStep | null = chosenStep ?? (autoStep === null && editorUnsupported ? 3 : autoStep);

  // Keep the chosen clip in the address once the clips are loaded.
  const selectedClipId = review.selected?.id ?? null;
  const clipsLoaded = review.clipCount !== null;
  useEffect(() => {
    if (clipsLoaded) writeClipParam(selectedClipId);
  }, [clipsLoaded, selectedClipId]);

  // Move focus to the step heading when the recording moves on by itself (not on first
  // load), and when the user picks a step, so the new step is announced.
  const focusHeading = useRef(false);
  const lastStage = useRef<RecordingStage | null>(null);
  useEffect(() => {
    if (!stage) return;
    if (lastStage.current && lastStage.current !== stage) stepHeadingRef.current?.focus();
    lastStage.current = stage;
  }, [stage]);
  useEffect(() => {
    if (!focusHeading.current) return;
    focusHeading.current = false;
    stepHeadingRef.current?.focus();
  }, [step]);

  const chooseStep = (next: StudioStep, focus = true) => {
    focusHeading.current = focus && next !== step;
    setChosenStep(next);
  };

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: recordingQueryKey(clientId, recordingId) });
    void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
  };

  const onOpened = (result: OpenRecordingResult, opened: File) => {
    setSessionFile(result.recording.id, opened);
    if (result.recording.id !== recordingId) {
      // A different file was chosen: it is its own recording.
      void queryClient.invalidateQueries({ queryKey: recordingsQueryKey(clientId) });
      const href = clipsRecordingHref(clientId, result.recording.id);
      if (href) router.push(href);
      return;
    }
    queryClient.setQueryData(recordingQueryKey(clientId, recordingId), result.recording);
    refresh();
  };

  // The H1 and the tab: the file name, or "Recording" when it is empty.
  const recordingTitle = recording?.file_name?.trim() || "Recording";
  // The route's metadata cannot read the API (server components must not), so name the tab here.
  useDocumentTitle(recording ? recordingTitle : null);

  const libraryHref = clipsLibraryHref(clientId);
  const back = libraryHref
    ? { href: libraryHref, label: "Back to Clips" }
    : { href: "/clients", label: "Back to Clients" };

  // One PageHeader, first child of the page in every state, so loading, error
  // and loaded keep the same H1 element and focus after navigation stays on it.
  const missing = !query.isPending && !recording && isMissing(query.error);
  const headerTitle = query.isPending
    ? "Recording"
    : !recording
      ? missing
        ? "This recording was not found"
        : "The recording could not be loaded"
      : recordingTitle;
  const header = (
    <PageHeader
      title={headerTitle}
      back={back}
      className="mb-0"
      status={
        recording ? (
          <StatusBadge domain="recording" status={recordingDisplayStatus(recording.status).key} size="md" />
        ) : undefined
      }
      meta={
        recording ? (
          <p className="font-mono text-xs">
            {formatRecordingDuration(recording.duration_seconds)}
            {recordingCreatedLine(recording)}
          </p>
        ) : undefined
      }
    />
  );

  if (query.isPending) {
    return (
      <div className="min-w-0 space-y-6">
        {header}
        <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
          Loading the recording.
        </p>
      </div>
    );
  }

  // A failed background refresh keeps the page (and the editor) on screen; only a first load failure replaces it.
  if (!recording) {
    return (
      <div className="min-w-0 space-y-6">
        {header}
        <div role="alert" className={PANEL}>
          <p className="text-sm text-graphite text-pretty">
            {missing
              ? "It may have been deleted. Go back to the list of recordings."
              : "Check your connection and try again."}
          </p>
          {!missing && (
            <Button variant="secondary" iconStart={RotateCcw} className="mt-4" onClick={() => void query.refetch()}>
              Try again
            </Button>
          )}
        </div>
      </div>
    );
  }

  const status = recordingStatusText(recording);
  const info = step ? studioStepInfo(step) : null;
  const selected = review.selected;
  const exportFresh = !!selected && selected.export_state === "exported" && !selected.export_stale;
  const isDone = (s: StudioStep) =>
    s < (autoStep ?? 2) || (s === 5 && exportFresh) || (s === 6 && !!selected?.campaign_id);
  const workspaceStep: WorkspaceStep = step !== null && step >= 3 ? (step as WorkspaceStep) : 3;
  const transcribed = stage === "clips";

  return (
    <div className="min-w-0 space-y-8">
      {header}
      {query.isError && (
        <InlineAlert tone="act" live>
          The latest status could not be loaded. What you see may be out of date.
        </InlineAlert>
      )}

      <ol aria-label="Steps" className="grid min-w-0 grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
        {STUDIO_STEPS.map(({ step: s, label }) => {
          const current = s === step;
          const done = isDone(s) && !current;
          return (
            <li key={s} aria-current={current ? "step" : undefined} className="min-w-0">
              <button
                type="button"
                onClick={() => chooseStep(s)}
                className={cn(
                  "flex min-h-11 w-full items-center gap-2 border-[1.5px] px-2 py-1.5 text-left text-sm transition-colors",
                  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink",
                  current
                    ? "border-ink bg-highlighter font-semibold text-ink shadow-[3px_3px_0px_#111111]"
                    : "border-transparent text-graphite hover:border-ink hover:text-ink",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "inline-flex size-6 shrink-0 items-center justify-center border-[1.5px] border-ink font-mono text-xs",
                    done ? "bg-ink text-white" : "bg-white text-ink",
                  )}
                >
                  {done ? <Check className="size-3.5" /> : s}
                </span>
                <span className="min-w-0 text-pretty">
                  <span className="sr-only">{`Step ${s}:`}</span> {label}
                  {done ? <span className="sr-only">{", done"}</span> : null}
                </span>
              </button>
            </li>
          );
        })}
      </ol>

      <section aria-labelledby={stepHeadingId} className="min-w-0">
        <h2
          id={stepHeadingId}
          ref={stepHeadingRef}
          tabIndex={-1}
          className="font-display text-2xl text-ink text-balance focus-visible:outline-none"
        >
          {info?.title ?? "Clips"}
        </h2>
        {step === null ? (
          <p role="status" aria-live="polite" className="mt-2 font-mono text-sm text-graphite">
            Loading the clips.
          </p>
        ) : (
          STEP_HELP[step] && <p className="mt-2 max-w-2xl text-sm text-graphite text-pretty">{STEP_HELP[step]}</p>
        )}

        {/* Step 1: prepare the sound */}
        <div hidden={step !== 1} className="mt-4 space-y-4">
          {stage === "audio" ? (
            <>
              <p className="max-w-2xl text-sm text-graphite text-pretty">
                {status.detail ?? "Open the file to prepare its sound."} Choose the same file,{" "}
                <span className="break-all font-medium text-ink">{recording.file_name}</span>. An unfinished upload
                resumes where it stopped.
              </p>
              <ClippingCapabilityGate detect={detect}>
                {() => (
                  <OpenRecording
                    clientId={clientId}
                    onOpened={onOpened}
                    api={api}
                    usageApi={usageApi}
                    createRunner={createRunner}
                    fingerprint={fingerprint}
                  />
                )}
              </ClippingCapabilityGate>
            </>
          ) : (
            <p className="max-w-2xl text-sm text-ink text-pretty">
              The sound of <span className="break-all font-medium">{recording.file_name}</span> is ready.
            </p>
          )}
        </div>

        {/* Step 2: transcribe, then find clips (one button runs both) */}
        <div hidden={step !== 2} className="mt-4 space-y-4">
          {stage === "audio" && <p className="text-sm text-ink">Prepare the sound in step 1 first.</p>}
          {stage === "transcribe" && (
            <TranscriptionStatus
              clientId={clientId}
              recordingId={recordingId}
              api={transcriptionApi}
              pollMs={transcriptionPollMs}
              onTranscribed={refresh}
              startLabel="Transcribe and find clips"
              onStart={() => setChain(true)}
              onFailure={() => setChain(false)}
            />
          )}
          {transcribed && (
            <ClipSuggestionStatus
              clientId={clientId}
              recordingId={recordingId}
              api={suggestionsApi ?? workspaceProps?.clipsApi}
              pollMs={suggestionPollMs}
              onStatus={(next) => {
                setSuggestion(next);
                setSuggestionFailed(false);
              }}
              onStatusError={() => setSuggestionFailed(true)}
              onComplete={() => setClipsReloadKey((n) => n + 1)}
              autoStart={chain}
              onAutoStartSettled={() => setChain(false)}
            />
          )}
          {transcribed && (review.clipCount ?? 0) > 0 ? (
            <Button variant="secondary" iconEnd={ArrowRight} onClick={() => chooseStep(3)}>
              Next: Pick clips
            </Button>
          ) : null}
        </div>

        {/* Steps 3 to 6: the clip workspace */}
        <div hidden={step === null || step < 3} className="mt-4 min-w-0">
          {transcribed ? (
            <ClippingCapabilityGate
              detect={detect}
              renderUnsupported={() => (
                <div className="mt-6 min-w-0">
                  <ReportEditorUnsupported onChange={setEditorUnsupported} />
                  <TranscriptView clientId={clientId} recordingId={recordingId} api={transcriptionApi} />
                </div>
              )}
            >
              {(support) => (
                <ClipStudioWorkspace
                  {...workspaceProps}
                  clientId={clientId}
                  recordingId={recordingId}
                  file={file}
                  onFileSelected={(selectedFile) => setSessionFile(recordingId, selectedFile)}
                  support={support}
                  step={workspaceStep}
                  onStepChange={(next) => chooseStep(next, false)}
                  onReviewChange={setReview}
                  clipsReloadKey={clipsReloadKey}
                  initialClipId={initialClipId}
                  recordingApi={workspaceProps?.recordingApi ?? api}
                  transcriptApi={workspaceProps?.transcriptApi ?? transcriptionApi}
                />
              )}
            </ClippingCapabilityGate>
          ) : (
            // Not transcribed yet: point at the step that is actually needed, for every later step.
            <div className="space-y-3">
              <p className="text-sm text-ink">
                {stage === "audio"
                  ? "Prepare the sound in step 1 first. Clips come from its transcript."
                  : "Transcribe the recording first. Clips are found in step 2."}
              </p>
              <Button variant="secondary" iconEnd={ArrowRight} onClick={() => chooseStep(stage === "audio" ? 1 : 2)}>
                {stage === "audio" ? "Go to Prepare" : "Go to Transcribe and find clips"}
              </Button>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
